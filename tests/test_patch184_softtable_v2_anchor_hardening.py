# -*- coding: utf-8 -*-
"""Patch 184 回归测试：软表 V2 方案 C 二级胶囊精准挂载 + 9 项专项隐患收口。"""
import io
import json
import os

import openpyxl
import pytest

import config
from app import create_app
from models import (
    DynamicField,
    DynamicRecord,
    DynamicTable,
    Role,
    User,
    db,
)
from utils import roster_facade as facade
from utils.softtable_layout import SoftTableLayoutStore


@pytest.fixture()
def ctx(tmp_path, monkeypatch):
    data_dir = str(tmp_path / 'data')
    os.makedirs(data_dir, exist_ok=True)
    monkeypatch.setattr(config, 'DATA_DIR', data_dir, raising=False)
    monkeypatch.setattr(config, 'TEMP_DIR', str(tmp_path / 'temp'), raising=False)
    os.makedirs(config.TEMP_DIR, exist_ok=True)

    db_uri = 'sqlite:///' + str(tmp_path / 'p184.db')
    monkeypatch.setattr(config.Config, 'SQLALCHEMY_DATABASE_URI', db_uri, raising=False)
    app = create_app()
    app.config['TESTING'] = True
    app.config['WTF_CSRF_ENABLED'] = False
    with app.app_context():
        db.create_all()
        admin_role = Role.query.get(1)
        if admin_role is None:
            admin_role = Role(id=1, name='管理员', permissions=json.dumps({'*': True}))
            db.session.add(admin_role)
        gov_role = Role(name='综治专干184', permissions=json.dumps({
            'mediation.view': True, 'mediation.add': True, 'mediation.edit': True,
        }))
        dt_only_role = Role(name='纯软表专干184', permissions=json.dumps({
            'dynatable.view': True, 'dynatable.add': True, 'dynatable.edit': True,
        }))
        db.session.add_all([gov_role, dt_only_role])
        db.session.flush()
        admin = User(username='admin184', real_name='管理员', role_id=admin_role.id)
        admin.set_password('Admin123!')
        gov_user = User(username='gov184', real_name='综治员', role_id=gov_role.id)
        gov_user.set_password('Gov12345!')
        dt_user = User(username='dt184', real_name='软表员', role_id=dt_only_role.id)
        dt_user.set_password('Dt123456!')
        db.session.add_all([admin, gov_user, dt_user])
        db.session.commit()
        yield app, {
            'admin_id': admin.id, 'admin_role_id': admin_role.id,
            'gov_id': gov_user.id, 'gov_role_id': gov_role.id,
            'dt_id': dt_user.id, 'dt_role_id': dt_only_role.id,
            'data_dir': data_dir,
        }


def _login(client, uid, uname, role_id):
    with client.session_transaction() as sess:
        sess['user_id'] = uid
        sess['username'] = uname
        sess['role_id'] = role_id
        sess['csrf_token'] = 'test-csrf-184'


