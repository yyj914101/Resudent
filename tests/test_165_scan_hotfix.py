# -*- coding: utf-8 -*-
"""165 扫描热修回归测试：覆盖 scan_child_rows、chr(64+)、优抚/退役军人 Bug 与脱敏。"""
import io
import os
import sys
import subprocess
import openpyxl
import pytest

from models import db, User, Role, Resident, Veteran, Youshu
from utils.crypto import key_holder, sha256_hash

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _crypto_ready():
    from utils.crypto import generate_salt
    if not key_holder.is_initialized:
        key_holder.initialize('scan-hotfix-test', salt=generate_salt())


def _login_admin(client):
    with client.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = 'admin'
        sess['role_id'] = 1


def _login_non_sensitive(app, client):
    with app.app_context():
        role = Role.query.filter_by(name='普通只读测试角色').first()
        if not role:
            role = Role(name='普通只读测试角色', permissions='{"dibao.view": true, "veteran.view": true, "special": {"view_sensitive": false}}')
            db.session.add(role)
            db.session.flush()
        u = User.query.filter_by(username='tester_masked').first()
        if not u:
            u = User(username='tester_masked', real_name='测试员', role_id=role.id)
            u.set_password('TestPass123!')
            db.session.add(u)
            db.session.commit()
        uid, rid = u.id, role.id
    with client.session_transaction() as sess:
        sess['user_id'] = uid
        sess['username'] = 'tester_masked'
        sess['role_id'] = rid


def test_scan_child_rows_passes():
    """routes/care.py api_target_clear 补挂 @child_rows_guard 后门禁全绿。"""
    p = subprocess.run(
        [sys.executable, os.path.join(ROOT, 'scripts', 'checks', 'scan_child_rows.py')],
        capture_output=True, text=True, cwd=ROOT,
    )
    assert p.returncode == 0, p.stdout + p.stderr


def test_no_chr64_column_overflow_in_routes_and_utils():
    """routes/ 与 utils/ 不再残留 chr(64+col) 26列越界写法。"""
    code_hits = []
    for folder in ('routes', 'utils'):
        for base, _dirs, files in os.walk(os.path.join(ROOT, folder)):
            for name in files:
                if not name.endswith('.py'):
                    continue
                path = os.path.join(base, name)
                with open(path, encoding='utf-8') as fh:
                    for lineno, line in enumerate(fh, 1):
                        if 'chr(64' in line and not line.lstrip().startswith('#'):
                            code_hits.append('%s:%d:%s' % (path, lineno, line.rstrip()))
    assert code_hits == [], f'仍残留 chr(64 代码写法:\n' + '\n'.join(code_hits)


def test_template_over_26_columns_no_crash(isolated_app_factory):
    """utils.helpers.import_excel_template_year 超过 26 列不崩溃。"""
    app = isolated_app_factory()
    from utils.helpers import import_excel_template_year
    fields = [{'label': f'测试列{i}', 'key': f'c{i}', 'dict': None} for i in range(1, 32)]
    with app.test_request_context('/'):
        resp = import_excel_template_year(fields, 'over26.xlsx')
        assert resp.status_code == 200


def test_youshu_masking_and_dup_check(isolated_app_factory):
    """优抚对象：无 view_sensitive 列表脱敏 + 新增防重 + 前端导入刷新函数名正确。"""
    app = isolated_app_factory()
    _crypto_ready()
    client = app.test_client()
    _login_admin(client)

    idc = '110101197001011234'
    r1 = client.post('/youshu/api/save', data={
        'name': '测试对象甲', 'id_card': idc, 'phone': '13800001111',
        'care_category': '因残退役', 'amount': '500',
    }).get_json()
    assert r1['success'], r1

    # 同身份证新增应被拦截
    r_dup = client.post('/youshu/api/save', data={
        'name': '测试对象甲重复', 'id_card': idc, 'phone': '13800001111',
        'care_category': '因残退役', 'amount': '500',
    }).get_json()
    assert not r_dup['success'] and '存在' in r_dup['msg']

    # 普通无敏感权限用户看列表必须脱敏
    c2 = app.test_client()
    _login_non_sensitive(app, c2)
    rows = c2.get('/youshu/api/list').get_json()['data']['data']
    assert len(rows) == 1
    assert '*' in rows[0]['id_card'] and rows[0]['id_card'] != idc
    assert '*' in rows[0]['phone'] and rows[0]['phone'] != '13800001111'

    # 模板导入回调应为 loadList 而非不存在的 loadData
    tpl = open(os.path.join(ROOT, 'templates', 'youshu', 'list.html'), encoding='utf-8').read()
    assert 'loadList(1)' in tpl and 'loadData(1)' not in tpl


