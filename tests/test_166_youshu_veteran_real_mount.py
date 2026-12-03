# -*- coding: utf-8 -*-
"""166 优抚对象（12真实列）与退役军人服务（13建档立卡真实列）端到端验收测试。"""
import io
import json
import openpyxl

from models import db, Youshu, Veteran, Resident, ResidentTag, User, Role
from utils.crypto import key_holder, sha256_hash, generate_salt


def _crypto_ready():
    if not key_holder.is_initialized:
        key_holder.initialize('patch166-test', salt=generate_salt())


def _login_admin(client):
    with client.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = 'admin'
        sess['role_id'] = 1


def _login_non_sensitive(app, client):
    with app.app_context():
        role = Role.query.filter_by(name='普通只读测试166').first()
        if not role:
            role = Role(
                name='普通只读测试166',
                permissions=json.dumps({'dibao.view': True, 'veteran.view': True, 'special': {'view_sensitive': False}}),
            )
            db.session.add(role)
            db.session.flush()
        u = User.query.filter_by(username='tester_166_masked').first()
        if not u:
            u = User(username='tester_166_masked', real_name='测试员', role_id=role.id)
            u.set_password('TestPass123!')
            db.session.add(u)
            db.session.commit()
        uid, rid = u.id, role.id
    with client.session_transaction() as sess:
        sess['user_id'] = uid
        sess['username'] = 'tester_166_masked'
        sess['role_id'] = rid


def _make_xlsx(rows, title_row=None):
    wb = openpyxl.Workbook()
    ws = wb.active
    if title_row:
        ws.append([title_row])
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def test_youshu_12_fields_import_r12_bank_cross_badge_export_and_clear(isolated_app_factory):
    """优抚对象：12列真实花名册导入 + 银行账号Fernet加密不落明文 + 列表脱敏 + 跨账徽章 + 导出 + 清空。"""
    app = isolated_app_factory()
    _crypto_ready()
    client = app.test_client()
    _login_admin(client)

    idc = '51010119580312001X'
    bank_no = '6228480010000012345'

    # 预先写入同身份证居民与退役军人档案，验证标签回填 + 跨账「已建档立卡」徽章
    with app.app_context():
        res = Resident(name='测试对象甲', gender='男', nation='汉族', address='示例镇示例村一组')
        res.id_card_enc = key_holder.encrypt(idc)
        res.id_card_hash = sha256_hash(idc)
        db.session.add(res)
        vet = Veteran(name='测试对象甲', gender='男', nation='汉族', serial_no=1)
        vet.id_card_enc = key_holder.encrypt(idc)
        vet.id_card_hash = sha256_hash(idc)
        db.session.add(vet)
        db.session.commit()

    buf = _make_xlsx([
        ['服务事项', '乡镇', '村', '应付年月', '身份证号', '姓名', '人员类别', '申报金额', '发放批次', '银行账号', '发放银行', '联系方式'],
        ['60周岁以上农村籍退役士兵老年生活补助', '示例镇', '示例村', '2026-10', idc, '测试对象甲',
         '60周岁以上农村籍退役士兵', 380, '2026年10月第1批', bank_no, '农村商业银行', '13800001001'],
    ])
    resp = client.post('/youshu/api/import', data={'mode': 'append', 'file': (buf, 'youshu_10.xlsx')},
                       content_type='multipart/form-data').get_json()
    assert resp['success'] and resp['data']['imported'] == 1

    # 数据库 ext_data 中绝不含明文银行账号
    with app.app_context():
        y = Youshu.query.filter_by(id_card_hash=sha256_hash(idc)).first()
        assert y is not None
        assert bank_no not in (y.ext_data or ''), '银行账号严禁明文落库'
        assert 'bank_account_enc' in (y.ext_data or '')
        tag = ResidentTag.query.filter_by(tag_code='优抚对象', status='有效').first()
        assert tag is not None

    # 管理员列表含完整 12 列 + 跨账徽章 + 汇总
    listed = client.get('/youshu/api/list').get_json()['data']
    assert listed['total'] == 1
    row = listed['data'][0]
    assert row['care_category'] == '60周岁以上农村籍退役士兵'
    assert row['bank_account'] == bank_no
    assert row['pay_month'] == '2026-10'
    assert row['pay_bank'] == '农村商业银行'
    assert row['has_veteran'] is True
    assert listed['summary']['filtered_amount'] == 380.0
    assert listed['summary']['linked_veteran_count'] == 1

    # 非敏感权限用户列表脱敏（身份证、手机、银行账号均打码）
    c_mask = app.test_client()
    _login_non_sensitive(app, c_mask)
    m_row = c_mask.get('/youshu/api/list').get_json()['data']['data'][0]
    assert '*' in m_row['id_card'] and m_row['id_card'] != idc
    assert '*' in m_row['bank_account'] and m_row['bank_account'] != bank_no
    assert '*' in m_row['phone']

    # 导出 16 列
    exp = client.get('/youshu/api/export?pay_month=2026-10')
    assert exp.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(exp.data), read_only=True, data_only=True)
    hdrs = [c.value for c in next(wb.active.iter_rows(min_row=1, max_row=1))]
    wb.close()
    assert '银行账号' in hdrs and '发放银行' in hdrs and '应付年月' in hdrs

    # 清空重导
    clr = client.post('/youshu/api/clear').get_json()
    assert clr['success'] and clr['data']['deleted'] == 1
    assert client.get('/youshu/api/list').get_json()['data']['total'] == 0


