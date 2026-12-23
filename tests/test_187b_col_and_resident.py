# -*- coding: utf-8 -*-
"""[187] 任务 187B 回归测试：全站三行分组可拖拽列设置 + 居民主档 21 字段对齐（含身份证推算出生日期/年龄与五标记）。"""
import json
import os
import pytest
import config
from app import create_app
from models import db, Role, User, Resident
from utils.import_engine import FIELD_CATALOG_CODES, apply_resident_row


@pytest.fixture()
def app_ctx(tmp_path, monkeypatch):
    data_dir = str(tmp_path / 'data')
    os.makedirs(data_dir, exist_ok=True)
    monkeypatch.setattr(config, 'DATA_DIR', data_dir, raising=False)
    monkeypatch.setattr(config, 'TEMP_DIR', str(tmp_path / 'temp'), raising=False)
    os.makedirs(config.TEMP_DIR, exist_ok=True)
    db_uri = 'sqlite:///' + str(tmp_path / 'p187b.db')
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
        user = User.query.filter_by(username='admin187b').first()
        if not user:
            user = User(username='admin187b', password_hash='x', role_id=role.id, is_active=True)
            db.session.add(user)
        db.session.commit()
        yield app, user.id


def _login(client, uid):
    with client.session_transaction() as sess:
        sess['user_id'] = uid
        sess['username'] = 'admin187b'
        sess['role_id'] = 1


def test_resident_21_fields_catalog_and_age_derivation(app_ctx):
    app, uid = app_ctx
    for code in ('is_local', 'is_dibao', 'is_disabled', 'is_retired',
                 'is_party_member', 'identity_detail', 'death_time'):
        assert code in FIELD_CATALOG_CODES

    from utils.crypto import key_holder, generate_salt
    if not key_holder.is_initialized:
        key_holder.initialize('测试口令123', salt=generate_salt())

    with app.app_context():
        r = Resident()
        db.session.add(r)
        errs = apply_resident_row(
            r,
            {
                'name': '测试户籍人',
                'id_card': '512927196801110874',
                'gender': '男',
                'village_group': '1组',
                'relationship': '户主',
                'household_name': '测试户籍人',
                'household_code': 'H0099',
                'is_local': '是',
                'is_dibao': '是',
                'is_disabled': '是',
                'is_retired': '否',
                'is_party_member': '是',
                'identity_detail': '低保/残疾/党员',
            },
            created=True,
            policy='skip',
            hh_state={'max_counter': 100, 'by_name': {}},
        )
        assert errs == []
        assert r.birth_date is not None
        assert r.birth_date.strftime('%Y-%m-%d') == '1968-01-11'
        assert r.politics_status == '中共党员'
        assert r.household_property == '低保户'
        db.session.commit()

    client = app.test_client()
    _login(client, uid)
    resp = client.get('/resident/api/list?page=1&limit=15')
    assert resp.status_code == 200
    items = resp.get_json()['data']['data']
    assert len(items) == 1
    row = items[0]
    assert isinstance(row['age'], int) and row['age'] >= 57
    assert row['is_local'] == '是'
    assert row['is_dibao'] == '是'
    assert row['is_disabled'] == '是'
    assert row['is_party_member'] == '是'
    assert row['identity_detail'] == '低保/残疾/党员'
    assert set(['低保户', '残疾人', '党员']).issubset(set(row['tags']))


def test_unified_col_toggle_3_groups_and_draggable():
    root = os.path.dirname(os.path.dirname(__file__))
    with open(os.path.join(root, 'static/js/app.js'), encoding='utf-8') as f:
        app_js = f.read()
    assert '固定列（行选择 / 姓名默认锁定）' in app_js
    assert '业务信息' in app_js
    assert '状态与操作' in app_js
    assert 'draggable="' in app_js
    assert 'MutationObserver' in app_js
    assert 'sc-col-reset' in app_js
