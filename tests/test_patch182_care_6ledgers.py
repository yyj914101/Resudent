# -*- coding: utf-8 -*-
"""Patch 182 回归测试：关爱对象 6 分类独立台账重构（顶层 6 页签 + 4 卡全局去重统计 + 60+ 一键联动预览 + 4 类专属分表）。"""
from pathlib import Path
from models import db, SpecialSupport, UnsupportedChild, CareTarget
from utils.crypto import generate_salt, key_holder, sha256_hash


def _admin_client(isolated_app_factory):
    if not key_holder.is_initialized:
        key_holder.initialize('p182-test', salt=generate_salt())
    app = isolated_app_factory()
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = 'admin'
        sess['role_id'] = 1
    return app, client


def test_care_pages_include_6tabs_and_4card_global_stats(isolated_app_factory):
    _app, client = _admin_client(isolated_app_factory)
    for url in (
        '/care/special',
        '/care/child',
        '/care/target?cat=elder',
        '/care/target?cat=dilemma',
        '/care/target?cat=migrant',
        '/care/target?cat=leftbehind',
    ):
        resp = client.get(url)
        assert resp.status_code == 200, f'{url} returned {resp.status_code}'
        html = resp.get_data(as_text=True)
        assert 'id="careTopTabs"' in html
        assert 'id="careGlobalStatsStrip"' in html
        for k in ('special', 'child', 'elder', 'dilemma', 'migrant', 'leftbehind'):
            assert f'id="cnt-care-{k}"' in html


def test_care_global_stats_6_counts_and_pending_60plus_preview(isolated_app_factory):
    app, client = _admin_client(isolated_app_factory)
    with app.app_context():
        # 1) 60+ 特困供养老人（1950年出生）
        sp_idc = '510101195001011234'
        sp = SpecialSupport(
            household_name='王老太182',
            household_id_card_enc=key_holder.encrypt(sp_idc),
            household_id_card_hash=sha256_hash(sp_idc),
            support_mode='分散供养',
            status='有效',
        )
        # 2) 事实无人抚养儿童
        ch_idc = '510101201601011234'
        ch = UnsupportedChild(
            name='李小花182',
            id_card_enc=key_holder.encrypt(ch_idc),
            id_card_hash=sha256_hash(ch_idc),
            gender='女',
        )
        # 3) 困境/流动/留守儿童各 1 条
        ct_d = CareTarget(name='困境娃', target_type='儿童', child_type='困境', status='有效')
        ct_m = CareTarget(name='流动娃', target_type='儿童', child_type='流动', status='有效')
        ct_l = CareTarget(name='留守娃', target_type='儿童', child_type='留守', status='有效')
        db.session.add_all([sp, ch, ct_d, ct_m, ct_l])
        db.session.commit()

    resp = client.get('/care/api/global-stats')
    assert resp.status_code == 200
    d = resp.get_json()['data']
    assert d['counts'] == {
        'special': 1,
        'child': 1,
        'elder': 0,
        'dilemma': 1,
        'migrant': 1,
        'leftbehind': 1,
    }
    assert d['unique_persons'] == 5
    assert d['pending_special_elders_count'] == 1
    assert '王老太182' in d['pending_special_elders_preview']


def test_care_child_list_returns_cross_badges_and_js_has_4_schemas(isolated_app_factory):
    app, client = _admin_client(isolated_app_factory)
    resp = client.get('/care/api/child/list')
    assert resp.status_code == 200
    assert resp.get_json()['success'] is True

    js_txt = Path('static/js/pages/care_target_list.js').read_text(encoding='utf-8')
    for key in ('elder:', 'dilemma:', 'migrant:', 'leftbehind:', 'LEDGER_SCHEMAS', '_phCell'):
        assert key in js_txt
