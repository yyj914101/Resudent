# -*- coding: utf-8 -*-
"""全局搜索快捷候选与居民 360° 个人全景信息聚合服务（Patch 221）。

安全边界：
- 居民主档和同户成员要求 ``resident.view``，未成年人继续遵守行级可见性；
- 每块业务数据只按真实来源模块的 ``<module>.view`` 权限读取；
- 未授权板块只返回 ``allowed=False``，不携带业务状态、金额、日期或明细；
- 身份证号、手机号默认始终脱敏；只有显式明文请求且具备 ``view_sensitive``
  时才返回完整字段，路由层负责二次鉴权和审计。
"""
from datetime import datetime
import re

from sqlalchemy import or_

from models import db
from models.care_target import CareTarget, SpecialSupport, UnsupportedChild
from models.dibao import Dibao
from models.disabled import Disabled
from models.elder_subsidy import ElderSubsidy
from models.medical_insurance import MedicalInsurance
from models.party import PartyMember
from models.resident import Resident
from models.resident_tag import ResidentTag
from models.retired_person import RetiredPerson
from models.subsidy_project import SubsidyProject, SubsidyRecord
from models.veteran import Veteran
from models.welfare_flex_subsidy import WelfareFlexSubsidy
from models.welfare_job import WelfareJob
from models.youshu import Youshu
from utils.crypto import key_holder, sha256_hash
from utils.masking import (
    can_see_children,
    is_plain_display_mode_enabled,
    mask_id_card,
    mask_phone,
    user_can_view_sensitive,
)
from utils.resident_search_index import indexed_fragment_candidate_rows
from utils.medical_field_catalog import PENSION_INSURANCE_TYPE
from utils.permissions import user_has_permission
from utils.tag_backfill import (
    TAG_CARE_ELDER,
    TAG_CARE_KUNJING,
    TAG_CARE_LIUSHOU,
    TAG_DIBAO,
    TAG_DISABLED,
    TAG_ELDER_SUBSIDY,
    TAG_SPECIAL,
    TAG_VETERAN,
    TAG_YOUSHU,
)

_PAID_TRUE = ('是', '已缴', '已缴费', '已交')
_CERT_TRUE = ('已认证', '已通过', '通过', '正常', '是', '已完成')
_CERT_FALSE = ('未认证', '待认证', '超期', '逾期', '未通过', '否')
_INACTIVE_STATUSES = frozenset({'失效', 'invalid'})
_ID_CARD_RE = re.compile(r'^\d{17}[\dXx]$')
_ID_FUZZY_NUM_RE = re.compile(r'^\d{3,16}[\dXx]?$')

_TAG_MODULE_MAP = {
    TAG_DIBAO: 'dibao',
    TAG_ELDER_SUBSIDY: 'dibao',
    TAG_YOUSHU: 'dibao',
    TAG_DISABLED: 'disabled',
    TAG_CARE_ELDER: 'care',
    TAG_CARE_LIUSHOU: 'care',
    TAG_CARE_KUNJING: 'care',
    TAG_SPECIAL: 'care',
    TAG_VETERAN: 'veteran',
}
_CHILD_TAGS = frozenset({TAG_CARE_LIUSHOU, TAG_CARE_KUNJING})


def _safe_decrypt(obj, field: str) -> str:
    enc = getattr(obj, f'{field}_enc', None)
    if enc and key_holder.is_initialized:
        try:
            val = key_holder.decrypt(enc)
            if val:
                return val
        except Exception:
            pass
    return getattr(obj, field, None) or ''


def _calc_age(birth_date):
    if not birth_date:
        return ''
    now = datetime.now()
    return now.year - birth_date.year - ((now.month, now.day) < (birth_date.month, birth_date.day))


def _to_float(val) -> float:
    if val is None or val == '':
        return 0.0
    try:
        return float(val)
    except (TypeError, ValueError):
        return 0.0


def _date_text(value) -> str:
    if not value:
        return ''
    return value.strftime('%Y-%m-%d') if hasattr(value, 'strftime') else str(value)


