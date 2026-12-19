# -*- coding: utf-8 -*-
"""utils.org_sync — 机构管理软表 → OrganizationMember 自动静默单向反哺（方案 A · 补丁 C-1）。

设计红线：
  - 软表 V2 承担三委/小组长/居民代表花名册的日常维护与 A4 套打；
  - 挂入 `organization` 模块的软表在批量建表、追加导入或行编辑保存时，自动调用
    `sync_org_table_to_members(table)` 单向同步至 `organization_members`；
  - 去重策略：优先按 `id_card_hash` 匹配，无身份证号时按 `org_type + name` 匹配；
  - 只新增/更新现任成员（`is_current=True`），绝不删除或篡改历史离任记录（`is_current=False`）。
"""
import json
import re


# 150：全站可复用 R12 敏感列过滤红线——写入 extra_info JSON 前强制剔除所有敏感身份/联络/金融字段
_EXTRA_SENSITIVE_KEYWORDS = (
    '身份证', '证件号', '证件号码', '公民身份',
    '手机', '电话', '联系方式',
    '银行卡', '银行账号', '卡号', '一卡通', '社保卡', '密码',
)
_EXTRA_IGNORED_HEADERS = frozenset({'序号', '编号', 'id', 'ID', '#'})


def sanitize_extra_info(raw_extra: dict, sensitive_headers=None) -> dict:
    """150：全站可复用的扩展 JSON 脱敏过滤门（严格遵守 R12，绝不把敏感明文落入 JSON 列）。"""
    sens_set = set(sensitive_headers or ())
    clean = {}
    for k, v in (raw_extra or {}).items():
        ks = re.sub(r'[\s*＊]+', '', str(k or ''))
        if not ks or ks in _EXTRA_IGNORED_HEADERS or ks in sens_set:
            continue
        if any(kw in ks for kw in _EXTRA_SENSITIVE_KEYWORDS):
            continue
        vs = str(v or '').strip()
        if not vs:
            continue
        clean[ks[:40]] = vs[:300]
    return clean


_ORG_TYPE_HINTS = (
    ('党委', '社区党委'),
    ('支部', '社区党委'),
    ('监委', '居务监督委员会'),
    ('监督', '居务监督委员会'),
    ('居委', '居民委员会'),
    ('村委', '村民委员会'),
    ('小组长', '居民小组长'),
    ('组长', '居民小组长'),
    ('代表', '居民代表'),
)


_NAME_FALLBACK_HEADERS = frozenset({
    '成员', '人员', '代表', '组长', '小组长', '委员', '负责人', '名单', '名称', '人名',
})
_NON_PERSON_NAMES = frozenset({'合计', '小计', '总计', '汇总', '备注', '序号', '姓名', '成员姓名'})


def infer_org_type(table_name: str, fallback: str = '社区组织') -> str:
    """从软表名称推断 OrganizationMember.org_type（146：多 Sheet 优先匹配子表后缀段）。"""
    s = str(table_name or '').strip()
    if not s:
        return fallback
    # 形如「1、社区三委、小组长、居民代表成员花名册 - 居委会」时优先匹配末段子表名
    parts = [p.strip() for p in re.split(r'[-—–|·/]', s) if p.strip()]
    candidates = ([parts[-1]] if len(parts) > 1 else []) + [s]
    for seg in candidates:
        for kw, label in _ORG_TYPE_HINTS:
            if kw in seg:
                return label
    return s[:40]


def extract_member_payload(row: dict, fields: list, default_org_type: str) -> dict:
    """按列名语义从解码后的软表行提取机构成员标准核心字段 + 非敏感扩展 JSON（150）。"""
    out = {
        'org_type': default_org_type,
        'name': '',
        'position': '',
        'id_card': '',
        'phone': '',
        'politics_status': '',
        'extra_info': {},
    }
    fallback_name = ''
    raw_extra = {}
    sensitive_headers = set()
    group_label = ''

    for f in fields:
        dn = re.sub(r'[\s*＊]+', '', str(f.get('display_name') or ''))
        if f.get('sensitivity') == 'identity':
            sensitive_headers.add(dn)
        val = str(row.get(f['code']) or '').strip()
        if not val:
            continue
        if '姓名' in dn and not out['name']:
            out['name'] = val[:50]
        elif dn in _NAME_FALLBACK_HEADERS and not fallback_name:
            fallback_name = val[:50]
        elif any(k in dn for k in ('职务', '职位', '岗位')) and not out['position']:
            out['position'] = val[:50]
        elif any(k in dn for k in ('身份证', '证件号')) and not out['id_card']:
            out['id_card'] = val[:18]
        elif any(k in dn for k in ('电话', '手机', '联系方式')) and not out['phone']:
            out['phone'] = val[:120]
        elif '政治面貌' in dn and not out['politics_status']:
            out['politics_status'] = val[:20]
        elif any(k in dn for k in ('机构', '组织', '委员会', '所属班子')) and '成员' not in dn:
            out['org_type'] = val[:50]
        else:
            # 150：未映射的非敏感列（分工、所在小组、文化程度、性别、年龄、入党时间、备注等）收入扩展 JSON
            if any(k in dn for k in ('所在小组', '所在组', '小组', '村组')) and not group_label:
                group_label = val[:30]
            raw_extra[dn] = val

    if not out['name'] and fallback_name:
        out['name'] = fallback_name
    if out['name'] in _NON_PERSON_NAMES or out['name'].isdigit():
        out['name'] = ''

    # 150：真实花名册语义补全（党委默认中共党员；小组长/居民代表无职务列时由所在小组派生）
    if out['org_type'] == '社区党委' and not out['politics_status']:
        out['politics_status'] = '中共党员'
    if not out['position'] and out['org_type'] in ('居民小组长', '居民代表'):
        if group_label:
            grp = group_label if ('组' in group_label) else (group_label + '组')
            suffix = '组长' if out['org_type'] == '居民小组长' else '居民代表'
            out['position'] = (grp + suffix)[:50]
        else:
            out['position'] = out['org_type']

    out['extra_info'] = sanitize_extra_info(raw_extra, sensitive_headers=sensitive_headers)
    return out