def _make_xlsx_bytes(headers, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Sheet1'
    ws.append(headers)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def _seed_table(code, name, module_key, group_name=None, anchor_tab_key=''):
    tbl = facade.create_table(
        module_key,
        code,
        name,
        group_name=group_name,
        fields=[
            {'code': 'f_name', 'display_name': '姓名', 'data_type': 'text', 'sensitivity': 'none', 'is_required': False},
            {'code': 'f_note', 'display_name': '备注', 'data_type': 'text', 'sensitivity': 'none', 'is_required': False},
        ],
        created_by='admin184',
    )
    db.session.add(DynamicRecord(
        table_id=tbl.id,
        data=json.dumps({'f_name': '张三', 'f_note': '测试'}, ensure_ascii=False),
        created_by='admin184',
    ))
    db.session.commit()
    store = SoftTableLayoutStore(os.path.join(config.DATA_DIR, 'softtable_layouts'))
    lay = store.get_layout(code, fallback_title=name, col_count=2)
    if group_name:
        lay['workbook_group'] = group_name
    if anchor_tab_key:
        lay['anchor_tab_key'] = anchor_tab_key
    store.save_layout(code, lay)
    return tbl


def test_p0_dynatable_module_permission_decoupling(ctx):
    app, info = ctx
    with app.app_context():
        _seed_table('gov_custom_184', '综治专项排查表', 'governance')
        _seed_table('civil_custom_184', '民政专项统计表', 'civil')

    gov_client = app.test_client()
    _login(gov_client, info['gov_id'], 'gov184', info['gov_role_id'])
    # 综治专干无 dynatable.*，但应可访问归属 governance 的软表页与 A4 工作台数据
    assert gov_client.get('/dynatable/t/gov_custom_184').status_code == 200
    r_a4 = gov_client.get('/dynatable/api/t/gov_custom_184/a4-data')
    assert r_a4.status_code == 200 and r_a4.get_json()['success'] is True
    # 访问归属 civil 的软表被权限墙拦住
    assert gov_client.get('/dynatable/t/civil_custom_184').status_code == 403
    assert gov_client.get('/dynatable/api/t/civil_custom_184/a4-data').status_code == 403

    # 兼容旧角色：仅配 dynatable.view 依然可以读取
    dt_client = app.test_client()
    _login(dt_client, info['dt_id'], 'dt184', info['dt_role_id'])
    assert dt_client.get('/dynatable/t/civil_custom_184').status_code == 200


def test_p0_cross_db_search_and_autofill_permission_guards(ctx):
    app, info = ctx
    with app.app_context():
        _seed_table('civil_guard_184', '民政回填测试表', 'civil')
        rec = DynamicRecord.query.first()
        rec_id = rec.id

    dt_client = app.test_client()
    _login(dt_client, info['dt_id'], 'dt184', info['dt_role_id'])
    # 仅有 dynatable.view 不得跨库搜索高龄/关爱/残疾物理库
    assert dt_client.get('/dynatable/api/elder-subsidy/search?q=张').status_code == 403
    assert dt_client.get('/dynatable/api/care/search?q=张').status_code == 403
    assert dt_client.get('/dynatable/api/disabled/search?q=张').status_code == 403
    # 跨库 autofill 也须 403 拦截
    headers = {'X-CSRF-Token': 'test-csrf-184'}
    assert dt_client.post(
        f'/dynatable/api/t/civil_guard_184/record/{rec_id}/autofill',
        json={'disabled_id': 1}, headers=headers,
    ).status_code == 403
    assert dt_client.post(
        f'/dynatable/api/t/civil_guard_184/record/{rec_id}/autofill',
        json={'elder_subsidy_id': 1}, headers=headers,
    ).status_code == 403

    # 管理员放行 200
    adm = app.test_client()
    _login(adm, info['admin_id'], 'admin184', info['admin_role_id'])
    assert adm.get('/dynatable/api/elder-subsidy/search?q=张').status_code == 200
    assert adm.get('/dynatable/api/care/search?q=张').status_code == 200
    assert adm.get('/dynatable/api/disabled/search?q=张').status_code == 200


def test_scheme_c_two_level_anchor_and_anchored_api(ctx):
    app, info = ctx
    adm = app.test_client()
    _login(adm, info['admin_id'], 'admin184', info['admin_role_id'])
    headers = {'X-CSRF-Token': 'test-csrf-184'}

    # 通过 V2 上传 + create-batch 携带 anchor_tab_key='elder-subsidy' 建表
    xlsx = _make_xlsx_bytes(['姓名', '备注'], [['唐以国', '年满80新增']])
    up = adm.post(
        '/dynatable/api/upload-v2',
        data={'file': (xlsx, '高龄津贴增减变动表.xlsx')},
        content_type='multipart/form-data',
        headers=headers,
    )
    assert up.status_code == 200 and up.get_json()['success'] is True
    token = up.get_json()['data']['token']

    cr = adm.post(
        '/dynatable/api/create-batch',
        json={
            'token': token,
            'module_key': 'civil',
            'anchor_tab_key': 'elder-subsidy',
            'group_name': '高龄津贴增减变动表',
            'period_tag': '2026-12',
            'items': [{
                'sheet_name': 'Sheet1',
                'table_idx': 0,
                'name': '高龄津贴增减变动表',
                'code': 'elder_anchor_184',
            }],
        },
        headers=headers,
    )
    assert cr.status_code == 200 and cr.get_json()['success'] is True

    # 同模块再建一张未挂二级锚点的公共扩展表
    with app.app_context():
        _seed_table('civil_public_184', '民政公共扩展表', 'civil')
        dyn_tabs = facade.list_dynamic_tabs('civil')
        codes_in_ext = [it['kwargs']['code'] for it in dyn_tabs['items']]
        # 挂了二级锚点的表不再污染顶部公共扩展行；未挂锚点的表保留且附带 perm
        assert 'elder_anchor_184' not in codes_in_ext
        assert 'civil_public_184' in codes_in_ext
        assert dyn_tabs['items'][0].get('perm') == 'dibao.view'

    # /dynatable/api/anchored 按路径精准返回该表
    r_anc = adm.get('/dynatable/api/anchored?path=/elder-subsidy/')
    assert r_anc.status_code == 200
    body = r_anc.get_json()['data']
    assert body['anchor']['anchor_key'] == 'elder-subsidy'
    assert [t['code'] for t in body['tables']] == ['elder_anchor_184']

    # 无权用户（综治专干）访问 /dynatable/api/anchored?path=/elder-subsidy/ 返回空列表
    gov_client = app.test_client()
    _login(gov_client, info['gov_id'], 'gov184', info['gov_role_id'])
    r_gov = gov_client.get('/dynatable/api/anchored?path=/elder-subsidy/')
    assert r_gov.status_code == 200
    assert r_gov.get_json()['data']['tables'] == []

    # 独立软表页渲染出「返回「高龄补贴」」按钮与 backUrl
    page = adm.get('/dynatable/t/elder_anchor_184')
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert '返回「高龄补贴」' in html
    assert 'href="/elder-subsidy/"' in html


def test_p1_civilization_link_upload_preselect_and_election_tabs(ctx):
    app, info = ctx
    with app.app_context():
        _seed_table('civ_custom_184', '文明志愿排班表', 'civilization')
        _seed_table('el_custom_184', '换届选区摸排表', 'election')

    adm = app.test_client()
    _login(adm, info['admin_id'], 'admin184', info['admin_role_id'])

    # 1. 文明实践站概览链接必须为 /dynatable/t/<code>
    ov = adm.get('/civilization/api/overview')
    assert ov.status_code == 200
    rosters = ov.get_json()['data']['rosters']
    civ_item = next(r for r in rosters if r['code'] == 'civ_custom_184')
    assert civ_item['url'] == '/dynatable/t/civ_custom_184'

    # 2. /dynatable/upload 同时兼容 ?module= 与 ?module_key=&anchor_tab_key=
    u1 = adm.get('/dynatable/upload?module=civilization')
    assert u1.status_code == 200
    assert '"preselectModule": "civilization"' in u1.get_data(as_text=True) or 'preselectModule: "civilization"' in u1.get_data(as_text=True)

    u2 = adm.get('/dynatable/upload?module_key=civil&anchor_tab_key=elder-subsidy')
    assert u2.status_code == 200
    u2_html = u2.get_data(as_text=True)
    assert 'preselectModule: "civil"' in u2_html
    assert 'preselectAnchor: "elder-subsidy"' in u2_html

    # 3. 选举首页渲染动态胶囊
    el_page = adm.get('/election/')
    assert el_page.status_code == 200
    assert '换届选区摸排表' in el_page.get_data(as_text=True)


def test_p1_clone_period_group_and_p2_converged_active_key(ctx):
    app, info = ctx
    with app.app_context():
        t1 = _seed_table('grp_main_184', '换届表主表', 'civil', group_name='测试整组184')
        t2 = _seed_table('grp_sub_184', '换届表附表', 'civil', group_name='测试整组184')
        # P2：多子表收敛胶囊切到第 2 张子表时，nav_active 仍命中首表 key
        assert facade.resolve_dynamic_tab_active_key(t2) == 'dt:' + t1.code

    adm = app.test_client()
    _login(adm, info['admin_id'], 'admin184', info['admin_role_id'])
    headers = {'X-CSRF-Token': 'test-csrf-184'}

    # P1：整组期次结转后，主表与兄弟表的 workbook_group 均更新为新组名，a4-data 分区不断链
    cl = adm.post(
        '/dynatable/api/t/grp_main_184/clone-period',
        json={'period_tag': '2027-01', 'copy_records': True, 'clone_group': True},
        headers=headers,
    )
    assert cl.status_code == 200 and cl.get_json()['success'] is True
    new_main_code = cl.get_json()['data']['code']

    a4 = adm.get(f'/dynatable/api/t/{new_main_code}/a4-data')
    assert a4.status_code == 200
    data = a4.get_json()['data']
    assert data['layout']['workbook_group'] == '测试整组184（2027-01）'
    assert len(data['siblings']) == 2


# ===================== 套打复核回归（184 复核追加：补丁原样代码上先红，修本体后转绿） =====================

_CSRF = {'X-CSRF-Token': 'test-csrf-184'}


def _mk_user(app, uname, perms):
    """按权限位字典建非管理员用户，返回 (user_id, role_id)。"""
    with app.app_context():
        role = Role(name='角色-' + uname, permissions=json.dumps(perms))
        db.session.add(role)
        db.session.flush()
        u = User(username=uname, real_name=uname, role_id=role.id)
        u.set_password('Pw184abc!')
        db.session.add(u)
        db.session.commit()
        return u.id, role.id


def _client(app, uid, uname, role_id):
    c = app.test_client()
    _login(c, uid, uname, role_id)
    return c


def _stored_layout(code):
    return SoftTableLayoutStore(os.path.join(config.DATA_DIR, 'softtable_layouts')).get_layout(code)


def test_explicit_module_key_cannot_override_table_owner(ctx):
    """184 复核①：带 <code> 的端点以表的真实归属为准——客户端自报 module_key / anchor_tab_key 改参不得越权（183 同族）。"""
    app, info = ctx
    with app.app_context():
        _seed_table('civil_owner_184', '民政归属核验表', 'civil')
        _seed_table('gov_owner_184', '综治归属核验表', 'governance')
    dis_view_id, dis_view_role = _mk_user(app, 'dis184', {'disabled.view': True})
    gov = _client(app, info['gov_id'], 'gov184', info['gov_role_id'])

    # 综治专干（仅 mediation.*）给民政表带上自报归属
    for url in ('/dynatable/t/civil_owner_184?module_key=governance',
                '/dynatable/t/civil_owner_184?module=governance',
                '/dynatable/api/t/civil_owner_184/records?module_key=governance',
                '/dynatable/api/t/civil_owner_184/a4-data?module_key=governance',
                '/dynatable/api/t/civil_owner_184/export?module_key=governance'):
        assert gov.get(url).status_code == 403, url
    # JSON body 自报归属
    assert gov.post('/dynatable/api/t/civil_owner_184/layout',
                    json={'module_key': 'governance', 'layout_mode': 'standard'},
                    headers=_CSRF).status_code == 403
    assert gov.post('/dynatable/api/t/civil_owner_184/record/1/autofill',
                    json={'module_key': 'governance', 'disabled_id': 1},
                    headers=_CSRF).status_code == 403
    # 自报 anchor_tab_key 换权限位：仅持 disabled.view 者不得凭改参读未挂锚点的民政表
    dis = _client(app, dis_view_id, 'dis184', dis_view_role)
    assert dis.get('/dynatable/t/civil_owner_184?anchor_tab_key=disabled').status_code == 403
    assert dis.get('/dynatable/api/t/civil_owner_184/records?anchor_tab_key=disabled').status_code == 403

    # 本模块表不受噪声参数影响（真实归属 governance → mediation.view 放行）
    assert gov.get('/dynatable/t/gov_owner_184?module_key=civil').status_code == 200
    assert gov.get('/dynatable/api/t/gov_owner_184/records?anchor_tab_key=disabled').status_code == 200


def test_layout_save_cannot_rewrite_anchor_tab_key(ctx):
    """184 复核②：anchor_tab_key 决定表的权限模块位，属挂载属性——非管理员不得借保存版式改锚（改锚=改谁能看这张表）。"""
    app, info = ctx
    with app.app_context():
        _seed_table('civil_anchor_lock_184', '民政锚点锁定表', 'civil')
    editor_id, editor_role = _mk_user(
        app, 'dibaoedit184', {'dibao.view': True, 'dibao.add': True, 'dibao.edit': True})
    dis_view_id, dis_view_role = _mk_user(app, 'disview184', {'disabled.view': True})
    editor = _client(app, editor_id, 'dibaoedit184', editor_role)
    dis = _client(app, dis_view_id, 'disview184', dis_view_role)

    # 民政经办人保存版式时夹带 anchor_tab_key=disabled（把表改挂到残疾查询页 = 放开给 disabled.view 角色）
    r = editor.post('/dynatable/api/t/civil_anchor_lock_184/layout',
                    json={'layout_mode': 'standard', 'anchor_tab_key': 'disabled', 'period_tag': '2026-12'},
                    headers=_CSRF)
    assert r.status_code == 200 and r.get_json()['success'] is True
    with app.app_context():
        lay = _stored_layout('civil_anchor_lock_184')
    assert lay.get('period_tag') == '2026-12', '版式其它字段应正常保存'
    assert (lay.get('anchor_tab_key') or '') == '', '非管理员不得经版式端点改挂载锚点'
    assert dis.get('/dynatable/api/t/civil_anchor_lock_184/records').status_code == 403

    # 管理员可改锚，但须是该模块的合法锚点
    adm = _client(app, info['admin_id'], 'admin184', info['admin_role_id'])
    bad = adm.post('/dynatable/api/t/civil_anchor_lock_184/layout',
                   json={'layout_mode': 'standard', 'anchor_tab_key': 'no-such-anchor'}, headers=_CSRF)
    assert bad.status_code == 400
    ok = adm.post('/dynatable/api/t/civil_anchor_lock_184/layout',
                  json={'layout_mode': 'standard', 'anchor_tab_key': 'disabled'}, headers=_CSRF)
    assert ok.status_code == 200 and ok.get_json()['success'] is True
    with app.app_context():
        lay2 = _stored_layout('civil_anchor_lock_184')
    assert lay2.get('anchor_tab_key') == 'disabled'
    # 改锚后权限位随之落为 disabled.view
    assert dis.get('/dynatable/api/t/civil_anchor_lock_184/records').status_code == 200


def test_business_only_role_can_upload_and_create_with_module_declared(ctx):
    """184 复核③：业务权限位角色（无 dynatable.*）走「挂新软表到此」全链路——解析/建表按自报归属模块鉴权。"""
    app, _info = ctx
    civil_add_id, civil_add_role = _mk_user(app, 'civiladd184', {'dibao.view': True, 'dibao.add': True})
    c = _client(app, civil_add_id, 'civiladd184', civil_add_role)

    page = c.get('/dynatable/upload?module_key=civil&anchor_tab_key=elder-subsidy')
    assert page.status_code == 200
    assert 'preselectModule: "civil"' in page.get_data(as_text=True)
    assert 'preselectAnchor: "elder-subsidy"' in page.get_data(as_text=True)

    xlsx = _make_xlsx_bytes(['姓名', '备注'], [['李四', '业务角色建表']])
    up = c.post('/dynatable/api/upload-v2',
                data={'file': (xlsx, '业务角色建表.xlsx'), 'module_key': 'civil'},
                content_type='multipart/form-data', headers=_CSRF)
    assert up.status_code == 200 and up.get_json()['success'] is True
    token = up.get_json()['data']['token']

    cr = c.post('/dynatable/api/create-batch', json={
        'token': token, 'module_key': 'civil', 'anchor_tab_key': 'elder-subsidy',
        'items': [{'sheet_name': 'Sheet1', 'table_idx': 0, 'name': '业务角色建表',
                   'code': 'civil_biz_anchor_184'}],
    }, headers=_CSRF)
    assert cr.status_code == 200 and cr.get_json()['success'] is True

    anchored = c.get('/dynatable/api/anchored?path=/elder-subsidy/')
    assert anchored.status_code == 200
    assert [t['code'] for t in anchored.get_json()['data']['tables']] == ['civil_biz_anchor_184']
    pg = c.get('/dynatable/t/civil_biz_anchor_184')
    assert pg.status_code == 200 and '返回「高龄补贴」' in pg.get_data(as_text=True)


def test_legacy_dynatable_role_still_sees_dynamic_chips(ctx):
    """184 复核④：动态胶囊附带业务权限位后，旧 dynatable.* 角色的胶囊可见性须与后端闸门同口径（业务位 或 dynatable 位）。"""
    app, info = ctx
    with app.app_context():
        _seed_table('civil_pub_a_184', '民政公共表甲', 'civil')
        _seed_table('civil_pub_b_184', '民政公共表乙', 'civil')
    dt = _client(app, info['dt_id'], 'dt184', info['dt_role_id'])
    page = dt.get('/dynatable/t/civil_pub_a_184')
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert '#tab=dt:civil_pub_a_184' in html and '#tab=dt:civil_pub_b_184' in html
    # 后端闸门同口径：点进去也放行
    assert dt.get('/dynatable/t/civil_pub_b_184').status_code == 200


def test_veteran_table_defaults_to_veteran_page_head(ctx):
    """184 复核⑤：退役军人模块无公共「扩展台账」行，上传页承诺「默认挂退役军人主页面页头」——未选锚点时后端须兑现，否则建出的表全站无入口。"""
    app, info = ctx
    adm = _client(app, info['admin_id'], 'admin184', info['admin_role_id'])

    # 上传页脚本对 veteran 模块的默认项文案承诺「挂退役军人主页面页头」
    _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(_root, 'static', 'js', 'pages', 'dynatable_v2_upload.js'),
              encoding='utf-8') as fh:
        assert '挂退役军人主页面页头' in fh.read()

    xlsx = _make_xlsx_bytes(['姓名', '备注'], [['王五', '退役军人建表']])
    up = adm.post('/dynatable/api/upload-v2',
                  data={'file': (xlsx, '退役军人建表.xlsx'), 'module_key': 'veteran'},
                  content_type='multipart/form-data', headers=_CSRF)
    assert up.status_code == 200 and up.get_json()['success'] is True
    cr = adm.post('/dynatable/api/create-batch', json={
        'token': up.get_json()['data']['token'], 'module_key': 'veteran',
        'items': [{'sheet_name': 'Sheet1', 'table_idx': 0, 'name': '退役军人建表',
                   'code': 'vet_default_184'}],
    }, headers=_CSRF)
    assert cr.status_code == 200 and cr.get_json()['success'] is True

    r = adm.get('/dynatable/api/anchored?path=/veteran/')
    assert r.status_code == 200
    assert [t['code'] for t in r.get_json()['data']['tables']] == ['vet_default_184']