def _id_hash_for(resident: Resident, raw_id_card: str) -> str:
    if getattr(resident, 'id_card_hash', None):
        return resident.id_card_hash
    if raw_id_card:
        return sha256_hash(raw_id_card.strip().upper())
    return ''


def _is_truthy_flag(val) -> bool:
    return str(val or '').strip() in ('是', '1', 'True', 'true', '在保', '有效')


def _is_active_record(record) -> bool:
    if record is None:
        return False
    if not hasattr(record, 'status'):
        return True
    status = getattr(record, 'status', None)
    if status is None or str(status).strip() == '':
        return True
    return str(status).strip().lower() not in _INACTIVE_STATUSES


def _active_rows(rows):
    return [row for row in rows if _is_active_record(row)]


def get_profile_resident(user, resident_id: int):
    """返回当前用户可查看的居民主档；不存在或受儿童行级限制时统一返回 None。"""
    resident = db.session.get(Resident, resident_id)
    if not resident:
        return None
    age = _calc_age(resident.birth_date)
    if isinstance(age, int) and age < 18 and not can_see_children(user):
        return None
    return resident


def _visible_tag_codes(rows, permissions, allow_children):
    visible = []
    for tag in rows:
        code = (tag.tag_code or '').strip()
        if not code:
            continue
        if code in _CHILD_TAGS and not allow_children:
            continue
        module = _TAG_MODULE_MAP.get(code)
        # 未登记到模块映射的普通/人工标签属于居民主档标签，受 resident.view 管辖。
        if module and not permissions.get(module, False):
            continue
        if code not in visible:
            visible.append(code)
    return visible


# Patch 242: cap per-request fuzzy candidate decryption verifications (2 decrypts each).
MAX_FUZZY_VERIFY_PER_REQUEST = 96


def _matches_fuzzy_digit_token(resident: Resident, token: str) -> bool:
    raw_id = re.sub(r'\s+', '', _safe_decrypt(resident, 'id_card')).upper()
    if raw_id and token in raw_id:
        return True
    raw_phone = re.sub(r'\D', '', _safe_decrypt(resident, 'phone'))
    if raw_phone and token in raw_phone:
        return True
    return False