def test_veteran_id_validation_export_q_import_savepoint_and_overwrite(isolated_app_factory):
    """退役军人：身份证校验修复 + 导出支持 q + 导入 savepoint 防整批回滚 + 覆盖非空保护 + lookup 脱敏。"""
    app = isolated_app_factory()
    _crypto_ready()
    client = app.test_client()
    _login_admin(client)

    base_payload = {
        'name': '测试对象乙',
        'id_card': 'ABCDEFGHIJKLMNOPQ1',  # 旧逻辑 and 会放行
        'gender': '男', 'nation': '汉族', 'politics_status': '群众',
        'registered_residence': '测试村1组', 'home_address': '测试村1组1号',
        'phone': '13800002222', 'relative_name': '测试亲属', 'relative_phone': '13800003333',
        'enlist_date': '2010-09', 'discharge_date': '2012-09',
        'service_unit': '某部', 'service_branch': '陆军', 'service_rank': '上等兵',
        'discharge_cert_no': 'TW001',
    }
    bad1 = client.post('/veteran/api/save', data=base_payload).get_json()
    assert not bad1['success']

    bad2 = client.post('/veteran/api/save', data={**base_payload, 'id_card': '11010119900101123Z'}).get_json()
    assert not bad2['success']

    ok1 = client.post('/veteran/api/save', data={**base_payload, 'id_card': '110101199001011234'}).get_json()
    assert ok1['success'], ok1
    ok2 = client.post('/veteran/api/save', data={
        **base_payload, 'name': '测试对象丙', 'id_card': '110101199202022345',
    }).get_json()
    assert ok2['success'], ok2

    # 导出应尊重 q 过滤，仅导出匹配行
    exp = client.get('/veteran/api/export?q=测试对象乙')
    assert exp.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(exp.data), read_only=True, data_only=True)
    rows = list(wb.active.iter_rows(values_only=True))
    wb.close()
    assert len(rows) == 2  # 表头 + 1 行
    assert rows[1][1] == '测试对象乙'

    # 覆盖导入仅含部分列：不能清空已有的亲属姓名与退伍证件编号
    wb_imp = openpyxl.Workbook()
    ws = wb_imp.active
    ws.append(['姓名', '身份证号', '联系电话', '所在组'])
    ws.append(['测试对象乙', '110101199001011234', 13900009999.0, '测试二组'])
    ws.append(['测试对象丁', '110101199303033456', 13900008888.0, '测试三组'])
    buf = io.BytesIO()
    wb_imp.save(buf)
    buf.seek(0)
    imp_res = client.post('/veteran/api/import', data={
        'mode': 'overwrite',
        'file': (buf, 'vet_sparse.xlsx'),
    }, content_type='multipart/form-data').get_json()
    assert imp_res['success'], imp_res
    assert imp_res['data']['updated'] == 1 and imp_res['data']['imported'] == 1

    with app.app_context():
        v = Veteran.query.filter_by(id_card_hash=sha256_hash('110101199001011234')).first()
        assert v.relative_name == '测试亲属'
        assert v.discharge_cert_no == 'TW001'
        assert v.grid == '测试二组'
        assert key_holder.decrypt(v.phone_enc) == '13900009999'

    # lookup 对无 view_sensitive 角色脱敏
    with app.app_context():
        res_obj = Resident(name='测试居民戊', gender='男', nation='汉族', address='测试地址')
        res_obj.id_card_enc = key_holder.encrypt('110101198808088888')
        res_obj.id_card_hash = sha256_hash('110101198808088888')
        res_obj.phone_enc = key_holder.encrypt('13700007777')
        res_obj.phone_hash = sha256_hash('13700007777')
        db.session.add(res_obj)
        db.session.commit()
    c2 = app.test_client()
    _login_non_sensitive(app, c2)
    lk = c2.get('/veteran/api/lookup?name=测试居民戊').get_json()['data']
    assert len(lk) == 1
    assert '*' in lk[0]['id_card'] and '*' in lk[0]['phone']


def test_smart_route_veteran_and_youshu():
    """智能路由识别退役军人建档立卡至 /veteran/，不误抢优抚对象。"""
    from utils.softtable_smart_route import detect_smart_route
    r_vet = detect_smart_route('日兴退役军人建档立卡花名册.xlsx', {'workbook_group': '', 'sheets': []})
    assert r_vet['kind'] == 'physical_table' and r_vet['target_key'] == 'veteran'

    r_ys = detect_smart_route('日兴10月优抚对象花名册.xlsx', {'workbook_group': '', 'sheets': []})
    assert r_ys['kind'] == 'physical_table' and r_ys['target_key'] == 'youshu'
