# -*- coding: utf-8 -*-
"""tests/test_148_org_type_dynamic_combobox.py — 组织架构机构分类纯动态化（datalist 可点选可手填）验收。

覆盖（patch_148 意图，作者侧 147 前序缺失本仓直接实现最终态）：
1. 空库（无机构软表、无成员）→ /organization/api/org-types 返回空列表，不泄露静态「机构类型」字典；
2. 有 organization 软表名 → infer_org_type 推断入列；有成员 → 实际 org_type 入列（去重、早者在前）；
3. dict_seed.py 种子原样保留 → get_dict_items('机构类型') 仍可读（test_080 契约不回退）；
4. 模板表单 org_type 为 <input list="orgTypeDatalist">（可点选已同步分类，也可手填新分类）。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _make_app(tmp_path, monkeypatch):
    import config
    db_path = str(tmp_path / 'shucun.db')
    for key, value in {
        'SHUCUN_DB_PATH': db_path,
        'SHUCUN_TEMP_DIR': str(tmp_path / 'temp'),
        'SHUCUN_UPLOAD_DIR': str(tmp_path / 'uploads'),
        'SHUCUN_BACKUP_DIR': str(tmp_path / 'backups'),
        'SHUCUN_DATA_DIR': str(tmp_path / 'data'),
        'SHUCUN_LOG_DIR': str(tmp_path / 'logs'),
        'SHUCUN_LICENSE_FILE': str(tmp_path / 'license.key'),
        'SHUCUN_LAN_AUTHORIZED': '1',
        'SHUCUN_DISABLE_PERIODIC': '1',
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(config, 'DB_PATH', db_path)
    monkeypatch.setattr(config, 'TEMP_DIR', str(tmp_path / 'temp'))
    monkeypatch.setattr(config, 'UPLOAD_DIR', str(tmp_path / 'uploads'))
    monkeypatch.setattr(config, 'BACKUP_DIR', str(tmp_path / 'backups'))
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path / 'data'))
    monkeypatch.setattr(config.Config, 'SQLALCHEMY_DATABASE_URI',
                        'sqlite:///%s?check_same_thread=False' % db_path)
    for sub in ('temp', 'uploads', 'backups', 'data', 'logs'):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)
    from models import db, User, Role
    from app import create_app
    application = create_app()
    with application.app_context():
        db.create_all()
        if not Role.query.first():
            db.session.add(Role(id=1, name='admin'))
            db.session.add(Role(id=2, name='user'))
        if not User.query.first():
            db.session.add(User(id=1, username='admin', password_hash='x', role_id=1))
        db.session.commit()
    application.config['TESTING'] = True
    return application


def _client(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch)
    c = app.test_client()
    with c.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = 'admin'
    c.application = app
    return c


def test_org_types_empty_db_returns_canonical_no_dict_leak(tmp_path, monkeypatch):
    """180 物理表口径：空库 → 返回 5 规范机构分类（canonical 在前），仍彻底脱离静态「机构类型」字典。"""
    client = _client(tmp_path, monkeypatch)
    resp = client.get('/organization/api/org-types').get_json()
    assert resp['success'] is True
    types = resp['data']['types']
    assert types[:5] == ['党委成员', '居委成员', '居务监督委员会', '居民小组长', '居民代表']
    assert resp['data']['form_types'] == types


def test_org_types_dynamic_from_physical_members(tmp_path, monkeypatch):
    """180 物理表口径：5 规范类固定在前，成员实际分类去重追加（不与规范类重复），民兵类排除（scope=org）。"""
    client = _client(tmp_path, monkeypatch)
    app = client.application
    with app.app_context():
        from models import db, OrganizationMember
        db.session.add(OrganizationMember(org_type='居民代表', name='测试甲', is_current=True))
        db.session.add(OrganizationMember(org_type='居民代表', name='测试乙', is_current=True))
        db.session.add(OrganizationMember(org_type='小组长', name='测试丙', is_current=True))
        # 民兵类（180 民兵剥离，scope=org 须排除）
        db.session.add(OrganizationMember(org_type='普通民兵', name='测试丁', is_current=True))
        db.session.commit()

    resp = client.get('/organization/api/org-types').get_json()
    types = resp['data']['types']
    assert resp['success'] is True
    # 5 规范类固定在前
    assert types[:5] == ['党委成员', '居委成员', '居务监督委员会', '居民小组长', '居民代表']
    # 成员实际分类去重追加，不与规范类重复
    assert '居民代表' in types and '小组长' in types
    assert types.count('居民代表') == 1
    # 民兵类不混入组织架构（180 民兵剥离独立胶囊）
    assert '普通民兵' not in types
    # 静态「机构类型」字典首项不混入
    assert '村民委员会' not in types


def test_dict_seed_still_keeps_org_type_category(tmp_path, monkeypatch):
    """dict_seed.py 种子原样保留：get_dict_items('机构类型') 仍可读（test_080 契约不回退）。"""
    client = _client(tmp_path, monkeypatch)
    app = client.application
    with app.app_context():
        from utils.helpers import get_dict_items
        items = get_dict_items('机构类型')
        assert items, '机构类型字典分类应仍由 dict_seed 种子提供（test_080 契约）'
        # DictItem ORM 对象：label/value 取属性而非 .get
        dict_labels = [str(getattr(it, 'value', None) or getattr(it, 'label', '') or '')
                       for it in items]
    # 页面消费面已断开：/organization/api/org-types 不含任何字典项
    resp = client.get('/organization/api/org-types').get_json()
    assert all(x not in resp['data']['types'] for x in dict_labels if x)


def test_template_uses_canonical_select():
    """180：弹窗「机构分类」为 5 规范类固定 select（物理表口径分类封闭，不再 datalist 手填）。"""
    html = open(os.path.join(ROOT, 'templates', 'organization', 'list.html'),
                encoding='utf-8').read()
    assert '<select class="sc-select" name="org_type" id="f_org_type" required>' in html
    for t in ('党委成员（A组）', '居委成员（A组）', '居务监督委员会（B组）', '居民小组长（B组）', '居民代表（B组）'):
        assert t in html
    # 旧 datalist 形态已移除
    assert 'id="orgTypeDatalist"' not in html

    js = open(os.path.join(ROOT, 'static', 'js', 'pages', 'organization_list.js'),
              encoding='utf-8').read()
    assert 'SUBTAB_DEFS' in js and 'getColumnsForType' in js, '180 分栏卡+分组专属列契约'
    assert "dictSelect('机构类型'" not in js, '页面 JS 不再消费静态「机构类型」字典'
