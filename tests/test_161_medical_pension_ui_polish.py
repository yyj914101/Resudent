# -*- coding: utf-8 -*-
"""tests/test_161_medical_pension_ui_polish.py — 161 回归：最新年度默认展示、村组字典同步与编辑页一致、紧凑无滚动弹窗、移除数据来源筛选、养老筛选栏对齐医保。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _make_client(tmp_path, monkeypatch):
    import config
    from app import create_app
    from models import User, db
    from utils.crypto import generate_salt, key_holder

    if not key_holder.is_initialized:
        key_holder.initialize('p161-test', salt=generate_salt())
    db_uri = f'sqlite:///{tmp_path}/t161.db'
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(config.Config, 'UPLOAD_FOLDER', str(tmp_path / 'uploads'))
    monkeypatch.setattr(config.Config, 'SQLALCHEMY_DATABASE_URI', db_uri)
    os.makedirs(tmp_path / 'uploads', exist_ok=True)

    app = create_app({'TESTING': True, 'SQLALCHEMY_DATABASE_URI': db_uri})
    with app.app_context():
        db.create_all()
        admin = User.query.filter_by(username='admin').first()
        admin_id = admin.id

    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = admin_id
        sess['username'] = 'admin'
        sess['role'] = 'admin'
    return app, client


def test_latest_year_order_and_village_group_dict_sync(tmp_path, monkeypatch):
    app, client = _make_client(tmp_path, monkeypatch)
    from models import DictCategory, DictItem, MedicalInsurance, db

    # 1. 新库「村组」默认种子为 1/2/3/4（不再是旧示范村 思榜/旧寨）
    with app.app_context():
        cat = DictCategory.query.filter_by(name='村组').first()
        assert cat is not None
        vals = [it.value for it in DictItem.query.filter_by(category_id=cat.id).all()]
        assert '1' in vals and '2' in vals and '3' in vals and '4' in vals
        assert '思榜' not in vals

        # 插入 2027 年度（含自定义组别 5组）和 2026 年度记录
        db.session.add(MedicalInsurance(name='测试甲', payment_year=2027, village_group='5组', insurance_type='resident'))
        db.session.add(MedicalInsurance(name='测试乙', payment_year=2026, village_group='2', insurance_type='resident'))
        db.session.commit()

    # 2. /medical-insurance/api/options 返回年份严格降序，最新年份 2027 排在首位，且「5组」自动补齐进村组字典
    r_opt = client.get('/medical-insurance/api/options').get_json()
    assert r_opt['success'] is True
    years = r_opt['data']['years']
    assert years[0] == 2027 and years == sorted(years, reverse=True)
    with app.app_context():
        cat = DictCategory.query.filter_by(name='村组').first()
        vals = [it.value for it in DictItem.query.filter_by(category_id=cat.id).all()]
        assert '5组' in vals


def test_ui_guards_no_source_filter_aligned_pension_toolbar_and_no_modal_scroll():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    mtpl = open(os.path.join(root, 'templates/medical_insurance/list.html'), encoding='utf-8').read()
    ptpl = open(os.path.join(root, 'templates/pension/ledger.html'), encoding='utf-8').read()
    mjs = open(os.path.join(root, 'static/js/pages/medical_insurance.js'), encoding='utf-8').read()
    pjs = open(os.path.join(root, 'static/js/pages/pension_ledger.js'), encoding='utf-8').read()
    css = open(os.path.join(root, 'static/css/pages/medical_insurance.css'), encoding='utf-8').read()

    # 1. 俩台账已移除数据来源筛选项
    assert 'id="searchSource"' not in mtpl and 'id="rpSearchSource"' not in ptpl

    # 2. 医保默认选中 options.years[0]（最新年度）
    assert 'options.years[0]' in mjs

    # 3. 医保与养老编辑弹窗下拉缺失值自动补齐选项，保证列表与编辑页所在组一致
    assert "if ($f.is('select') && valStr !== '')" in mjs
    assert "if ($f.is('select') && valStr !== '')" in pjs

    # 4. 养老 #rpSearchForm 与医保 #searchForm 共用同一套宽松卡片筛选样式
    assert '.medical-page #rpSearchForm' in css and '.medical-page #rpKeyword' in css

    # 5. 详情编辑弹窗取消纵向滚动条且压缩间距
    assert 'overflow-y: visible !important' in css
