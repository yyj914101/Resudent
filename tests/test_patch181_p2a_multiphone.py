# -*- coding: utf-8 -*-
"""Patch 181 回归测试：全站多电话方案 A + 优抚/退役军人 KPI 与列计数 + 综治 V2 分区隔离 + 安全工作网格/递归计数。"""
import json
from pathlib import Path
import pytest

from models import db, SafetyNode
from utils import softtable_engine as eng
from utils.sensitive_fields import _is_phone_field


def _admin_client(isolated_app_factory):
    app = isolated_app_factory()
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = 'admin'
        sess['role_id'] = 1
    return app, client


def test_sensitive_fields_recognizes_contact_and_landline():
    assert _is_phone_field('phone')
    assert _is_phone_field('guardian_phone')
    assert _is_phone_field('landline')
    assert _is_phone_field('guardian_landline')
    assert _is_phone_field('contact')
    assert not _is_phone_field('id_card')
    assert not _is_phone_field('name')


def test_softtable_build_records_normalizes_multiphone_and_hashes_primary():
    fields = [
        {'code': 'f_name', 'display_name': '姓名', 'data_type': 'text', 'sensitivity': 'normal', 'is_required': True},
        {'code': 'f_tel', 'display_name': '联系电话', 'data_type': 'text', 'sensitivity': 'identity', 'is_required': False},
    ]
    raw_phone = '19150597883\n19160571883、19150597883 / 15378386091'
    hmac_key = b'k' * 32
    recs, errs = eng.build_records(
        fields,
        [['张三', raw_phone]],
        encrypt=lambda s: f'ENC:{s}',
        hmac_key=hmac_key,
    )
    assert errs == []
    assert len(recs) == 1
    data = json.loads(recs[0]['data'])
    digest = json.loads(recs[0]['digest'])
    assert data['f_tel'] == 'ENC:19150597883 / 19160571883 / 15378386091'
    expected_primary_digest = eng.identity_digest(hmac_key, 'f_tel', '19150597883')
    assert digest['f_tel'] == expected_primary_digest


def test_css_and_js_assets_for_p2a_and_multiphone():
    css = Path('static/css/components.css').read_text(encoding='utf-8')
    for token in ('.sc-phone-cell', '.sc-phone-more', '.sc-phone-pills', '.sc-vet-stat-strip', '.sf-archive-layout.sider-collapsed'):
        assert token in css, f'Missing CSS rule: {token}'

    appjs = Path('static/js/app.js').read_text(encoding='utf-8')
    assert 'window.scPhone' in appjs
    assert 'countAllVisible' in appjs

    d2js = Path('static/js/detail_v2.js').read_text(encoding='utf-8')
    assert 'window.d2ValPhone' in d2js

    vet_js = Path('static/js/pages/veteran_list.js').read_text(encoding='utf-8')
    assert 'countAllVisible: true' in vet_js

    # 188A：安全页内联 <style> 已外移到 static/css/pages/safety_archive.css
    sa_css = Path('static/css/pages/safety_archive.css').read_text(encoding='utf-8')
    assert '#safetyLayout.sider-collapsed { grid-template-columns: minmax(0, 1fr) !important; }' in sa_css


def test_safety_recursive_folder_child_counts(isolated_app_factory):
    """嵌套子目录中的 V2 台账与文件应聚合计入顶层目录，避免顶层树显示为空。"""
    from routes.safety import _folder_child_counts
    app, _client = _admin_client(isolated_app_factory)
    with app.app_context():
        root_dir = SafetyNode(name='测试父目录181', node_type='folder', parent_id=None, sort_order=999)
        db.session.add(root_dir)
        db.session.flush()
        sub_dir = SafetyNode(name='嵌套子目录181', node_type='folder', parent_id=root_dir.id, sort_order=1)
        db.session.add(sub_dir)
        db.session.flush()
        t1 = SafetyNode(name='嵌套台账A', node_type='table', parent_id=sub_dir.id, table_code='v2_t181_a', sort_order=1)
        t2 = SafetyNode(name='嵌套台账B', node_type='table', parent_id=sub_dir.id, table_code='v2_t181_b', sort_order=2)
        f1 = SafetyNode(name='直属文件.xlsx', node_type='file', parent_id=root_dir.id, size=100, sort_order=2)
        db.session.add_all([t1, t2, f1])
        db.session.commit()

        counts = _folder_child_counts([root_dir.id, sub_dir.id])
        assert counts[sub_dir.id] == 2
        assert counts[root_dir.id] == 3


def test_governance_builtin_v2_does_not_leak_siblings(isolated_app_factory):
    """综治内置固定表不应把同 group_name 的其他独立固定表拼进 siblings（独立软表分区）。"""
    app, client = _admin_client(isolated_app_factory)
    with app.app_context():
        from utils.governance_v2_migration import ensure_governance_v2_tables
        ensure_governance_v2_tables(migrate_legacy=False)

    resp = client.get('/dynatable/api/t/gov_stability_risk/a4-data')
    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload['success'] is True
    sibs = payload['data']['siblings']
    assert len(sibs) <= 1 and all(s['code'] == 'gov_stability_risk' for s in sibs)


def test_p2a_pages_render_ok(isolated_app_factory):
    _app, client = _admin_client(isolated_app_factory)
    for url in ('/youshu/', '/veteran/', '/safety/'):
        resp = client.get(url)
        assert resp.status_code == 200, f'{url} returned {resp.status_code}'
