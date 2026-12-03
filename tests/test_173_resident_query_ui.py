# -*- coding: utf-8 -*-
"""tests/test_173_resident_query_ui.py — 173 居民查询 ADR-022 后端 API 与交互契约单测（纯 Mock 数据）。"""
import os
import sys
from datetime import date

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture
def client_with_data(tmp_path, monkeypatch):
    import config
    db_path = str(tmp_path / 'shucun.db')
    for k, v in {
        'SHUCUN_DB_PATH': db_path,
        'SHUCUN_TEMP_DIR': str(tmp_path / 'temp'),
        'SHUCUN_UPLOAD_DIR': str(tmp_path / 'uploads'),
        'SHUCUN_BACKUP_DIR': str(tmp_path / 'backups'),
        'SHUCUN_DATA_DIR': str(tmp_path / 'data'),
        'SHUCUN_LAN_AUTHORIZED': '1',
    }.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(config, 'DB_PATH', db_path)
    monkeypatch.setattr(
        config.Config,
        'SQLALCHEMY_DATABASE_URI',
        f'sqlite:///{db_path}?check_same_thread=False',
    )
    from app import create_app
    from models import db, Resident, ResidentTag
    from utils.crypto import key_holder, sha256_hash

    app = create_app()
    app.config['TESTING'] = True
    if not key_holder.is_initialized:
        key_holder.initialize('test-passphrase-173', iterations=1000)

    with app.app_context():
        r1 = Resident(
            household_code='H9001', household_name='测试户主一', name='测试户主一',
            id_card='51010419600101001X', id_card_hash=sha256_hash('51010419600101001X'),
            phone='13800009001', phone_hash=sha256_hash('13800009001'),
            gender='男', nation='汉族', birth_date=date(1960, 1, 1),
            relationship='户主', village_group='1组', address='测试社区1栋1号',
            household_type='城镇户口', politics_status='中共党员',
            household_property='低保户', status='normal', flow_status='常住',
        )
        r2 = Resident(
            household_code='H9001', household_name='测试户主一', name='测试成员二',
            id_card='51010419620202002X', id_card_hash=sha256_hash('51010419620202002X'),
            phone='13800009002', phone_hash=sha256_hash('13800009002'),
            gender='女', nation='汉族', birth_date=date(1962, 2, 2),
            relationship='配偶', village_group='1组', address='测试社区1栋1号',
            household_type='城镇户口', politics_status='群众',
            status='normal', flow_status='常住',
        )
        r3 = Resident(
            household_code='H9002', household_name='测试流入三', name='测试流入三',
            id_card='51010419750303003X', id_card_hash=sha256_hash('51010419750303003X'),
            phone='13800009003', phone_hash=sha256_hash('13800009003'),
            gender='男', nation='汉族', birth_date=date(1975, 3, 3),
            relationship='户主', village_group='2组', address='测试社区2栋2号',
            household_type='农村户口', politics_status='中共党员',
            status='normal', flow_status='流入',
        )
        r4 = Resident(
            household_code='H9003', household_name='测试已故四', name='测试已故四',
            id_card='51010419380404004X', id_card_hash=sha256_hash('51010419380404004X'),
            gender='男', nation='汉族', birth_date=date(1938, 4, 4),
            relationship='户主', village_group='3组', address='测试社区3栋3号',
            household_type='统一居民户口', status='deceased',
            status_date=date(2025, 8, 29), flow_status='常住',
        )
        db.session.add_all([r1, r2, r3, r4])
        db.session.flush()
        db.session.add(ResidentTag(resident_id=r1.id, tag_code='低保户', source='导入', status='有效'))
        db.session.commit()

    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = 1
    return client


def test_api_stats_pure_sql_aggregation(client_with_data):
    resp = client_with_data.get('/resident/api/stats')
    assert resp.status_code == 200
    body = resp.get_json()
    assert body['success'] is True
    d = body['data']
    assert d['total_all'] == 4
    # 在册居民总数含常住(2) + 流入(1) = 3，不含已死亡(1)
    assert d['active_count'] == 3
    assert d['household_count'] == 2
    assert d['inflow_count'] == 1
    assert d['deceased_count'] == 1
    assert d['inactive_count'] == 1
    assert [g['name'] for g in d['groups']] == ['1组', '2组', '3组']
    assert [g['count'] for g in d['groups']] == [2, 1, 1]


def test_api_list_keyword_hukou_inactive_and_fields(client_with_data):
    # 1. 关键词命中姓名
    r = client_with_data.get('/resident/api/list?keyword=测试户主一').get_json()
    assert r['success'] is True and r['data']['total'] == 1
    item = r['data']['data'][0]
    assert item['address'] == '测试社区1栋1号'
    assert item['household_type'] == '城镇户口'
    assert item['household_property'] == '低保户'
    assert item['tags'] == ['低保户']

    # 2. 关键词命中户号
    r = client_with_data.get('/resident/api/list?keyword=H9001').get_json()
    assert r['data']['total'] == 2

    # 3. 关键词命中精确身份证号哈希
    r = client_with_data.get('/resident/api/list?keyword=51010419750303003X').get_json()
    assert r['data']['total'] == 1
    assert r['data']['data'][0]['name'] == '测试流入三'

    # 4. 户口类型筛选
    r = client_with_data.get('/resident/api/list?household_type=农村户口').get_json()
    assert r['data']['total'] == 1
    assert r['data']['data'][0]['flow_status'] == '流入'

    # 5. 历史留档（inactive_only=1）返回 status_date
    r = client_with_data.get('/resident/api/list?inactive_only=1').get_json()
    assert r['data']['total'] == 1
    assert r['data']['data'][0]['status'] == 'deceased'
    assert r['data']['data'][0]['status_date'] == '2025-08-29'


def test_api_household_summary_includes_inline_members(client_with_data):
    resp = client_with_data.get('/resident/api/household-summary?village_group=1组')
    assert resp.status_code == 200
    body = resp.get_json()
    assert body['success'] is True
    items = body['data']['data']
    assert len(items) == 1
    hh = items[0]
    assert hh['household_code'] == 'H9001'
    assert hh['member_count'] == 2
    assert len(hh['members']) == 2
    assert {m['name'] for m in hh['members']} == {'测试户主一', '测试成员二'}
