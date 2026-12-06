# -*- coding: utf-8 -*-
"""167 高龄补贴物理表（13真实字段+按月联合唯一）与增减变动表软表V2一键回填验收测试。"""
import io
import json
from datetime import date
import openpyxl

from models import db, ElderSubsidy, Resident, ResidentTag, DynamicTable, DynamicField, DynamicRecord, User, Role
from utils.crypto import key_holder, sha256_hash, generate_salt
from utils.permissions import BLUEPRINT_MODULES
from utils.softtable_smart_route import detect_smart_route


def _crypto_ready():
    if not key_holder.is_initialized:
        key_holder.initialize('patch167-test', salt=generate_salt())


def _login_admin(client):
    with client.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = 'admin'
        sess['role_id'] = 1


def _login_non_sensitive(app, client):
    with app.app_context():
        role = Role.query.filter_by(name='普通只读测试167').first()
        if not role:
            role = Role(
                name='普通只读测试167',
                permissions=json.dumps({'dibao.view': True, 'special': {'view_sensitive': False}}),
            )
            db.session.add(role)
            db.session.flush()
        u = User.query.filter_by(username='tester_167_masked').first()
        if not u:
            u = User(username='tester_167_masked', real_name='测试员', role_id=role.id)
            u.set_password('TestPass123!')
            db.session.add(u)
            db.session.commit()
        uid, rid = u.id, role.id
    with client.session_transaction() as sess:
        sess['user_id'] = uid
        sess['username'] = 'tester_167_masked'
        sess['role_id'] = rid


