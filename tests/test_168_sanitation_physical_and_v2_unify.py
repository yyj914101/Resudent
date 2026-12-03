# -*- coding: utf-8 -*-
"""168 环卫双物理表（清洁工花名册+垃圾桶点位）+ 旧V1软表404懒自愈根治验收测试。"""
import io
import json
import openpyxl

from models import db, SanitationCleaner, SanitationBin, User, Role
from utils.crypto import key_holder, generate_salt
from utils.metrics import MetricsEngine
from utils.softtable_smart_route import detect_smart_route


def _crypto_ready():
    if not key_holder.is_initialized:
        key_holder.initialize('patch168-test', salt=generate_salt())


def _login_admin(client):
    with client.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = 'admin'
        sess['role_id'] = 1


def _login_non_sensitive(app, client):
    with app.app_context():
        role = Role.query.filter_by(name='环卫只读测试168').first()
        if not role:
            role = Role(
                name='环卫只读测试168',
                permissions=json.dumps({'sanitation.view': True, 'special': {'view_sensitive': False}}),
            )
            db.session.add(role)
            db.session.flush()
        u = User.query.filter_by(username='tester_168_masked').first()
        if not u:
            u = User(username='tester_168_masked', real_name='测试员', role_id=role.id)
            u.set_password('TestPass123!')
            db.session.add(u)
            db.session.commit()
        uid, rid = u.id, role.id
    with client.session_transaction() as sess:
        sess['user_id'] = uid
        sess['username'] = 'tester_168_masked'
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


def test_sanitation_legacy_roster_routes_never_404_on_fresh_db(isolated_app_factory):
    """新库未跑 m031 或清库后，访问三个环卫旧软表路径均自动自愈返回 200（彻底消灭 404）。"""
    app = isolated_app_factory()
    client = app.test_client()
    _login_admin(client)
    for code in ('sanitation_team', 'sanitation_site', 'sanitation_cleanup'):
        resp = client.get(f'/sanitation/roster/{code}/')
        assert resp.status_code == 200, f'/sanitation/roster/{code}/ 仍返回 {resp.status_code}'


def test_sanitation_cleaners_and_bins_import_r12_metrics_and_clear(isolated_app_factory):
    """清洁工8列（第2行表头）+ 垃圾桶点位6列导入、R12加密脱敏、M-01/M-02同源联动与清空重导。"""
    app = isolated_app_factory()
    _crypto_ready()
    client = app.test_client()
    _login_admin(client)

    idc = '511321196804120011'
    buf_cl = _make_xlsx([
        ['序号', '路段保洁人', '身份证号码', '联系电话', '路段', '工资标准', '路段负责人'],
        [1, '测试保洁员甲', idc, 13800009001.0, '示例镇主街东段', 1200, '测试负责人一'],
        [2, '测试保洁员乙', '511321197109250023', 13800009002.0, '示例村一组环线', 1000, '测试负责人一'],
    ], title_row='清洁工花名册及路段')
    r_cl = client.post('/sanitation/api/cleaners/import', data={'mode': 'append', 'file': (buf_cl, 'cleaners.xlsx')},
                       content_type='multipart/form-data').get_json()
    assert r_cl['success'] and r_cl['data']['imported'] == 2

    buf_bn = _make_xlsx([
        ['序号', '居民小组', '清理责任人', '负责街段垃圾箱及个数', '电话'],
        [1, '一组', '测试责任人甲', '主街东段 6个垃圾箱', 13900009101.0],
        [2, '二组', '测试责任人乙', '村委会广场 4个', 13900009102.0],
    ])
    r_bn = client.post('/sanitation/api/bins/import', data={'mode': 'append', 'file': (buf_bn, 'bins.xlsx')},
                       content_type='multipart/form-data').get_json()
    assert r_bn['success'] and r_bn['data']['imported'] == 2

    # MetricsEngine M-01 / M-02 与 /sanitation/api/stats 同步出数
    st = client.get('/sanitation/api/stats').get_json()['data']
    assert st['headcount']['data']['sum'] == 2
    assert st['site_count']['data']['total'] == 2
    assert st['salary_total'] == 2200.0
    assert st['bins_total'] == 10

    # 无敏感权限角色查看列表自动打码
    c_mask = app.test_client()
    _login_non_sensitive(app, c_mask)
    cl_row = c_mask.get('/sanitation/api/cleaners/list').get_json()['data']['data'][0]
    assert '*' in cl_row['id_card'] and '*' in cl_row['phone']
    bn_row = c_mask.get('/sanitation/api/bins/list').get_json()['data']['data'][0]
    assert '*' in bn_row['phone']

    # 清空重导
    assert client.post('/sanitation/api/cleaners/clear').get_json()['data']['deleted'] == 2
    assert client.post('/sanitation/api/bins/clear').get_json()['data']['deleted'] == 2


def test_smart_route_sanitation_real_files():
    """智能路由精准识别《清洁工花名册及路段》与《垃圾桶点位以及负责人》至 /sanitation/。"""
    r1 = detect_smart_route('清洁工花名册及路段.xlsx', {'workbook_group': '', 'sheets': []})
    assert r1['target_code'] == 'sanitation_team' and r1['target_url'] == '/sanitation/'

    r2 = detect_smart_route('垃圾桶点位以及负责人.xlsx', {'workbook_group': '', 'sheets': []})
    assert r2['target_code'] == 'sanitation_site' and r2['target_url'] == '/sanitation/'
