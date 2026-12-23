"""Patch 170 — ADR-022 应急管理 / 安全工作 / 综治 Word 工作台 1:1 原型对齐单测。"""
import json
from pathlib import Path
from models import Role, User, db


def _make_client(app, perms):
    with app.app_context():
        role = Role(name='test_170_role', permissions=json.dumps(perms))
        db.session.add(role)
        db.session.flush()
        user = User(username='tester_170', password_hash='x', role_id=role.id, is_active=True)
        db.session.add(user)
        db.session.commit()
        uid = user.id
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = uid
        sess['username'] = 'tester_170'
        sess['csrf_token'] = 'tok-170'
    return client


def test_governance_word_forms_route_and_clean_mediation(isolated_app_factory):
    app = isolated_app_factory()
    client = _make_client(app, {'schema_version': 3, 'mediation.view': True})

    resp = client.get('/governance/word-forms/')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert 'adr022_modules.css' in html
    assert '综治 Word 表单中心' in html
    assert 'govWordDocsMount' in html
    assert '文书模板' in html
    assert '#tab=word-forms' in html

    med = client.get('/mediation/')
    assert med.status_code == 200
    med_html = med.get_data(as_text=True)
    assert '#tab=word-forms' in med_html
    assert 'govWordDocsMount' not in med_html


def test_safety_archive_prototype_layout(isolated_app_factory):
    app = isolated_app_factory()
    client = _make_client(app, {'schema_version': 3, 'safety.view': True})

    resp = client.get('/safety/')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert 'adr022_modules.css' in html
    # Patch 225：取消顶部三页签，左目录常驻 + 右侧三段式同屏（目录卡 -> V2预览卡 -> Word表单卡）
    assert 'id="safetyMainTabs"' not in html
    assert 'id="safetyArchivePane"' in html
    assert 'id="sfInlinePreviewCard"' in html
    assert 'id="safetyWordPane"' in html
    assert 'id="btnSfMoreOps"' in html
    assert 'id="sfNodeGrid"' in html
    assert 'id="btnSfQuickV2"' in html
    assert 'id="btnSfQuickWord"' in html
    assert 'class="sf-archive-layout" id="safetyLayout"' in html


def test_emergency_prototype_layout_and_inline_checks(isolated_app_factory):
    app = isolated_app_factory()
    client = _make_client(app, {'schema_version': 3, 'safety.view': True})

    resp = client.get('/safety/emergency')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert 'adr022_modules.css' in html
    assert 'class="adr-kpi-grid"' in html
    assert 'class="adr-seg-group"' in html
    assert 'id="emChecksList"' in html
    assert 'id="cntEmChecks"' in html
    assert 'sc-table' not in html


def test_adr022_css_zero_legacy_blue():
    css = Path('static/css/pages/adr022_modules.css').read_text(encoding='utf-8').lower()
    for bad in ('#4285f4', '#1967d2', '#1a73e8', '#0d6efd', '#3b82f6'):
        assert bad not in css, f'ADR-022 样式表残留历史蓝色值: {bad}'
