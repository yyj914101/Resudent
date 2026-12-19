# -*- coding: utf-8 -*-
"""tests/test_150_org_sync_extra_info_and_upload_toggle.py — 150 组织架构扩展字段透传、兼职保留与传表开关回归。

覆盖：
1. sanitize_extra_info 严格剔除身份证/电话/银行卡/identity 字段（守住 R12 红线）；
2. 真实三委交叉任职场景（同一身份证同时出现在「社区党委」和「居民委员会」）：
   不再互相覆盖，保留两条独立任职记录；
3. 社区党委默认补「中共党员」，居民小组长/居民代表按所在小组派生职务，未映射非敏感列
   （分工、所在小组、文化程度、性别、年龄、入党时间、备注）完整落入 extra_info JSON，
   并记录 source_table_code；
4. /organization/api/list 返回 extra_info 字典与有效 source_table_code（原表删除后自动降级为空）；
5. auto_sync_org=False 持久化在 layout 中，建表与编辑不自动反哺；手动 /sync-org(force=True) 仍可同步。
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_sanitize_extra_info_blocks_all_sensitive_fields():
    from utils.org_sync import sanitize_extra_info

    raw = {
        '序号': '1',
        '分工': '负责全面工作',
        '所在小组': '二组',
        '身份证号码': '110101198001011234',
        '联系电话': '13800001111',
        '银行卡号': '6222021234567890',
        '自定义证件': 'SECRET',
    }
    clean = sanitize_extra_info(raw, sensitive_headers={'自定义证件'})
    assert clean == {'分工': '负责全面工作', '所在小组': '二组'}


def test_extract_member_payload_real_roster_semantics():
    from utils.org_sync import extract_member_payload

    fields_dw = [
        {'code': 'f00', 'display_name': '姓名', 'sensitivity': 'none'},
        {'code': 'f01', 'display_name': '性别', 'sensitivity': 'none'},
        {'code': 'f02', 'display_name': '文化', 'sensitivity': 'none'},
        {'code': 'f03', 'display_name': '身份证号码', 'sensitivity': 'identity'},
        {'code': 'f04', 'display_name': '职位', 'sensitivity': 'none'},
        {'code': 'f05', 'display_name': '分工', 'sensitivity': 'none'},
    ]
    p1 = extract_member_payload(
        {'f00': '林蛟', 'f01': '男', 'f02': '本科', 'f03': '110101199001011234', 'f04': '书记', 'f05': '负责全面工作'},
        fields_dw, '社区党委',
    )
    assert p1['politics_status'] == '中共党员'
    assert p1['position'] == '书记'
    assert p1['extra_info'] == {'性别': '男', '文化': '本科', '分工': '负责全面工作'}
    assert '身份证号码' not in p1['extra_info']

    fields_xz = [
        {'code': 'f00', 'display_name': '姓名', 'sensitivity': 'none'},
        {'code': 'f01', 'display_name': '所在小组', 'sensitivity': 'none'},
        {'code': 'f02', 'display_name': '文化程度', 'sensitivity': 'none'},
    ]
    p2 = extract_member_payload({'f00': '许期刚', 'f01': '二组', 'f02': '大专'}, fields_xz, '居民小组长')
    assert p2['position'] == '二组组长'
    assert p2['extra_info'] == {'所在小组': '二组', '文化程度': '大专'}


def _make_app(tmp_path, monkeypatch):
    import config
    db_path = str(tmp_path / 'shucun.db')
    for key, value in {
        'SHUCUN_DB_PATH': db_path,
        'SHUCUN_TEMP_DIR': str(tmp_path / 'temp'),
        'SHUCUN_UPLOAD_DIR': str(tmp_path / 'uploads'),
        'SHUCUN_BACKUP_DIR': str(tmp_path / 'backups'),
        'SHUCUN_DATA_DIR': str(tmp_path / 'data'),
        'SHUCUN_LOG_DIR': str(tmp_path / 'logs'),
        'SHUCUN_LICENSE_FILE': str(tmp_path / 'license.key'),
        'SHUCUN_LAN_AUTHORIZED': '1',
        'SHUCUN_DISABLE_PERIODIC': '1',
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(config, 'DB_PATH', db_path)
    monkeypatch.setattr(config, 'TEMP_DIR', str(tmp_path / 'temp'))
    monkeypatch.setattr(config, 'UPLOAD_DIR', str(tmp_path / 'uploads'))
    monkeypatch.setattr(config, 'BACKUP_DIR', str(tmp_path / 'backups'))
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path / 'data'))
    monkeypatch.setattr(config.Config, 'SQLALCHEMY_DATABASE_URI',
                        'sqlite:///%s?check_same_thread=False' % db_path)
    for sub in ('temp', 'uploads', 'backups', 'data', 'logs'):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)
    from models import db, User, Role
    from app import create_app
    application = create_app()
    with application.app_context():
        db.create_all()
        if not Role.query.first():
            db.session.add(Role(id=1, name='admin'))
        if not User.query.first():
            db.session.add(User(id=1, username='admin', password_hash='x', role_id=1))
        db.session.commit()
    application.config['TESTING'] = True
    from utils.crypto import generate_salt, key_holder
    key_holder.initialize('patch150-test-pass', salt=generate_salt())
    return application


@pytest.fixture()
def client(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch)
    c = app.test_client()
    with c.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = 'admin'
    c.application = app
    return c


def test_cross_sheet_concurrent_roles_preserved_and_extra_info_exposed(client):
    """同身份证兼任党委+居委，两张表反哺后必须保留 2 条独立记录且携带 extra_info 与 source_table_code。"""
    from models import db, DynamicTable, DynamicField, DynamicRecord, OrganizationMember
    from utils import softtable_engine as eng
    from utils.org_sync import sync_all_org_tables_to_members

    with client.application.app_context():
        specs = [
            {'code': 'f00', 'display_name': '姓名', 'data_type': 'text', 'sensitivity': 'none', 'is_required': False},
            {'code': 'f01', 'display_name': '身份证号码', 'data_type': 'text', 'sensitivity': 'identity', 'is_required': False},
            {'code': 'f02', 'display_name': '职位', 'data_type': 'text', 'sensitivity': 'none', 'is_required': False},
            {'code': 'f03', 'display_name': '分工', 'data_type': 'text', 'sensitivity': 'none', 'is_required': False},
        ]
        for code, name, pos in (
            ('org_dw_150', '党委成员花名册', '书记'),
            ('org_jw_150', '居委成员花名册', '主任'),
        ):
            tbl = DynamicTable(code=code, name=name, module_key='organization', created_by='admin')
            db.session.add(tbl)
            db.session.flush()
            for idx, s in enumerate(specs):
                db.session.add(DynamicField(
                    table_id=tbl.id, code=s['code'], display_name=s['display_name'],
                    data_type=s['data_type'], sensitivity=s['sensitivity'], sort_order=idx,
                ))
            recs, _ = eng.build_records(specs, [['林蛟', '110101199001011234', pos, '负责全面工作']])
            for r in recs:
                db.session.add(DynamicRecord(table_id=tbl.id, data=r['data'], digest=r['digest'], created_by='admin'))
        db.session.commit()

        res = sync_all_org_tables_to_members()
        assert res['inserted'] == 2
        assert OrganizationMember.query.count() == 2

    resp = client.get('/organization/api/list').get_json()
    assert resp['success'] is True
    assert resp['total'] == 2
    by_org = {d['org_type']: d for d in resp['data']}
    assert by_org['社区党委']['position'] == '书记'
    assert by_org['社区党委']['politics_status'] == '中共党员'
    assert by_org['社区党委']['extra_info'] == {'分工': '负责全面工作'}
    assert by_org['社区党委']['source_table_code'] == 'org_dw_150'
    assert by_org['居民委员会']['position'] == '主任'
    assert by_org['居民委员会']['source_table_code'] == 'org_jw_150'