def test_veteran_13_fields_import_unlock_edit_overwrite_cross_badge_and_clear(isolated_app_factory):
    """退役军人服务：第2行表头13列建档立卡导入 + 身份类别不拒导 + 导入后仅2项必填可编辑 + 跨账优抚徽章 + 清空。"""
    app = isolated_app_factory()
    _crypto_ready()
    client = app.test_client()
    _login_admin(client)

    idc = '510101196507210023'
    with app.app_context():
        y = Youshu(name='测试对象乙', care_category='带病回乡退伍军人', amount=910, status='有效')
        y.id_card_enc = key_holder.encrypt(idc)
        y.id_card_hash = sha256_hash(idc)
        db.session.add(y)
        db.session.commit()

    # 第 1 行为大标题，第 2 行为真实建档立卡 13 列（身份类别不在 7 项退役类别枚举内，不应拒导）
    buf = _make_xlsx([
        ['序号', '姓名', '性别', '民族', '出生日期', '政治面貌', '身份证号', '联系电话',
         '工作情况', '身份类别', '户籍地', '村居', '户籍地详细地址'],
        [1, '测试对象乙', '男', '回族', '1965-07-21', '中共党员', idc, 13800001002.0,
         '务农', '自主就业退役士兵', '示例镇示例村', '二组', '示例镇示例村二组8号'],
    ], title_row='日兴退役军人建档立卡花名册')
    imp = client.post('/veteran/api/import', data={'mode': 'append', 'file': (buf, 'vet_13.xlsx')},
                      content_type='multipart/form-data').get_json()
    assert imp['success'], imp
    assert imp['data']['imported'] == 1

    listed = client.get('/veteran/api/list').get_json()['data']
    assert listed['total'] == 1
    row = listed['data'][0]
    assert row['birth_date'] == '1965-07-21'
    assert row['work_status'] == '务农'
    assert row['identity_category'] == '自主就业退役士兵'
    assert row['grid'] == '二组'
    assert row['has_youshu'] is True
    assert listed['summary']['party_count'] == 1
    assert listed['summary']['linked_youshu_count'] == 1

    # 解除编辑死锁：导入后的建档立卡记录缺少亲属/部队/退伍证号，直接编辑保存必须成功
    vid = row['id']
    edit = client.post('/veteran/api/save', data={
        'id': vid, 'name': '测试对象乙', 'id_card': idc,
        'phone': '13800001002 / 0817-5551234',
        'work_status': '个体经营', 'identity_category': '自主就业退役士兵',
        'grid': '二组',
    }).get_json()
    assert edit['success'], edit
    det = client.get(f'/veteran/api/detail/{vid}').get_json()['data']
    assert det['work_status'] == '个体经营'
    assert '0817-5551234' in det['phone']

    # 导出支持 q 过滤
    exp = client.get('/veteran/api/export?q=测试对象乙')
    assert exp.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(exp.data), read_only=True, data_only=True)
    rows = list(wb.active.iter_rows(values_only=True))
    wb.close()
    assert len(rows) == 2 and '工作情况' in rows[0] and '身份类别' in rows[0]

    # 清空重导
    clr = client.post('/veteran/api/clear').get_json()
    assert clr['success'] and clr['data']['deleted'] == 1
    assert client.get('/veteran/api/list').get_json()['data']['total'] == 0
