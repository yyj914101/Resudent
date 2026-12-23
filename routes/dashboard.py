from flask import Blueprint, render_template, jsonify, session, current_app
import hashlib
import json
from models import db, Resident, Mediation, MedicalInsurance, DictItem
from utils.decorators import login_required
from utils.helpers import get_dict_items
from utils.resident_flow import exclude_outflow
from utils.agg_cache import get_dashboard_counts
from utils.metrics import AGE_DISTRIBUTION_LABELS
from utils.medical_field_catalog import PENSION_INSURANCE_TYPE
from sqlalchemy import case, func
from datetime import datetime

dashboard_bp = Blueprint('dashboard', __name__)

# 201：医保「已缴」口径与 /medical-insurance/api/stats 对齐（原仅认 '是' 会漏「已缴/已缴费/已交」）
_MEDICAL_PAID_TRUE = ('是', '已缴', '已缴费', '已交')
_EMPTY_HOUSEHOLD_CATEGORY = frozenset({'未登记'})


def _clean_household_category(raw):
    value = str(raw or '').strip()
    if not value or value in _EMPTY_HOUSEHOLD_CATEGORY:
        return ''
    return value


def _build_household_distribution(buckets, label_map, total, sort_by):
    """按真实原始值输出分类统计；字典标签冲突时追加原值，绝不覆盖分类。"""
    labels = {
        value: (label_map.get(value) or value).strip() or value
        for value in buckets
    }
    label_counts = {}
    for label in labels.values():
        label_counts[label] = label_counts.get(label, 0) + 1

    if sort_by == 'households':
        ordered = sorted(
            buckets.items(),
            key=lambda item: (-len(item[1]['households']), -item[1]['people'], item[0]),
        )
    else:
        ordered = sorted(
            buckets.items(),
            key=lambda item: (-item[1]['people'], -len(item[1]['households']), item[0]),
        )

    result = {}
    for value, bucket in ordered:
        label = labels[value]
        display_label = f'{label}（{value}）' if label_counts[label] > 1 else label
        household_count = len(bucket['households'])
        people_count = bucket['people']
        # 分母分别使用在册总户数 / 总人口，而不是当前分类自身计数。
        numerator = household_count if sort_by == 'households' else people_count
        result[display_label] = {
            'count': household_count,
            'people_count': people_count,
            'value': value,
            'pct': round(numerator / total * 100, 1) if total > 0 else 0,
        }
    return result


def _active_query():
    """活跃居民查询（A4/居民流动性唯一口径：resident_flow.exclude_outflow + 非死亡）。"""
    return exclude_outflow(Resident.query).filter(Resident.status != 'deceased')


def _medical_year_summary(year):
    """201：单年度居民医保缴费汇总（排除农保），供首页双年度对比使用。"""
    q = MedicalInsurance.query.filter(
        MedicalInsurance.payment_year == year,
        MedicalInsurance.insurance_type != PENSION_INSURANCE_TYPE,
    )
    total = q.count()
    paid = q.filter(MedicalInsurance.is_paid.in_(_MEDICAL_PAID_TRUE)).count()
    return {
        'year': int(year),
        'total': total,
        'paid': paid,
        'rate': round(paid / total * 100, 1) if total else 0,
    }

@dashboard_bp.route('/')
@login_required
def index():
    # 070：页头副标题使用界面设置系统标题 + 聚合时间（与 /api/dashboard/stats 同源）
    # 075 RC-02（Q1 裁定）：村名取 village_name 设置项（未配置回退「数据更新至」口径），
    # 数据日期中文格式对齐样图（2026年10月24日），不再拿系统名顶替村名
    counts = get_dashboard_counts()
    raw_dt = counts.get('data_updated_at', '')          # 'YYYY-MM-DD HH:MM'
    date_part = raw_dt.split(' ')[0] if raw_dt else ''
    if date_part:
        y, m, d = date_part.split('-')
        data_date_cn = f'{int(y)}年{int(m)}月{int(d)}日'
    else:
        data_date_cn = ''
    return render_template(
        'dashboard/dashboard.html',
        data_date_cn=data_date_cn,
        data_updated_at=raw_dt,
    )

STATS_PAYLOAD_TTL = 30.0  # Patch 238：整包缓存 30s（与 60s 轮询/45s 计数缓存对齐）
_STATS_PAYLOAD_KEY = 'dashboard:stats_payload'


