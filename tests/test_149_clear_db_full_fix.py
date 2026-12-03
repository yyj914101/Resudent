# -*- coding: utf-8 -*-
"""tests/test_149_clear_db_full_fix.py — 149 数据库安全「一键清空数据」全量清空与外键安全回归。

覆盖：
1. 开启 PRAGMA foreign_keys=ON 且存在子表外键（ResidentTag 引用 Resident）时，清空不得因外键失败而回滚；
2. 覆盖清退 OrganizationMember、ImportBatch、自定义软表（DynamicTable/Field/Record）及所有业务表；
3. 保留系统配置（User/Role/DictCategory/DictItem）以及 15 张系统内置软表壳子（仅清其数据行）。
"""
import os
import sys

import pytest
from werkzeug.security import generate_password_hash

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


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
        u = User.query.filter_by(username='admin').first()
        if not u:
            u = User(id=1, username='admin', password_hash=generate_password_hash('Admin@123'), role_id=1)
            db.session.add(u)
        else:
            u.password_hash = generate_password_hash('Admin@123')
        db.session.commit()
    application.config['TESTING'] = True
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


def test_clear_db_wipes_all_business_tables_and_preserves_system_and_builtins(client):
    from models import (
        db, User, Role, Resident, ResidentTag, OrganizationMember,
        DynamicTable, DynamicField, DynamicRecord, ImportBatch,
    )

    with client.application.app_context():
        r = Resident(name='测试居民', status='normal')
        db.session.add(r)
        db.session.flush()
        db.session.add(ResidentTag(resident_id=r.id, tag_code='低保', source='manual'))
        db.session.add(OrganizationMember(org_type='社区党委', name='张书记', is_current=True))
        db.session.add(ImportBatch(batch_id='b_clear_1', source_file='a.xlsx',
                                   source_hash='h_clear', status='done', operator=1))

        # 自定义软表（应被整表清除）
        custom_tbl = DynamicTable(code='custom_org_clear', name='自定义花名册',
                                  module_key='organization', created_by='admin')
        db.session.add(custom_tbl)
        db.session.flush()
        db.session.add(DynamicField(table_id=custom_tbl.id, code='f00', display_name='姓名',
                                    data_type='text', sensitivity='none', sort_order=0))
        db.session.add(DynamicRecord(table_id=custom_tbl.id, data='{"f00":"张三"}', created_by='admin'))

        # 内置固定表（仅清记录，保留壳子）
        builtin_tbl = DynamicTable.query.filter_by(code='gov_mental_health').first()
        if not builtin_tbl:
            builtin_tbl = DynamicTable(code='gov_mental_health', name='严重精神障碍患者台账',
                                       module_key='governance', created_by='system')
            db.session.add(builtin_tbl)
            db.session.flush()
        db.session.add(DynamicRecord(table_id=builtin_tbl.id, data='{"name":"李四"}', created_by='admin'))
        db.session.commit()

    resp = client.post('/backup/api/clear-db', data={'password': 'Admin@123'})
    body = resp.get_json()
    assert body['success'] is True, body

    with client.application.app_context():
        assert Resident.query.count() == 0
        assert ResidentTag.query.count() == 0
        assert OrganizationMember.query.count() == 0
        assert ImportBatch.query.count() == 0
        assert DynamicRecord.query.count() == 0
        assert DynamicTable.query.filter_by(code='custom_org_clear').first() is None
        # 保留系统配置与内置表壳子
        assert User.query.count() >= 1
        assert Role.query.count() >= 1
        assert DynamicTable.query.filter_by(code='gov_mental_health').first() is not None
