# -*- coding: utf-8 -*-
"""[187] 任务 187D 回归测试：医保/农保整合表提示、优抚与退役军人跨账跳转与Word页签、安全档案应急入口。"""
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
    db_uri = 'sqlite:///' + str(tmp_path / 'p187d.db')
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
        user = User.query.filter_by(username='admin187d').first()
        if not user:
            user = User(username='admin187d', password_hash='x', role_id=role.id, is_active=True)
            db.session.add(user)
        db.session.commit()
        yield app, user.id


def _login(client, uid):
    with client.session_transaction() as sess:
        sess['user_id'] = uid
        sess['username'] = 'admin187d'
        sess['role_id'] = 1


def test_patch187d_pages_render_and_links(app_ctx):
    app, uid = app_ctx
    client = app.test_client()
    _login(client, uid)

    # 1. 医保参保管理整合表口径
    r_mi = client.get('/medical-insurance/')
    assert r_mi.status_code == 200
    assert '整合表 14 列无损承接' in r_mi.get_data(as_text=True)

    # 2. 养老保险（农保）整合表口径
    r_pe = client.get('/pension/')
    assert r_pe.status_code == 200
    assert '农保整合表 17 列无损承接' in r_pe.get_data(as_text=True)

    # 3. 优抚对象跨账跳转退役军人
    r_ys = client.get('/youshu/')
    assert r_ys.status_code == 200
    assert '退役军人台账' in r_ys.get_data(as_text=True)

    # 4. 退役军人跨账跳转优抚 + Word 页签切换
    r_vt = client.get('/veteran/')
    assert r_vt.status_code == 200
    vt_html = r_vt.get_data(as_text=True)
    assert '优抚对象台账' in vt_html
    assert 'id="veteranViewTabs"' in vt_html
    assert 'id="veteranWordSection"' in vt_html

    # 5. 安全工作档案页应急闭环入口 + 应急页可达
    r_sf = client.get('/safety/')
    assert r_sf.status_code == 200
    assert '/safety/emergency' in r_sf.get_data(as_text=True)
    r_em = client.get('/safety/emergency')
    assert r_em.status_code == 200