def _make_xlsx(rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def test_elder_subsidy_permission_route_and_page(isolated_app_factory):
    """权限复用 dibao，页面 200，智能路由拆分物理表与软表 V2 增减变动表。"""
    assert BLUEPRINT_MODULES.get('elder_subsidy') == 'dibao'

    r_phys = detect_smart_route('2026年高龄补贴明细 (3)(1).xlsx', {'workbook_group': '', 'sheets': []})
    assert r_phys['kind'] == 'physical_table' and r_phys['target_key'] == 'elder_subsidy'
    assert r_phys['target_url'] == '/elder-subsidy/'

    r_v2 = detect_smart_route('高龄津贴增减变动表（电子档）(1).xlsx', {'workbook_group': '', 'sheets': []})
    assert r_v2['kind'] == 'softtable_v2' and r_v2['recommended_module'] == 'civil'

    app = isolated_app_factory()
    client = app.test_client()
    _login_admin(client)
    resp = client.get('/elder-subsidy/')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert '高龄补贴' in html and 'sc-es-freeze-table' in html and '#tab=elder-subsidy' in html


def test_elder_subsidy_13_fields_monthly_dedup_history_masking_and_month_clear(isolated_app_factory):
    """按(身份证+月份)联合唯一 + 默认展示最新月 + 全部月份去重KPI + 历月流水 + 按月清空。"""
    app = isolated_app_factory()
    _crypto_ready()
    client = app.test_client()
    _login_admin(client)

    idc1 = '511321194203100011'
    idc2 = '511321193408220024'
    with app.app_context():
        res = Resident(name='测试老人甲', gender='男', birth_date=date(1942, 3, 10), address='示例镇示例村一组18号')
        res.id_card_enc = key_holder.encrypt(idc1)
        res.id_card_hash = sha256_hash(idc1)
        db.session.add(res)
        db.session.commit()

    hdr = ['姓名', '性别名称', '年龄', '身份证号', '区划编码', '户籍地址', '户籍详细地址',
           '联系电话', '补贴总额', '补发金额', '补贴标准', '补贴月份', '发放状态']
    # 导入 2026-09 与 2026-10 两个月份（测试老人甲两月均有，测试老人乙 10 月含补发）
    buf = _make_xlsx([
        hdr,
        ['测试老人甲', '男', 84, idc1, '511321102201', '示例镇示例村', '示例镇示例村一组18号', '13800008001', 50, 0, 50, '2026-09', '已发放'],
        ['测试老人甲', '男', 84, idc1, '511321102201', '示例镇示例村', '示例镇示例村一组18号', '13800008001', 50, 0, 50, '2026-10', '已发放'],
        ['测试老人乙', '女', 92, idc2, '511321102201', '示例镇示例村', '示例镇示例村二组5号', '13800008002', 300, 200, 100, '2026-10', '已发放'],
    ])
    imp = client.post('/elder-subsidy/api/import', data={'mode': 'append', 'file': (buf, 'es_2026.xlsx')},
                      content_type='multipart/form-data').get_json()
    assert imp['success'] and imp['data']['imported'] == 3

    # 居民标签回填校验
    with app.app_context():
        assert ResidentTag.query.filter_by(tag_code='高龄补贴', status='有效').first() is not None

    # 默认展示最新月份 2026-10（2人、总额 350、补发 200）
    d_latest = client.get('/elder-subsidy/api/list').get_json()['data']
    assert d_latest['resolved_month'] == '2026-10'
    assert d_latest['total'] == 2
    assert d_latest['summary']['distinct_people'] == 2
    assert d_latest['summary']['total_amount'] == 350.0
    assert d_latest['summary']['reissue_amount'] == 200.0

    # 切 ALL（全部月份）：3 条明细，但去重人数仍为 2 人，累计总额 400
    d_all = client.get('/elder-subsidy/api/list?subsidy_month=ALL').get_json()['data']
    assert d_all['total'] == 3
    assert d_all['summary']['distinct_people'] == 2
    assert d_all['summary']['total_amount'] == 400.0

    # 详情接口含测试老人甲 2 期历月流水（累计 100 元）
    row_a = next(x for x in d_latest['data'] if x['name'] == '测试老人甲')
    assert row_a['resident_linked'] is True
    det = client.get(f"/elder-subsidy/api/detail/{row_a['id']}").get_json()['data']
    assert len(det['history']) == 2 and det['history_total_amount'] == 100.0

    # 非敏感角色列表脱敏
    c_mask = app.test_client()
    _login_non_sensitive(app, c_mask)
    m_row = c_mask.get('/elder-subsidy/api/list').get_json()['data']['data'][0]
    assert '*' in m_row['id_card'] and '*' in m_row['phone']

    # 按月清空 2026-10，不影响 2026-09
    clr = client.post('/elder-subsidy/api/clear', data={'scope': 'month', 'subsidy_month': '2026-10'}).get_json()
    assert clr['success'] and clr['data']['deleted'] == 2
    after = client.get('/elder-subsidy/api/list').get_json()['data']
    assert after['resolved_month'] == '2026-09' and after['total'] == 1


def test_dynatable_elder_subsidy_search_and_autofill_for_change_table(isolated_app_factory):
    """软表 V2《高龄津贴增减变动表》支持搜索高龄补贴物理库与 80+ 居民并一键回填。"""
    app = isolated_app_factory()
    _crypto_ready()
    client = app.test_client()
    _login_admin(client)

    idc = '511321193511040042'
    with app.app_context():
        es = ElderSubsidy(
            name='测试老人丁', gender='男', age=91,
            registered_address='示例镇示例村', registered_detail_address='示例镇示例村一组33号',
            standard_amount=100, total_amount=100, subsidy_month='2026-10', issue_status='已发放',
        )
        es.id_card_enc = key_holder.encrypt(idc)
        es.id_card_hash = sha256_hash(idc)
        es.phone_enc = key_holder.encrypt('13800008004')
        es.phone_hash = sha256_hash('13800008004')
        db.session.add(es)

        # 建立一张模拟《高龄津贴增减变动表》减少侧软表
        tbl = DynamicTable(code='test_gaoling_change', name='高龄津贴增减变动表', module_key='civil')
        db.session.add(tbl)
        db.session.flush()
        for idx, (fc, dn, sens) in enumerate([
            ('c_name', '姓名', 'none'),
            ('c_id', '身份证号码', 'identity'),
            ('c_age', '年龄', 'none'),
            ('c_addr', '户籍地址', 'none'),
        ], 1):
            db.session.add(DynamicField(table_id=tbl.id, code=fc, display_name=dn, data_type='text', sensitivity=sens, sort_order=idx))
        rec = DynamicRecord(table_id=tbl.id, data='{}', digest='{}')
        db.session.add(rec)
        db.session.commit()
        es_id, rec_id = es.id, rec.id

    # 搜索高龄补贴物理库
    s_res = client.get('/dynatable/api/elder-subsidy/search?q=测试老人丁').get_json()
    assert s_res['success'] and len(s_res['data']) == 1
    assert s_res['data'][0]['elder_subsidy_id'] == es_id

    # 软表记录一键回填
    af = client.post(f'/dynatable/api/t/test_gaoling_change/record/{rec_id}/autofill',
                     json={'elder_subsidy_id': es_id}).get_json()
    assert af['success'], af
    with app.app_context():
        r_updated = db.session.get(DynamicRecord, rec_id)
        data = json.loads(r_updated.data)
        assert data.get('c_name') == '测试老人丁'
        assert data.get('c_age') == '91'
        assert '示例镇示例村' in data.get('c_addr', '')