def quick_search_residents(user, query_str: str, limit: int = 12, meta_out=None):
    """顶栏全局搜索快捷候选（Patch 228：支持姓名/户号/所在组 + 18位精确身份证 + 后12位/8位生日/尾号/手机号模糊检索）。"""
    kw = (query_str or '').strip()
    if not kw:
        return []
    limit = max(1, min(int(limit or 12), 25))

    conditions = [
        Resident.name.ilike(f'%{kw}%'),
        Resident.household_code.ilike(f'%{kw}%'),
    ]
    if len(kw) >= 2:
        conditions.append(Resident.village_group.ilike(f'%{kw}%'))
    normalized_id = re.sub(r'\s+', '', kw).upper()
    is_full_id = bool(_ID_CARD_RE.fullmatch(normalized_id))
    if is_full_id:
        conditions.append(Resident.id_card_hash == sha256_hash(normalized_id))
        conditions.append(Resident.id_card == normalized_id)

    rows = Resident.query.filter(or_(*conditions)).order_by(
        db.case((Resident.status.in_(('deceased', '死亡')), 1), else_=0),
        db.case((Resident.name == kw, 0), (Resident.household_code == kw, 1), else_=2),
        Resident.id.asc(),
    ).limit(limit * 3).all()

    seen_ids = {r.id for r in rows}

    is_fragment = (
        not is_full_id
        and len(normalized_id) >= 4
        and bool(_ID_FUZZY_NUM_RE.fullmatch(normalized_id))
    )
    if is_fragment:
        # Patch 242: single query returns ordered candidate rows; cap decrypt verifications per request.
        candidates, index_status = indexed_fragment_candidate_rows(normalized_id)
        if meta_out is not None:
            meta_out.update(index_status)
        checked = 0
        for candidate in candidates:
            if candidate.id in seen_ids:
                continue
            if checked >= MAX_FUZZY_VERIFY_PER_REQUEST:
                break
            checked += 1
            if _matches_fuzzy_digit_token(candidate, normalized_id):
                rows.append(candidate)
                seen_ids.add(candidate.id)
                if len(rows) >= limit * 3:
                    break
        rows.sort(key=lambda r: (
            1 if (r.status or '') in ('deceased', '死亡') else 0,
            0 if r.name == kw else (1 if r.household_code == kw else 2),
            r.id or 0,
        ))

    allow_children = can_see_children(user)
    can_dibao = user_has_permission(user, 'dibao.view')
    can_party = user_has_permission(user, 'party.view')
    can_medical = user_has_permission(user, 'medical_insurance.view')

    results = []
    for resident in rows:
        age = _calc_age(resident.birth_date)
        if not allow_children and isinstance(age, int) and age < 18:
            continue
        raw_id = _safe_decrypt(resident, 'id_card')
        results.append({
            'id': resident.id,
            'name': resident.name or '',
            'gender': resident.gender or '',
            'age': age,
            'relationship': resident.relationship or '',
            'village_group': resident.village_group or '',
            'household_code': resident.household_code or '',
            'household_type': resident.household_type or '',
            'household_property': resident.household_property or '',
            'id_card_masked': mask_id_card(raw_id),
            'status': resident.status or 'normal',
            'is_dibao': bool(
                can_dibao and (
                    _is_truthy_flag(resident.is_dibao)
                    or (resident.household_property or '').strip() == '低保户'
                )
            ),
            'is_party_member': bool(
                can_party and (
                    _is_truthy_flag(resident.is_party_member)
                    or '党员' in (resident.politics_status or '')
                )
            ),
            'can_medical': can_medical,
        })
        if len(results) >= limit:
            break
    return results


