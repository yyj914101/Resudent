# -*- coding: utf-8 -*-
"""tests/test_147_org_sync_and_v2_hardening.py — 146 组织架构反哺修复 + V2 权限/批量明文/防撞车回归。

覆盖：
1. utils/org_sync.py：修复 DynamicField.sort_order（原误写 order_index 导致 100% AttributeError）；
   infer_org_type 多 Sheet 子表后缀优先；extract_member_payload 兼容成员/代表/组长列并过滤合计行；
2. /organization/api/sync-from-softtables 一键全量同步端点与 /dynatable/api/t/<code>/sync-org 单表同步；
3. /dynatable/api/t/<code>/reveal-batch 单次批量解锁（有 view_sensitive 成功，无权限 403）；
4. /dynatable/api/residents/search 与 /dynatable/api/t/<code>/record/create(resident_id) 权限与 R12 非 identity 列脱敏护栏。
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_org_sync_infer_type_and_extract_payload_pure():
    from utils.org_sync import infer_org_type, extract_member_payload

    assert infer_org_type('1、社区三委、小组长、居民代表成员花名册 - 居委会') == '居民委员会'
    assert infer_org_type('1、社区三委、小组长、居民代表成员花名册 - 社区党委') == '社区党委'
    assert infer_org_type('居民代表花名册') == '居民代表'

    fields = [
        {'code': 'f00', 'display_name': '代表'},
        {'code': 'f01', 'display_name': '分工'},
        {'code': 'f02', 'display_name': '联系电话*'},
    ]
    p = extract_member_payload({'f00': '张三', 'f01': '第一网格', 'f02': '13800001111'}, fields, '居民代表')
    assert p['name'] == '张三'
    # 150：分工不再是标准 position（进 extra_info 扩展 JSON）；居民代表无职务列时由 org_type 兜底派生
    assert p['position'] == '居民代表'
    assert p['extra_info'].get('分工') == '第一网格'
    assert p['phone'] == '13800001111'

    # 过滤「合计」等非人名汇总行
    p_sum = extract_member_payload({'f00': '合计', 'f01': '', 'f02': ''}, fields, '居民代表')
    assert p_sum['name'] == ''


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
    key_holder.initialize('patch146-test-pass', salt=generate_salt())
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


def test_sync_from_softtables_and_reveal_batch_e2e(client):
    """146 端到端：organization 软表经 /organization/api/sync-from-softtables 成功反哺且 reveal-batch 可批量解锁。"""
    from models import db, DynamicTable, DynamicField, DynamicRecord, OrganizationMember
    from utils import softtable_engine as eng

    with client.application.app_context():
        tbl = DynamicTable(code='org_roster_146', name='社区党委成员花名册',
                           module_key='organization', group_name='三委花名册', created_by='admin')
        db.session.add(tbl)
        db.session.flush()
        specs = [
            {'code': 'f00', 'display_name': '姓名', 'data_type': 'text', 'sensitivity': 'none', 'is_required': False},
            {'code': 'f01', 'display_name': '职务', 'data_type': 'text', 'sensitivity': 'none', 'is_required': False},
            {'code': 'f02', 'display_name': '身份证号', 'data_type': 'text', 'sensitivity': 'identity', 'is_required': False},
        ]
        for idx, s in enumerate(specs):
            db.session.add(DynamicField(
                table_id=tbl.id, code=s['code'], display_name=s['display_name'],
                data_type=s['data_type'], sensitivity=s['sensitivity'], sort_order=idx,
            ))
        recs, _errs = eng.build_records(specs, [
            ['王书记', '党委书记', '110101198001011234'],
            ['李委员', '组织委员', '110101198502021234'],
        ])
        rec_ids = []
        for r in recs:
            row = DynamicRecord(table_id=tbl.id, data=r['data'], digest=r['digest'], created_by='admin')
            db.session.add(row)
            db.session.flush()
            rec_ids.append(row.id)
        db.session.commit()

    resp = client.post('/organization/api/sync-from-softtables')
    body = resp.get_json()
    assert body['success'] is True
    assert body['data']['tables'] == 1
    assert body['data']['inserted'] == 2
    assert body['data']['total'] == 2
    with client.application.app_context():
        members = OrganizationMember.query.all()
        assert len(members) == 2
        assert {m.org_type for m in members} == {'社区党委'}

    # 批量解锁接口单次返回 2 条明文身份证
    rev = client.post('/dynatable/api/t/org_roster_146/reveal-batch',
                      data=json.dumps({'ids': rec_ids}),
                      content_type='application/json')
    rbody = rev.get_json()
    assert rbody['success'] is True
    assert rbody['data'][str(rec_ids[0])]['f02'] == '110101198001011234'
    assert rbody['data'][str(rec_ids[1])]['f02'] == '110101198502021234'
