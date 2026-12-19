# -*- coding: utf-8 -*-
"""Patch 169 后端验收测试：
1. 应急管理三张物理表（应急分队 / 物资总账 / 防汛劝导双年值班表）CRUD、导入、R12 脱敏与 KPI 汇总；
2. 第 8 行表头扫描（安全排查问题表模板口径）与安全工作目录树多 Sheet V2 批量建表挂载；
3. 通用 Word 引擎按 module_key 权限解耦（safety / emergency / governance 独立隔离，不强绑 notice）。
"""
import io
import json
import openpyxl
import docx

from models import db, Role, User, SafetyNode, DynamicField


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess['user_id'] = user_id
        sess['username'] = f'user_{user_id}'
        sess['csrf_token'] = 'test_csrf_169'


def _make_user(app, username, permissions):
    with app.app_context():
        v3 = {'schema_version': 3}
        for m, acts in permissions.items():
            for a in acts:
                v3[f'{m}.{a}'] = True
        role = Role(name=f'role_{username}', permissions=json.dumps(v3, ensure_ascii=False), is_system=False)
        db.session.add(role)
        db.session.flush()
        user = User(username=username, password_hash='x', role_id=role.id, is_active=True)
        db.session.add(user)
        db.session.commit()
        return user.id


def _xlsx_bytes(sheets_dict):
    wb = openpyxl.Workbook()
    first = True
    for sname, rows in sheets_dict.items():
        ws = wb.active if first else wb.create_sheet(title=sname)
        ws.title = sname
        first = False
        for r in rows:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def _docx_bytes(title_text):
    d = docx.Document()
    d.add_heading(title_text, level=1)
    tbl = d.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = '姓名'
    tbl.cell(0, 1).text = ''
    tbl.cell(1, 0).text = '联系电话'
    tbl.cell(1, 1).text = ''
    buf = io.BytesIO()
    d.save(buf)
    buf.seek(0)
    return buf


def test_emergency_three_physical_tables_and_r12_masking(isolated_app_factory):
    app = isolated_app_factory()
    from utils.crypto import key_holder
    if not key_holder.is_initialized:
        key_holder.initialize('test_passphrase_169')
    """三物理表 CRUD、多 Sheet 值班表导入、同构物资归一与 R12 脱敏验证。"""
    uid = _make_user(app, 'em_tester_169', {
        'safety': ['view', 'add', 'edit', 'delete', 'export'],
    })
    client = app.test_client()
    _login(client, uid)

    # 1. 应急分队导入（第 3 行表头）
    team_buf = _xlsx_bytes({
        'Sheet1': [
            ['测试社区防汛减灾应急分队队员花名册'],
            ['填报单位：测试社区'],
            ['序号', '姓名', '性别', '队内职务', '乡镇（街道）', '村（社区）', '联系电话', '单位职务', '家庭住址', '救援特长'],
            ['1', '测试队员甲', '男', '分队长', '测试镇', '石垭社区', '13811112201', '社区干部', '场镇1号', '抢险排涝'],
            ['2', '测试队员乙', '女', '联络员', '测试镇', '石垭社区', '13811112202', '网格员', '一组8号', '通讯联络'],
        ]
    })
    r = client.post('/safety/api/emergency/teams/import', data={
        'file': (team_buf, '防汛减灾应急分队队员花名册.xlsx'),
    }, content_type='multipart/form-data', headers={'X-CSRF-Token': 'test_csrf_169'})
    assert r.status_code == 200 and r.get_json()['success'] is True
    assert r.get_json()['data']['added'] == 2

    # 普通权限列表必须脱敏
    r_list = client.get('/safety/api/emergency/teams')
    items = r_list.get_json()['data']['items']
    assert len(items) == 2
    assert items[0]['phone'] == '138****2201'

    # 2. 物资总账同构归一（应急物资 7 列 + 消防物资 7 列 + 防汛清单 5 列）
    sup_buf = _xlsx_bytes({
        'Sheet1': [
            ['测试社区消防物资清单登记表'],
            ['序号', '名称', '数量', '是否正常', '是否增补', '存放地点', '备注'],
            ['1', '干粉灭火器', 20, '是', '否', '器材库A', '良好'],
            ['2', '消防水带', 4, '否', '是', '器材库A', '待补'],
        ]
    })
    r_sup = client.post('/safety/api/emergency/supplies/import', data={
        'file': (sup_buf, '石垭社区消防物资清单登记表.xlsx'),
    }, content_type='multipart/form-data', headers={'X-CSRF-Token': 'test_csrf_169'})
    assert r_sup.status_code == 200 and r_sup.get_json()['data']['category'] == '消防物资'

    # 3. 双年度多 Sheet 值班表导入（2025 + 2026）
    duty_buf = _xlsx_bytes({
        '2025': [
            ['2025年防汛值班表'],
            ['日 期', '周数', '值班人员', '值班电话'],
            ['2025-07-10', '第28周', '测试值班员甲', '13922223301'],
        ],
        '2026': [
            ['2026年防汛值班表'],
            ['日 期', '周数', '值班人员', '值班电话'],
            ['2026-06-15', '第25周', '测试值班员乙', '13922223302'],
        ],
    })
    r_duty = client.post('/safety/api/emergency/duty/import', data={
        'file': (duty_buf, '石垭社区2026年防汛减灾值班表.xlsx'),
    }, content_type='multipart/form-data', headers={'X-CSRF-Token': 'test_csrf_169'})
    assert r_duty.status_code == 200 and r_duty.get_json()['data']['added'] == 2
    assert r_duty.get_json()['data']['sheets'] == 2

    # 4. KPI 汇总校验
    r_sum = client.get('/safety/api/emergency/summary')
    sdata = r_sum.get_json()['data']
    assert sdata['team_count'] == 2
    assert sdata['supply_total_qty'] == 24
    assert sdata['supply_warn_count'] == 1
    assert sdata['today_duty']['phone'] == '139****3302'


