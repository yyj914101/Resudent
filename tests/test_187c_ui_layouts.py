# -*- coding: utf-8 -*-
"""[187] 任务 187C 回归测试：组织/民兵表单修复、党费筛选收口、选举统一工作台与步进器、民政胶囊/残疾人Word页签/高龄津贴联动。"""
import json
import os
import pytest
import config
from app import create_app
from models import db, Role, User


@pytest.fixture()
def app_ctx(tmp_path, monkeypatch):
    data_dir = str(tmp_path / 'data')
    os.makedirs(data_dir, exist_ok=True)
    monkeypatch.setattr(config, 'DATA_DIR', data_dir, raising=False)
    monkeypatch.setattr(config, 'TEMP_DIR', str(tmp_path / 'temp'), raising=False)
    os.makedirs(config.TEMP_DIR, exist_ok=True)
    db_uri = 'sqlite:///' + str(tmp_path / 'p187c.db')
    monkeypatch.setattr(config.Config, 'SQLALCHEMY_DATABASE_URI', db_uri, raising=False)

    app = create_app()
    app.config['TESTING'] = True
    app.config['WTF_CSRF_ENABLED'] = False
    with app.app_context():
        db.create_all()
        role = Role.query.get(1)
        if not role:
            role = Role(id=1, name='管理员', permissions=json.dumps({'*': True}))
            db.session.add(role)
            db.session.flush()
        user = User.query.filter_by(username='admin187c').first()
        if not user:
            user = User(username='admin187c', password_hash='x', role_id=role.id, is_active=True)
            db.session.add(user)
        db.session.commit()
        yield app, user.id


def _login(client, uid):
    with client.session_transaction() as sess:
        sess['user_id'] = uid
        sess['username'] = 'admin187c'
        sess['role_id'] = 1


def test_patch187c_pages_render_and_contracts(app_ctx):
    app, uid = app_ctx
    client = app.test_client()
    _login(client, uid)

    # 1. 组织架构 & 民兵管理
    for path in ('/organization/', '/organization/militia'):
        resp = client.get(path)
        assert resp.status_code == 200

    # 2. 党费缴纳单行工具栏
    resp = client.get('/party/dues')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert 'id="searchName"' in html
    assert 'id="duesColHost"' in html
    assert 'flex-wrap:wrap' in html

    # 3. 选举管理统一 4 KPI + 4 页签 + #fmModal el-modal-label
    resp = client.get('/election/')
    assert resp.status_code == 200
    el_html = resp.get_data(as_text=True)
    assert 'class="el-stat-strip"' in el_html
    assert 'data-el-ext-tab="fl"' in el_html
    assert 'data-el-ext-tab="cx"' in el_html
    assert 'data-el-ext-tab="word"' in el_html
    assert 'data-el-ext-tab="rounds"' in el_html
    assert 'class="el-modal-label"' in el_html

    # 4. 残疾人查询 Word 页签切换
    resp = client.get('/disabled/')
    assert resp.status_code == 200
    ds_html = resp.get_data(as_text=True)
    assert 'id="disabledViewTabs"' in ds_html
    assert 'id="disabledWordSection"' in ds_html

    # 5. 高龄补贴联动卡片 + 保持点击行打开详情（无显式 [详情] 按钮）
    resp = client.get('/elder-subsidy/')
    assert resp.status_code == 200
    es_html = resp.get_data(as_text=True)
    assert 'id="esChangeLinkCard"' in es_html
    assert '高龄津贴增减变动表' in es_html


def test_patch187c_static_css_and_js():
    root = os.path.dirname(os.path.dirname(__file__))
    with open(os.path.join(root, 'static/css/pages/organization_list.css'), encoding='utf-8') as f:
        org_css = f.read()
    assert '.org-form-grid .sc-field' in org_css
    assert 'flex-direction: column' in org_css
    assert '.org-col-division' in org_css

    with open(os.path.join(root, 'static/js/pages/organization_list.js'), encoding='utf-8') as f:
        org_js = f.read()
    assert 'org-col-division' in org_js

    with open(os.path.join(root, 'static/js/pages/election_voters.js'), encoding='utf-8') as f:
        ev_js = f.read()
    assert "prop('disabled', !isReg)" in ev_js