def test_anchor_urls_are_canonical_get_routes(ctx):
    """184 复核⑥：锚点与模块首页 URL 须与真实路由逐字一致（斜杠风格不符=多一跳 308；写错=返回按钮 404）。"""
    app, _info = ctx
    from utils.dynatable_modules import ANCHOR_OPTIONS, MODULE_HOME_URLS, resolve_anchor_by_path
    from utils.permissions import BLUEPRINT_MODULES

    rules = {str(r.rule) for r in app.url_map.iter_rules() if 'GET' in r.methods}
    known_perm_modules = set(BLUEPRINT_MODULES.values())
    seen = {}
    for mk, opts in ANCHOR_OPTIONS.items():
        assert opts, mk
        for o in opts:
            assert o['url'] in rules, '%s/%s 锚点 URL 不是真实 GET 路由：%s' % (mk, o['key'], o['url'])
            assert o['url'] not in seen, '锚点 URL 跨模块撞车：%s <-> %s' % (seen.get(o['url']), (mk, o['key']))
            seen[o['url']] = (mk, o['key'])
            assert o['perm'] in known_perm_modules, '%s/%s perm 不是已登记权限模块：%s' % (
                mk, o['key'], o['perm'])
            hit = resolve_anchor_by_path(o['url'])
            assert hit and hit['module_key'] == mk and hit['anchor_key'] == o['key']
            # 客户端 _normPath 去尾斜杠后仍须命中同一锚点
            hit2 = resolve_anchor_by_path(o['url'].rstrip('/'))
            assert hit2 and hit2['anchor_key'] == o['key']
    for mk, u in MODULE_HOME_URLS.items():
        assert u in rules, '%s 模块首页 URL 不是真实 GET 路由：%s' % (mk, u)