def test_row8_header_and_safety_multisheet_v2_mount(isolated_app_factory):
    app = isolated_app_factory()
    from utils.crypto import key_holder
    if not key_holder.is_initialized:
        key_holder.initialize('test_passphrase_169')
    """第 8 行表头扫描 + 安全工作目录多 Sheet V2 批量建表挂载 + R12 敏感列自动识别。"""
    from utils.spreadsheet_reader import read_spreadsheet_table

    # 1. 第 8 行表头（前 7 行为标题/填报说明）
    row8_buf = _xlsx_bytes({
        'Sheet0': [
            ['测试镇安全隐患排查问题表'],
            ['填报说明：请如实填写'],
            ['检查时间：2026年12月'],
            ['填报单位：测试社区'],
            ['审核人：测试审核员'],
            ['联系电话：0817-0000000'],
            ['注：整改措施须明确'],
            ['被检查单位', '单位地址', '单位负责人', '隐患类型', '隐患问题', '落实整改措施'],
            ['测试商铺甲', '场镇1号', '测试店主甲', '消防', '通道堵塞', '已清理'],
        ]
    })
    hdrs, rows = read_spreadsheet_table('安全排查问题表模板.xlsx', row8_buf)
    assert hdrs == ['被检查单位', '单位地址', '单位负责人', '隐患类型', '隐患问题', '落实整改措施']
    assert len(rows) == 1 and rows[0][0] == '测试商铺甲'

    # 2. 安全目录树多 Sheet 建表挂载
    uid = _make_user(app, 'sf_multi_169', {'safety': ['view', 'add', 'edit', 'delete']})
    client = app.test_client()
    _login(client, uid)

    with app.app_context():
        folder = SafetyNode.query.filter_by(parent_id=None, name='交通资料').first()
        if not folder:
            folder = SafetyNode(parent_id=None, name='交通资料', node_type='folder')
            db.session.add(folder)
            db.session.commit()
        folder_id = folder.id

    multi_buf = _xlsx_bytes({
        '育英驾驶员': [
            ['育英片区驾驶员信息'],
            ['编号', '村(组)', '驾驶人姓名', '驾驶证号', '联系电话'],
            ['1', '一组', '测试驾驶人甲', '511324198501010019', '13833334401'],
        ],
        '育英车辆': [
            ['育英片区车辆信息'],
            ['编号', '车辆号牌', '车辆类型', '车主姓名', '联系电话'],
            ['1', '川RTEST01', '小客车', '测试车主甲', '13833334401'],
        ],
    })
    up = client.post('/safety/api/table/upload', data={
        'file': (multi_buf, '驾驶员及车辆信息台账.xlsx'),
    }, content_type='multipart/form-data', headers={'X-CSRF-Token': 'test_csrf_169'})
    up_json = up.get_json()
    assert up.status_code == 200 and up_json['success'] is True
    assert up_json['data']['sheet_count'] == 2

    cr = client.post('/safety/api/table/create-multi', headers={'X-CSRF-Token': 'test_csrf_169'}, json={
        'token': up_json['data']['token'],
        'parent_id': folder_id,
        'base_name': '驾驶员及车辆台账',
    })
    cr_json = cr.get_json()
    assert cr.status_code == 200 and cr_json['success'] is True
    assert len(cr_json['data']['items']) == 2

    with app.app_context():
        codes = [it['code'] for it in cr_json['data']['items']]
        sens_fields = DynamicField.query.filter(
            DynamicField.table_id.isnot(None),
            DynamicField.sensitivity == 'identity',
        ).all()
        assert len(sens_fields) >= 2
        mounted = SafetyNode.query.filter(
            SafetyNode.parent_id == folder_id,
            SafetyNode.node_type == 'table',
            SafetyNode.table_code.in_(codes),
        ).count()
        assert mounted == 2


