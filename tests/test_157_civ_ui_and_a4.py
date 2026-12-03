# -*- coding: utf-8 -*-
"""tests/test_157_civ_ui_and_a4.py — 157 回归：154 列脏表无损自愈 + 宽弹窗防折行 + 工作台总按钮 + A4 单页竖向活动表。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_polluted_154_col_activity_table_self_heals_losslessly(tmp_path, monkeypatch):
    import config
    from app import create_app
    from models import DynamicField, DynamicRecord, DynamicTable, User, db
    from utils.crypto import generate_salt, key_holder

    if not key_holder.is_initialized:
        key_holder.initialize('civ-157-test', salt=generate_salt())
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(config.Config, 'UPLOAD_FOLDER', str(tmp_path / 'uploads'))
    os.makedirs(tmp_path / 'uploads', exist_ok=True)

    app = create_app({'TESTING': True, 'SQLALCHEMY_DATABASE_URI': f'sqlite:///{tmp_path}/t157.db'})
    with app.app_context():
        db.create_all()
        admin = User.query.filter_by(username='admin').first()
        if not admin:
            admin = User(username='admin', role='admin')
            admin.set_password('Admin@123456')
            db.session.add(admin)
            db.session.commit()
        admin_id = admin.id

        # 构造一张被误导污染成 40 列的 civilization_activity 软表（模拟线上 154 列脏表）
        tbl = DynamicTable.query.filter_by(code='civilization_activity').first()
        if not tbl:
            tbl = DynamicTable(code='civilization_activity', name='文明实践活动记录',
                               module_key='civilization', group_name='人口与台账')
            db.session.add(tbl)
            db.session.flush()
        DynamicField.query.filter_by(table_id=tbl.id).delete()
        DynamicRecord.query.filter_by(table_id=tbl.id).delete()
        db.session.add(DynamicField(table_id=tbl.id, code='f_date', display_name='活动日期', data_type='text', sort_order=1))
        db.session.add(DynamicField(table_id=tbl.id, code='f_theme', display_name='活动主题', data_type='text', sort_order=2))
        db.session.add(DynamicField(table_id=tbl.id, code='f_eff', display_name='活动效果', data_type='text', sort_order=3))
        for i in range(4, 41):
            db.session.add(DynamicField(table_id=tbl.id, code=f'f_junk_{i}', display_name=f'脏列{i}', data_type='text', sort_order=i))
        db.session.add(DynamicRecord(table_id=tbl.id, data='{"f_date":"2026-08-18","f_theme":"第三届集体升学礼","f_eff":"移风易俗成效显著"}', digest='{}'))
        db.session.commit()

    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = admin_id
        sess['username'] = 'admin'
        sess['role'] = 'admin'

    # 访问 /civilization/api/activities/rows 应自动无损收敛到 10 列规范结构，且保留原活动数据
    resp = client.get('/civilization/api/activities/rows').get_json()
    assert resp['success'] is True
    assert resp['data']['total'] == 1
    row = resp['data']['rows'][0]
    assert row['date'] == '2026-08-18'
    assert row['theme'] == '第三届集体升学礼'
    assert row['effect'] == '移风易俗成效显著'

    with app.app_context():
        tbl = DynamicTable.query.filter_by(code='civilization_activity').first()
        fields = DynamicField.query.filter_by(table_id=tbl.id).all()
        assert len(fields) == 10
        DynamicRecord.query.filter_by(table_id=tbl.id).delete()
        db.session.commit()


def test_workbench_button_wide_modals_and_a4_kv_renderer():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    tpl = open(os.path.join(root, 'templates/civilization/index.html'), encoding='utf-8').read()
    a4js = open(os.path.join(root, 'static/js/pages/dynatable_a4_view.js'), encoding='utf-8').read()
    assert 'id="openWorkbenchBtn"' in tpl and '/dynatable/t/civilization_activity' in tpl
    assert 'cv-modal-wide' in tpl and 'cv-form-stack' in tpl and 'cv-modal-footer' in tpl
    assert 'function renderKvCardA4(' in a4js and "CODE === 'civilization_activity'" in a4js