_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    with open(os.path.join(_ROOT, rel), encoding='utf-8') as fh:
        return fh.read().replace('\r\n', '\n')


def _strip_comments(src, drop_strings=False):
    """剔除 // 与 /* */ 注释（避免注释里的标识符干扰契约断言）；drop_strings=True 时字符串/正则字面量替换为 0。"""
    out, i, n = [], 0, len(src)
    regex_prev = '(,=:[!&|?{};+-*%<>~^'
    while i < n:
        c = src[i]
        nxt = src[i + 1] if i + 1 < n else ''
        if c == '/' and nxt == '/':
            while i < n and src[i] != '\n':
                i += 1
        elif c == '/' and nxt == '*':
            j = src.find('*/', i + 2)
            i = n if j < 0 else j + 2
            out.append(' ')
        elif c in ('"', "'", '`'):
            q, start, i = c, i, i + 1
            while i < n and src[i] != q:
                i += 2 if src[i] == '\\' else 1
            i += 1
            out.append('0' if drop_strings else src[start:i])
        elif c == '/':
            prev = ''.join(out).rstrip()
            if not prev or prev[-1] in regex_prev:
                # 正则字面量：吃到未转义的 /（跳过字符类），避免其中的引号误导字符串扫描
                start, i, in_cls = i, i + 1, False
                while i < n:
                    ch = src[i]
                    if ch == '\\':
                        i += 2
                        continue
                    if ch == '[':
                        in_cls = True
                    elif ch == ']':
                        in_cls = False
                    elif (ch == '/' and not in_cls) or ch == '\n':
                        break
                    i += 1
                i += 1
                out.append('0' if drop_strings else src[start:i])
            else:
                out.append(c)
                i += 1
        else:
            out.append(c)
            i += 1
    return ''.join(out)