def build_resident_profile_360(user, resident_id: int, reveal_sensitive: bool = False):
    """按真实来源模块权限聚合居民 360° 信息。"""
    resident = get_profile_resident(user, resident_id)
    if not resident:
        return None

    age = _calc_age(resident.birth_date)
    raw_id = _safe_decrypt(resident, 'id_card')
    raw_phone = _safe_decrypt(resident, 'phone')
    id_hash = _id_hash_for(resident, raw_id)
    allow_children = can_see_children(user)
    can_sensitive = user_can_view_sensitive(user)

    permissions = {
        'dibao': user_has_permission(user, 'dibao.view'),
        'party': user_has_permission(user, 'party.view'),
        'medical_insurance': user_has_permission(user, 'medical_insurance.view'),
        'pension': user_has_permission(user, 'pension.view'),
        'subsidy': user_has_permission(user, 'subsidy.view'),
        'welfare': user_has_permission(user, 'welfare.view'),
        'disabled': user_has_permission(user, 'disabled.view'),
        'veteran': user_has_permission(user, 'veteran.view'),
        'care': user_has_permission(user, 'care.view'),
    }
    can_dibao = permissions['dibao']
    can_party = permissions['party']
    can_medical = permissions['medical_insurance']
    can_pension = permissions['pension']
    can_subsidy = permissions['subsidy']
    can_welfare = permissions['welfare']
    can_disabled = permissions['disabled']
    can_veteran = permissions['veteran']
    can_care = permissions['care']

    basic = {
        'id': resident.id,
        'name': resident.name or '',
        'gender': resident.gender or '',
        'age': age,
        'birth_date': _date_text(resident.birth_date),
        'nation': resident.nation or '',
        'village_group': resident.village_group or '',
        'grid': resident.grid or '',
        'address': resident.address or '',
        'relationship': resident.relationship or '',
        'household_code': resident.household_code or '',
        'household_name': resident.household_name or '',
        'household_type': resident.household_type or '',
        'household_property': resident.household_property or '',
        'education': resident.education or '',
        'occupation': resident.occupation or '',
        'marital_status': resident.marital_status or '',
        'status': resident.status or 'normal',
        'flow_status': resident.flow_status or '',
        'id_card_masked': mask_id_card(raw_id),
        'phone_masked': mask_phone(raw_phone),
        'can_view_sensitive': bool(can_sensitive),
        'default_reveal_sensitive': bool(can_sensitive and is_plain_display_mode_enabled()),
    }
    if reveal_sensitive and can_sensitive:
        basic['id_card_full'] = raw_id
        basic['phone_full'] = raw_phone

    family_members = []
    if resident.household_code:
        household_rows = Resident.query.filter(
            Resident.household_code == resident.household_code
        ).all()
        household_rows.sort(
            key=lambda member: (0 if (member.relationship or '') == '户主' else 1, member.id)
        )
        for member in household_rows:
            member_age = _calc_age(member.birth_date)
            if (
                not allow_children
                and isinstance(member_age, int)
                and member_age < 18
                and member.id != resident.id
            ):
                continue
            family_members.append({
                'id': member.id,
                'name': member.name or '',
                'relationship': member.relationship or '成员',
                'gender': member.gender or '',
                'age': member_age,
                'household_type': member.household_type or '',
                'status': member.status or 'normal',
                'is_current': member.id == resident.id,
            })

    subsidy_items = []

    # 1. 低保（连同高龄补贴、优抚沿用既有 dibao 权限位）
    dibao_info = {'allowed': False}
    if can_dibao:
        dibao_conditions = [Dibao.resident_id == resident.id]
        if id_hash:
            dibao_conditions.extend([
                Dibao.id_card_hash == id_hash,
                Dibao.household_id_card_hash == id_hash,
            ])
        dibao_rows = Dibao.query.filter(or_(*dibao_conditions)).order_by(Dibao.id.desc()).all()
        active_dibao = [
            row for row in _active_rows(dibao_rows)
            if not _is_truthy_flag(row.is_deceased)
        ]
        current_dibao = active_dibao[0] if active_dibao else None
        resident_flag = (
            _is_truthy_flag(resident.is_dibao)
            or (resident.household_property or '').strip() == '低保户'
        )
        # 历史存在软失效记录时不把失效记录或陈旧派生标记当成当前在保。
        is_dibao_active = bool(active_dibao) or ((not dibao_rows) and resident_flag)
        monthly_amount = _to_float(current_dibao.household_amount) if current_dibao else 0.0
        dibao_info = {
            'allowed': True,
            'active': is_dibao_active,
            'level': (
                current_dibao.dibao_type or current_dibao.sub_category or '低保户'
                if current_dibao else ('低保户' if is_dibao_active else '非低保')
            ),
            'monthly_amount': monthly_amount,
            'payment_month': (current_dibao.payment_month or '') if current_dibao else '',
            'start_date': _date_text(current_dibao.start_date) if current_dibao else '',
            'support_status': (current_dibao.support_status or '') if current_dibao else '',
            'module_url': '/dibao/',
        }
        if current_dibao and monthly_amount > 0 and is_dibao_active:
            subsidy_items.append({
                'type': f"低保金（{current_dibao.dibao_type or current_dibao.sub_category or '低保'}）",
                'period': current_dibao.payment_month or '按月发放',
                'amount': monthly_amount,
                'unit': '元/月',
                'status': current_dibao.support_status or '在保',
                'module': '低保管理',
                'module_url': '/dibao/',
            })

    # 2. 党员（仅身份证强关联，禁止按姓名回退）
    party_info = {'allowed': False}
    if can_party:
        party_member = None
        if id_hash:
            party_member = PartyMember.query.filter(
                PartyMember.id_card_hash == id_hash
            ).first()
        is_party = bool(party_member) or _is_truthy_flag(resident.is_party_member) or (
            '党员' in (resident.politics_status or '')
        )
        party_info = {
            'allowed': True,
            'active': is_party,
            'branch': (party_member.branch or '') if party_member else '',
            'join_date': _date_text(getattr(party_member, 'join_date', None)) if party_member else '',
            'member_type': (
                (party_member.member_type or '') if party_member else (resident.politics_status or '')
            ),
            'party_status': (
                (party_member.party_status or '') if party_member
                else ('党员' if is_party else '群众')
            ),
            'fee_note': (party_member.fee_note or '') if party_member else '',
            'module_url': '/party/',
        }

    # 3. 医保缴纳
    medical_info = {'allowed': False}
    if can_medical:
        medical_conditions = [MedicalInsurance.resident_id == resident.id]
        if id_hash:
            medical_conditions.append(MedicalInsurance.id_card_hash == id_hash)
        medical_rows = MedicalInsurance.query.filter(
            or_(*medical_conditions),
            MedicalInsurance.insurance_type != PENSION_INSURANCE_TYPE,
        ).order_by(
            MedicalInsurance.payment_year.desc(),
            MedicalInsurance.id.desc(),
        ).all()
        current_medical = medical_rows[0] if medical_rows else None
        paid = bool(
            current_medical and (
                str(current_medical.is_paid or '').strip() in _PAID_TRUE
                or _is_truthy_flag(current_medical.is_state_paid)
            )
        )
        medical_info = {
            'allowed': True,
            'has_record': bool(current_medical),
            'paid': paid,
            'year': current_medical.payment_year if current_medical else None,
            'is_paid_text': (
                current_medical.is_paid
                or ('政府资助' if _is_truthy_flag(current_medical.is_state_paid) else '未登记')
            ) if current_medical else '无参保记录',
            'insurance_type': (
                current_medical.insurance_type or '城乡居民医保'
            ) if current_medical else '',
            'insurance_status': (current_medical.insurance_status or '') if current_medical else '',
            'state_paid_identity': (
                current_medical.state_paid_identity or ''
            ) if current_medical else '',
            'module_url': '/medical-insurance/',
        }

    # 4. 农保 / 居保认证
    pension_info = {'allowed': False}
    if can_pension:
        pension_conditions = [MedicalInsurance.resident_id == resident.id]
        if id_hash:
            pension_conditions.append(MedicalInsurance.id_card_hash == id_hash)
        pension_rows = MedicalInsurance.query.filter(
            or_(*pension_conditions),
            MedicalInsurance.insurance_type == PENSION_INSURANCE_TYPE,
        ).order_by(
            MedicalInsurance.payment_year.desc(),
            MedicalInsurance.id.desc(),
        ).all()
        current_pension = pension_rows[0] if pension_rows else None

        retired_conditions = [RetiredPerson.resident_id == resident.id]
        if id_hash:
            retired_conditions.append(RetiredPerson.id_card_hash == id_hash)
        retired_rows = RetiredPerson.query.filter(
            or_(*retired_conditions)
        ).order_by(RetiredPerson.id.desc()).all()
        current_retired = next(iter(_active_rows(retired_rows)), None)

        cert_raw = ''
        if current_pension and (
            current_pension.benefit_cert_status or current_pension.verify_status
        ):
            cert_raw = str(
                current_pension.benefit_cert_status or current_pension.verify_status
            ).strip()
        elif current_retired and current_retired.verify_status:
            cert_raw = str(current_retired.verify_status).strip()

        certified = None
        if cert_raw:
            if any(keyword in cert_raw for keyword in _CERT_FALSE):
                certified = False
            elif any(keyword in cert_raw for keyword in _CERT_TRUE):
                certified = True

        has_pension_record = bool(current_pension or current_retired)
        pension_info = {
            'allowed': True,
            'has_record': has_pension_record,
            'certified': certified,
            'cert_status_text': cert_raw or (
                '已参保（暂无论证记录）' if has_pension_record else '无农保/退休记录'
            ),
            'year': current_pension.payment_year if current_pension else None,
            'is_paid_text': (current_pension.is_paid or '') if current_pension else '',
            'retire_nature': (current_retired.retire_nature or '') if current_retired else '',
            'unit_type': (current_retired.unit_type or '') if current_retired else '',
            'module_url': '/pension/',
        }

    # 5. 专项补贴
    if can_subsidy:
        subsidy_rows = db.session.query(
            SubsidyRecord, SubsidyProject
        ).outerjoin(
            SubsidyProject, SubsidyRecord.project_id == SubsidyProject.id
        ).filter(
            SubsidyRecord.resident_id == resident.id
        ).order_by(SubsidyRecord.id.desc()).all()
        added = 0
        for record, project in subsidy_rows:
            if not _is_active_record(record):
                continue
            subsidy_items.append({
                'type': (project.name if project else None) or '专项补贴',
                'period': record.period or _date_text(getattr(record, 'issue_date', None)),
                'amount': _to_float(record.amount),
                'unit': '元',
                'status': record.status or '已登记',
                'module': '补贴发放',
                'module_url': '/subsidy/',
            })
            added += 1
            if added >= 30:
                break

    # 高龄补贴、优抚沿用 dibao.view；特困供养归 care.view
    if can_dibao and id_hash:
        elder_rows = ElderSubsidy.query.filter(
            ElderSubsidy.id_card_hash == id_hash
        ).order_by(ElderSubsidy.id.desc()).all()
        for elder in _active_rows(elder_rows)[:5]:
            subsidy_items.append({
                'type': '高龄补贴',
                'period': elder.subsidy_month or '按月/季',
                'amount': _to_float(elder.total_amount) or _to_float(elder.standard_amount),
                'unit': '元',
                'status': elder.issue_status or '在享',
                'module': '高龄补贴',
                'module_url': '/elder-subsidy/',
            })

        youshu_rows = Youshu.query.filter(
            Youshu.id_card_hash == id_hash
        ).order_by(Youshu.id.desc()).all()
        for youshu in _active_rows(youshu_rows)[:5]:
            subsidy_items.append({
                'type': f"优抚补贴（{youshu.care_category or '优抚对象'}）",
                'period': '定期发放',
                'amount': _to_float(youshu.amount),
                'unit': '元',
                'status': youshu.support_status or '在享',
                'module': '优抚管理',
                'module_url': '/youshu/',
            })

    if can_care and id_hash:
        support_conditions = [SpecialSupport.household_id_card_hash == id_hash]
        support_conditions.append(SpecialSupport.account_holder_id_card_hash == id_hash)
        support_rows = SpecialSupport.query.filter(
            or_(*support_conditions)
        ).order_by(SpecialSupport.id.desc()).all()
        for support in _active_rows(support_rows)[:3]:
            subsidy_items.append({
                'type': f"特困供养（{support.support_mode or '特困'}）",
                'period': support.payment_month or '按月发放',
                'amount': _to_float(support.guarantee_amount),
                'unit': '元/月',
                'status': '在保',
                'module': '特困供养',
                'module_url': '/care/',
            })

    if can_welfare:
        flex_conditions = [WelfareFlexSubsidy.resident_id == resident.id]
        if id_hash:
            flex_conditions.append(WelfareFlexSubsidy.id_card_hash == id_hash)
        for flex in WelfareFlexSubsidy.query.filter(
            or_(*flex_conditions)
        ).order_by(WelfareFlexSubsidy.id.desc()).limit(10).all():
            subsidy_items.append({
                'type': f"灵活就业补贴（{flex.subsidy_type or '社保补贴'}）",
                'period': str(flex.apply_year or flex.batch_no or ''),
                'amount': _to_float(flex.amount),
                'unit': '元',
                'status': flex.apply_status or '已登记',
                'module': '灵活就业补贴',
                'module_url': '/welfare/',
            })
        if id_hash:
            for job in WelfareJob.query.filter(
                WelfareJob.id_card_hash == id_hash
            ).order_by(WelfareJob.id.desc()).limit(5).all():
                subsidy_items.append({
                    'type': f"公益性岗位补贴（{job.job_type or '公益岗'}）",
                    'period': f"{job.start_date or ''}~{job.end_date or '至今'}",
                    'amount': _to_float(job.monthly_amount),
                    'unit': '元/月',
                    'status': '在岗',
                    'module': '公益性岗位',
                    'module_url': '/welfare-job/',
                })

    # 6. 残疾人、退役军人与关爱对象
    extras = []
    if can_disabled:
        disabled_conditions = [Disabled.resident_id == resident.id]
        if id_hash:
            disabled_conditions.append(Disabled.id_card_hash == id_hash)
        disabled_rows = Disabled.query.filter(
            or_(*disabled_conditions)
        ).order_by(Disabled.id.desc()).all()
        disabled = next(iter(_active_rows(disabled_rows)), None)
        if disabled:
            extras.append({
                'label': '残疾人证',
                'value': f"{disabled.disability_type or '残疾'} {disabled.disability_level or ''}".strip(),
            })
            living = _to_float(disabled.subsidy_living)
            nursing = _to_float(disabled.subsidy_nursing)
            if living > 0:
                subsidy_items.append({
                    'type': '困难残疾人生活补贴',
                    'period': '按月发放',
                    'amount': living,
                    'unit': '元/月',
                    'status': '在享',
                    'module': '残疾人管理',
                    'module_url': '/disabled/',
                })
            if nursing > 0:
                subsidy_items.append({
                    'type': '重度残疾人护理补贴',
                    'period': '按月发放',
                    'amount': nursing,
                    'unit': '元/月',
                    'status': '在享',
                    'module': '残疾人管理',
                    'module_url': '/disabled/',
                })
        else:
            extras.append({'label': '残疾人证', 'value': '否'})

    if can_veteran and id_hash:
        veteran = Veteran.query.filter(Veteran.id_card_hash == id_hash).first()
        extras.append({
            'label': '退役军人',
            'value': (
                f"是（{veteran.retire_category or veteran.key_group_category or '已建档'}）"
                if veteran else '否'
            ),
        })

    if can_care:
        care_conditions = [CareTarget.resident_id == resident.id]
        if id_hash:
            care_conditions.append(CareTarget.id_card_hash == id_hash)
        care_rows = CareTarget.query.filter(
            or_(*care_conditions)
        ).order_by(CareTarget.id.desc()).all()
        care_target = next(iter(_active_rows(care_rows)), None)
        if care_target and (
            care_target.target_type != '儿童'
            or allow_children
        ):
            extras.append({
                'label': '重点关爱',
                'value': (
                    care_target.care_type
                    or care_target.elder_type
                    or care_target.child_type
                    or care_target.target_type
                    or '已纳入'
                ),
            })
        if id_hash and allow_children:
            unsupported = UnsupportedChild.query.filter(
                UnsupportedChild.id_card_hash == id_hash
            ).first()
            if unsupported and _to_float(unsupported.amount) > 0:
                subsidy_items.append({
                    'type': '事实无人抚养儿童补贴',
                    'period': '按月发放',
                    'amount': _to_float(unsupported.amount),
                    'unit': '元/月',
                    'status': '在享',
                    'module': '关爱服务',
                    'module_url': '/care/',
                })

    tag_rows = ResidentTag.query.filter_by(resident_id=resident.id).all()
    tags = _visible_tag_codes(_active_rows(tag_rows), permissions, allow_children)
    extras.append({
        'label': '有效人群标签',
        'value': '、'.join(tags) if tags else '无',
    })

    subsidy_total = round(
        sum(_to_float(item.get('amount')) for item in subsidy_items),
        2,
    )
    subsidy_sources = [
        can_dibao,
        can_subsidy,
        can_welfare,
        can_disabled,
        can_care,
    ]
    return {
        'basic': basic,
        'family_members': family_members,
        'dibao': dibao_info,
        'party': party_info,
        'medical': medical_info,
        'pension': pension_info,
        'subsidies': {
            'allowed': any(subsidy_sources),
            'items': subsidy_items,
            'total_amount': subsidy_total,
            'hidden_sources': sum(1 for allowed in subsidy_sources if not allowed),
        },
        'extras': extras,
    }
