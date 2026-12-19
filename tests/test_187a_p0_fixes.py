# -*- coding: utf-8 -*-
"""[187] 任务 187A P0 阻断修通回归测试（patch_187a 套打零漂移）：软表V2字段保存、高龄详情脚本、Word工作台、党员样式、文明实践计数与全站分页15。"""
import json
import os
import pytest
import config
from app import create_app
from models import db, Role, User, DynamicTable, DynamicField, DynamicRecord


@pytest.fixture()
def app_ctx(tmp_path, monkeypatch):
    data_dir = str(tmp_path / 'data')
    os.makedirs(data_dir, exist_ok=True)
    monkeypatch.setattr(config, 'DATA_DIR', data_dir, raising=False)
    monkeypatch.setattr(config, 'TEMP_DIR', str(tmp_path / 'temp'), raising=False)
    os.makedirs(config.TEMP_DIR, exist_ok=True)
    db_uri = 'sqlite:///' + str(tmp_path / 'p187a.db')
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
        user = User.query.filter_by(username='admin187a').first()
        if not user:
            user = User(username='admin187a', password_hash='x', role_id=role.id, is_active=True)
            db.session.add(user)
        db.session.commit()
        yield app, user.id


def _login(client, uid):
    with client.session_transaction() as sess:
        sess['user_id'] = uid
        sess['username'] = 'admin187a'
        sess['role_id'] = 1


def test_dynatable_update_record_accepts_values_dict(app_ctx):
    app, uid = app_ctx
    with app.app_context():
        tbl = DynamicTable(code='t187a', name='测试软表', module_key='civil')
        db.session.add(tbl)
        db.session.flush()
        f1 = DynamicField(table_id=tbl.id, code='col_name', display_name='姓名', data_type='text', sensitivity='normal', sort_order=1)
        db.session.add(f1)
        rec = DynamicRecord(table_id=tbl.id, data=json.dumps({'col_name': '张三'}, ensure_ascii=False))
        db.session.add(rec)
        db.session.commit()
        rid = rec.id

    client = app.test_client()
    _login(client, uid)

    # 软表 V2 画布行内编辑发送 {values: {col_name: '李四'}} 不应报「字段不存在」
    r = client.post(f'/dynatable/api/t/t187a/record/{rid}', json={'values': {'col_name': '李四'}})
    assert r.status_code == 200
    j = r.get_json()
    assert j['success'] is True
    assert j['data']['value'] == '李四'

    # 兼容原有单格 {code, value} 格式
    r2 = client.post(f'/dynatable/api/t/t187a/record/{rid}', json={'code': 'col_name', 'value': '王五'})
    assert r2.status_code == 200
    assert r2.get_json()['data']['value'] == '王五'


def test_static_and_template_fixes_187a():
    root = os.path.dirname(os.path.dirname(__file__))

    with open(os.path.join(root, 'templates/elder_subsidy/list.html'), encoding='utf-8') as f:
        es_html = f.read()
    assert 'detail_v2.js' in es_html
    assert es_html.index('detail_v2.js') < es_html.index('elder_subsidy_list.js')

    with open(os.path.join(root, 'static/css/components/word_workbench.css'), encoding='utf-8') as f:
        wb_css = f.read()
    assert 'width: 100vw;' in wb_css
    assert 'flex-shrink: 0;' in wb_css
    assert '.adr-word-grid' in wb_css

    with open(os.path.join(root, 'static/css/pages/party_list.css'), encoding='utf-8') as f:
        p_css = f.read()
    assert '.col-confirm' in p_css and '.col-flow' in p_css and '.col-remark' in p_css
    assert 'min-width: 1520px;' in p_css

    with open(os.path.join(root, 'static/css/pages/party_list_v2.css'), encoding='utf-8') as f:
        p2_css = f.read()
    assert 'overflow: visible;' in p2_css
    assert 'var(--pm-ink-2, #171717)' in p2_css

    with open(os.path.join(root, 'static/js/pages/civilization.js'), encoding='utf-8') as f:
        civ_js = f.read()
    assert 'syncTab4Count' in civ_js and '_conventionCount' in civ_js

    with open(os.path.join(root, 'static/js/crud.js'), encoding='utf-8') as f:
        crud_js = f.read()
    assert 'cfg.limit || 15' in crud_js