def test_word_form_permission_decoupling_across_three_modules(isolated_app_factory):
    app = isolated_app_factory()
    """通用 Word 引擎按 module_key 解耦 notice 权限位：safety/emergency/governance 各自独立鉴权。"""
    sf_uid = _make_user(app, 'only_safety_169', {'safety': ['view', 'add', 'edit', 'delete', 'export']})
    gv_uid = _make_user(app, 'only_gov_169', {'mediation': ['view', 'add', 'edit', 'delete', 'export']})

    c_sf = app.test_client()
    _login(c_sf, sf_uid)

    # 仅有 safety 权限：可上传并列出 safety 与 emergency 模板，但访问 governance/notice 返回 403
    r_up_em = c_sf.post('/word-form/api/template/upload', data={
        'file': (_docx_bytes('应急响应记录表'), '应急响应记录表.docx'),
        'module_key': 'emergency',
        'category': '应急响应',
    }, content_type='multipart/form-data', headers={'X-CSRF-Token': 'test_csrf_169'})
    assert r_up_em.status_code == 200 and r_up_em.get_json()['success'] is True
    em_tpl_id = r_up_em.get_json()['data']['id']

    assert c_sf.get('/word-form/api/templates?module_key=emergency').status_code == 200
    assert c_sf.get('/word-form/api/templates?module_key=safety').status_code == 200
    assert c_sf.get(f'/word-form/api/template/{em_tpl_id}').status_code == 200
    assert c_sf.get('/word-form/api/templates?module_key=governance').status_code == 403
    assert c_sf.get('/word-form/api/templates').status_code == 403  # 未传 module_key 回退 notice → 403

    # 仅有 mediation 权限：可上传并列出 governance 模板，访问 safety 返回 403
    c_gv = app.test_client()
    _login(c_gv, gv_uid)

    r_up_gv = c_gv.post('/word-form/api/template/upload', data={
        'file': (_docx_bytes('驾驶员道路交通安全责任书'), '驾驶员道路交通安全责任书.docx'),
        'module_key': 'governance',
        'category': '道交安全',
    }, content_type='multipart/form-data', headers={'X-CSRF-Token': 'test_csrf_169'})
    assert r_up_gv.status_code == 200 and r_up_gv.get_json()['success'] is True
    gv_tpl_id = r_up_gv.get_json()['data']['id']

    gv_list = c_gv.get('/word-form/api/templates?module_key=governance').get_json()['data']
    assert any(t['id'] == gv_tpl_id for t in gv_list)
    assert all(t['id'] != em_tpl_id for t in gv_list)  # 彻底隔离，不串台
    assert c_gv.get('/word-form/api/templates?module_key=safety').status_code == 403
    assert c_gv.get(f'/word-form/api/template/{em_tpl_id}').status_code == 403