def _brackets_balanced(src):
    """粗检括号配平：剔除注释与字符串字面量后 () [] {} 必须成对。"""
    src = _strip_comments(src, drop_strings=True)
    stack = []
    pairs = {')': '(', ']': '[', '}': '{'}
    for ch in src:
        if ch in '([{':
            stack.append(ch)
        elif ch in pairs:
            if not stack or stack.pop() != pairs[ch]:
                return False
    return not stack


def test_frontend_js_hardening_for_anchor_flow():
    """184 复核③⑦⑧（前端静态契约；真实行为由隔离实例 + 内嵌浏览器实证背书）。"""
    import re
    a4 = _strip_comments(_read('static/js/pages/dynatable_a4_view.js'))
    # ⑦ 删表回跳：全站配置对象只有 window.__ST_LIST__ / __ST_ROSTER__，补丁原引用的两个简称配置
    #    从未定义 → 删表成功后 ReferenceError、页面不跳转
    assert 'LIST_CFG' not in a4 and 'ROSTER_CFG' not in a4
    assert 'var BOOT = window.__ST_LIST__ || window.__ST_ROSTER__;' in a4
    assert re.search(r"window\.location\.href = \(BOOT && BOOT\.backUrl\) \|\| rosterHome \|\| \(BASE \+ '/'\);", a4)
    assert ".replace(/\\/roster\\/[^/]*\\/?$/, '/')" in a4
    assert "backUrl: {{ (back_url if back_url is defined else '/dynatable/') | tojson }}" in _read(
        'templates/dynatable/list.html')

    bar = _strip_comments(_read('static/js/components/softtable_anchor_bar.js'))
    # ⑧ 条子位置：页头与胶囊同在时取文档序靠后者之后（补丁原「优先胶囊之后」在「胶囊→页头」页序下插到主标题上方）
    assert 'var target = pageHead || chips;' in bar
    assert 'pageHead.compareDocumentPosition(chips) & Node.DOCUMENT_POSITION_FOLLOWING' in bar
    assert 'var target = chips || pageHead;' not in bar
    # ⑨ 文明实践站用自有页头 .cv-head（无 .sc-page-head / .sc-chips）：注入器与早退守卫都须认它，
    #    否则挂到「文明实践站」锚点的表既不进胶囊行（已挂锚点被剔除）也不进页头条，全站无入口
    assert "var HEAD_SEL = '.sc-page-head, .cv-head';" in bar
    assert bar.count('_findTarget(container)') >= 2

    up = _strip_comments(_read('static/js/pages/dynatable_v2_upload.js'))
    # ③ 解析 / 重解析请求自报归属模块（业务权限位角色无 dynatable.*，原补丁上传即 403）
    assert "fd.append('module_key', currentModuleKey());" in up
    assert up.count('module_key: currentModuleKey()') == 2

    for name in ('static/js/pages/dynatable_a4_view.js', 'static/js/components/softtable_anchor_bar.js',
                 'static/js/pages/dynatable_v2_upload.js'):
        assert _brackets_balanced(_read(name)), '%s 括号不配平' % name