def _counts_signature(counts):
    """counts 稳定签名（排除易变时间字段），用于 payload 缓存与最新计数对齐。"""
    stable = {k: v for k, v in counts.items() if k != 'data_updated_at'}
    raw = json.dumps(stable, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(raw.encode('utf-8')).hexdigest()[:16]


def _stats_data_fingerprint():
    """实时部分数据指纹：居民/医保/纠纷/字典变更即令 payload 缓存失效（含直接改库与直调 _stats_payload）。"""
    row = db.session.query(
        func.count(Resident.id), func.max(Resident.updated_at),
        func.coalesce(func.max(Resident.id), 0),
    ).one()
    med = db.session.query(
        func.count(MedicalInsurance.id), func.coalesce(func.max(MedicalInsurance.id), 0),
    ).one()
    med_case = db.session.query(
        func.count(Mediation.id), func.coalesce(func.max(Mediation.id), 0),
    ).one()
    dict_row = db.session.query(
        func.count(DictItem.id), func.coalesce(func.max(DictItem.id), 0),
    ).one()
    return '%s|%s|%s|%s' % (tuple(row), tuple(med), tuple(med_case), tuple(dict_row))


def _build_stats_payload(counts):
    """实时部分（分组/医保/户属性/民族）SQL 聚合 + 与核心计数合并（Patch 238）。"""
    now = datetime.now()
    current_year = now.year
    total_population = counts['total_population']
    total_households = counts['total_households']
    active = _active_query()
    active_sub = active.with_entities(
        Resident.id, Resident.village_group, Resident.gender,
        Resident.household_code, Resident.household_property,
        Resident.household_type, Resident.nation,
    ).subquery()

    # 所在组：一条条件聚合 SQL 出人口/户数/男/女（替代 组数×4 次 COUNT）
    group_stats = []
    group_rows = db.session.query(
        active_sub.c.village_group,
        func.count(active_sub.c.id),
        func.count(func.distinct(active_sub.c.household_code)),
        func.coalesce(func.sum(case((active_sub.c.gender == '男', 1), else_=0)), 0),
        func.coalesce(func.sum(case((active_sub.c.gender == '女', 1), else_=0)), 0),
    ).group_by(active_sub.c.village_group).order_by(active_sub.c.village_group).all()
    for g, pop, hh, male, female in group_rows:
        group_stats.append({
            'name': g or '未分组',
            'population': int(pop or 0),
            'households': int(hh or 0),
            'male': int(male or 0),
            'female': int(female or 0),
        })

    # 纠纷办结率（一条聚合 SQL）
    total_cases, closed_cases = db.session.query(
        func.count(Mediation.id),
        func.coalesce(func.sum(case((Mediation.status == 'closed', 1), else_=0)), 0),
    ).one()
    total_cases = int(total_cases or 0)
    closed_cases = int(closed_cases or 0)
    closure_rate = round(closed_cases / total_cases * 100, 1) if total_cases > 0 else 0

    # 201：医保缴费率按「库内最新两个年度」对比展示（往年 + 最新年）
    _year_rows = db.session.query(MedicalInsurance.payment_year).filter(
        MedicalInsurance.insurance_type != PENSION_INSURANCE_TYPE,
        MedicalInsurance.payment_year.isnot(None),
    ).distinct().all()
    _candidate_years = sorted({int(r[0]) for r in _year_rows if r[0] is not None}, reverse=True)[:2]
    medical_years = [_medical_year_summary(y) for y in sorted(_candidate_years)]
    medical_delta = None
    if len(medical_years) == 2:
        medical_delta = round(medical_years[1]['rate'] - medical_years[0]['rate'], 1)

    medical_year = medical_years[-1]['year'] if medical_years else current_year
    medical_scope = (
        MedicalInsurance.payment_year == medical_year,
        MedicalInsurance.insurance_type != PENSION_INSURANCE_TYPE,
    )
    medical_total, medical_paid, medical_state_paid, medical_deductible = db.session.query(
        func.count(MedicalInsurance.id),
        func.coalesce(func.sum(case((MedicalInsurance.is_paid.in_(_MEDICAL_PAID_TRUE), 1), else_=0)), 0),
        func.coalesce(func.sum(case((MedicalInsurance.is_state_paid == '\u662f', 1), else_=0)), 0),
        func.coalesce(func.sum(case((MedicalInsurance.is_deductible == '\u662f', 1), else_=0)), 0),
    ).filter(*medical_scope).one()
    medical_total = int(medical_total or 0)
    medical_paid = int(medical_paid or 0)
    medical_state_paid = int(medical_state_paid or 0)
    medical_deductible = int(medical_deductible or 0)
    medical_paid_rate = round(medical_paid / medical_total * 100, 1) if medical_total else 0
    medical_group_stats = []
    medical_group_rows = db.session.query(
        MedicalInsurance.village_group,
        func.count(MedicalInsurance.id),
        func.coalesce(func.sum(case((MedicalInsurance.is_paid.in_(_MEDICAL_PAID_TRUE), 1), else_=0)), 0),
    ).filter(*medical_scope).group_by(MedicalInsurance.village_group).order_by(
        MedicalInsurance.village_group).all()
    for mg, total_g, paid_g in medical_group_rows:
        if not mg:
            continue
        total_g = int(total_g or 0)
        paid_g = int(paid_g or 0)
        medical_group_stats.append({
            'name': mg, 'total': total_g, 'paid': paid_g,
            'rate': round(paid_g / total_g * 100, 1) if total_g else 0,
        })

    # Patch 221：户属性与户口类型改为从在册居民真实业务数据动态聚合（不写死、不展示未登记柱子）
    prop_label_map = {
        (i.value or '').strip(): (i.label or i.value or '').strip()
        for i in get_dict_items('户属性')
        if (i.value or '').strip()
    }
    type_label_map = {
        (i.value or '').strip(): (i.label or i.value or '').strip()
        for i in get_dict_items('户口类型')
        if (i.value or '').strip()
    }
    prop_buckets = {}
    type_buckets = {}
    for _rid, _hh_code, _hp, _ht in db.session.query(
        active_sub.c.id,
        active_sub.c.household_code,
        active_sub.c.household_property,
        active_sub.c.household_type,
    ).all():
        hp_val = _clean_household_category(_hp)
        if hp_val:
            b = prop_buckets.setdefault(hp_val, {'people': 0, 'households': set()})
            b['people'] += 1
            if _hh_code:
                b['households'].add(_hh_code)
        ht_val = _clean_household_category(_ht)
        if ht_val:
            b = type_buckets.setdefault(ht_val, {'people': 0, 'households': set()})
            b['people'] += 1
            if _hh_code:
                b['households'].add(_hh_code)

    household_prop_stats = _build_household_distribution(
        prop_buckets, prop_label_map, total_households, sort_by='households',
    )
    household_type_stats = _build_household_distribution(
        type_buckets, type_label_map, total_population, sort_by='population',
    )

    # 民族分布
    nation_stats = []
    nations = db.session.query(
        active_sub.c.nation, func.count(active_sub.c.id).label('cnt')
    ).filter(active_sub.c.nation.isnot(None)).group_by(
        active_sub.c.nation).order_by(db.desc('cnt')).all()
    for n, cnt in nations:
        if n:
            nation_stats.append({
                'name': n, 'count': cnt,
                'pct': round(cnt / total_population * 100, 1) if total_population else 0,
            })

    return {
        **counts,
        'group_stats': group_stats,
        'closure_rate': closure_rate,
        'age_labels': list(AGE_DISTRIBUTION_LABELS),
        'household_prop_stats': household_prop_stats,
        'household_type_stats': household_type_stats,
        'nation_stats': nation_stats,
        'medical_year': medical_year,
        'medical_total': medical_total,
        'medical_paid': medical_paid,
        'medical_paid_rate': medical_paid_rate,
        'medical_state_paid': medical_state_paid,
        'medical_deductible': medical_deductible,
        'medical_group_stats': medical_group_stats,
        'medical_years': medical_years,
        'medical_delta': medical_delta,
    }


def _stats_payload():
    """统计响应体（dashboard 与大屏共用；键集合与基线等价）。

    Patch 238：实时部分 SQL 聚合（43–49 条 → ≤10 条）+ 整包 30s 缓存；
    key 按数据库 URI 隔离（多 app/测试库互不串缓存），条目同时绑定 counts 稳定签名
    与实时数据指纹（居民/医保/纠纷/字典任意写入即重算，直调 _stats_payload 也保鲜）。
    """
    from utils import agg_cache
    counts = get_dashboard_counts()
    sig = _counts_signature(counts)
    data_fp = _stats_data_fingerprint()
    uri_hash = hashlib.sha1(
        str(current_app.config.get('SQLALCHEMY_DATABASE_URI', '')).encode('utf-8')
    ).hexdigest()[:12]
    key = agg_cache.make_key(_STATS_PAYLOAD_KEY, uri_hash)

    def _accept(entry):
        return (isinstance(entry, dict)
                and entry.get('sig') == sig
                and entry.get('data_fp') == data_fp)

    def _compute():
        return {'sig': sig, 'data_fp': data_fp, 'payload': _build_stats_payload(counts)}

    entry = agg_cache.get_or_compute(
        key, _compute, ttl=STATS_PAYLOAD_TTL, accept=_accept,
    )
    return entry['payload']


@dashboard_bp.route('/api/dashboard/stats')
@login_required
def dashboard_stats():
    return jsonify({'success': True, 'data': _stats_payload()})