def sync_org_table_to_members(table) -> dict:
    """将单张 module_key='organization' 的软表静默单向同步到 OrganizationMember。

    返回 {'inserted': int, 'updated': int, 'skipped': int}。
    """
    if not table or table.module_key != 'organization':
        return {'inserted': 0, 'updated': 0, 'skipped': 0}

    from models import DynamicField, DynamicRecord, OrganizationMember, db
    from utils import softtable_engine as eng
    from utils.crypto import key_holder, sha256_hash
    from utils.sensitive_fields import make_sensitive_helpers

    fields_rows = (DynamicField.query.filter_by(table_id=table.id)
                   .order_by(DynamicField.sort_order.asc(), DynamicField.id.asc()).all())
    specs = [{
        'code': f.code,
        'display_name': f.display_name,
        'data_type': f.data_type,
        'sensitivity': f.sensitivity,
        'dict_category_code': f.dict_category_code,
    } for f in fields_rows]
    records = DynamicRecord.query.filter_by(table_id=table.id).order_by(DynamicRecord.id.asc()).all()
    if not specs or not records:
        return {'inserted': 0, 'updated': 0, 'skipped': 0}

    decoded = eng.decode_records(specs, records, reveal=True)
    sens_cfg = {
        'id_card': ('id_card_enc', 'id_card_hash', None),
        'phone': ('phone_enc', 'phone_hash', None),
    }
    _, _set_enc, _ = make_sensitive_helpers(OrganizationMember, sens_cfg, key_holder)
    default_org = infer_org_type(table.name)

    inserted = updated = skipped = 0
    for row in decoded:
        data = extract_member_payload(row, specs, default_org)
        if not data['name']:
            skipped += 1
            continue

        # 150：严格按 (id_card_hash, org_type) 或 (org_type, name) 匹配，
        # 绝不跨 org_type 回退覆盖（保留三委交叉任职/一人多职完整履历）。
        existing = None
        if data['id_card']:
            h = sha256_hash(data['id_card'].upper())
            existing = OrganizationMember.query.filter_by(
                id_card_hash=h, org_type=data['org_type']
            ).first()
        if not existing:
            existing = OrganizationMember.query.filter_by(
                org_type=data['org_type'], name=data['name']
            ).first()

        extra_json = json.dumps(data['extra_info'], ensure_ascii=False) if data['extra_info'] else None

        if existing:
            if data['position']:
                existing.position = data['position']
            if data['politics_status']:
                existing.politics_status = data['politics_status']
            if data['id_card']:
                _set_enc(existing, 'id_card', data['id_card'])
            if data['phone']:
                _set_enc(existing, 'phone', data['phone'])
            if extra_json is not None:
                existing.extra_info = extra_json
            existing.source_table_code = table.code
            updated += 1
        else:
            rec = OrganizationMember(
                org_type=data['org_type'],
                name=data['name'],
                position=data['position'],
                politics_status=data['politics_status'],
                is_current=True,
                extra_info=extra_json,
                source_table_code=table.code,
            )
            if data['id_card']:
                _set_enc(rec, 'id_card', data['id_card'])
            if data['phone']:
                _set_enc(rec, 'phone', data['phone'])
            db.session.add(rec)
            inserted += 1

    db.session.commit()
    return {'inserted': inserted, 'updated': updated, 'skipped': skipped}


def sync_all_org_tables_to_members() -> dict:
    """146：扫描全部挂入 organization 模块的软表，一键全量反哺 OrganizationMember。"""
    import logging
    from models import DynamicTable, db

    tables = (DynamicTable.query.filter_by(module_key='organization')
              .order_by(DynamicTable.id.asc()).all())
    total_inserted = total_updated = total_skipped = 0
    errors = []
    for tbl in tables:
        try:
            res = sync_org_table_to_members(tbl)
            total_inserted += res.get('inserted', 0)
            total_updated += res.get('updated', 0)
            total_skipped += res.get('skipped', 0)
        except Exception as exc:
            db.session.rollback()
            logging.getLogger('shucun').warning(
                '批量同步组织架构软表 %s（%s）失败：%s', tbl.code, tbl.name, exc, exc_info=True)
            errors.append({'code': tbl.code, 'name': tbl.name, 'error': str(exc)})
    return {
        'tables': len(tables),
        'inserted': total_inserted,
        'updated': total_updated,
        'skipped': total_skipped,
        'errors': errors,
    }
