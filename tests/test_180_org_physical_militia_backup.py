# -*- coding: utf-8 -*-
"""tests/test_180_org_physical_militia_backup.py — 180 回归：三委物理表多 Sheet 直导 + 民兵独立胶囊 + d2详情页 + 五.1 备份口径。"""
import io
import json
import os
import sys
import openpyxl

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _make_three_committee_xlsx():
    wb = openpyxl.Workbook()
    # 1. 党委成员花名册 (A组，无序号，有入党时间/职位/分工)
    ws1 = wb.active
    ws1.title = '党委成员花名册'
    ws1.append(['石垭社区党委成员花名册'])
    ws1.append(['姓名', '性别', '年龄', '文化', '入党时间', '身份证号码', '职位', '电话号码', '备注', '分工'])
    ws1.append(['张书记', '男', 46, '大专', '2006.07', '511324197805180011', '党委书记', '13881728001', '', '主持全面工作'])
    # 2. 居委成员花名册 (A组，有序号，无入党时间，有职位/分工)
    ws2 = wb.create_sheet('居委成员花名册')
    ws2.append(['序号', '姓名', '性别', '年龄', '文化', '身份证号码', '职位', '电话号码', '备注', '分工'])
    ws2.append([1, '刘副主任', '女', 48, '大专', '51292719781216088X', '居委副主任', '18783928223', '', '民政、医保'])
    # 3. 居务监督委员会 (B组，有所在小组/政治面貌/职务)
    ws3 = wb.create_sheet('石垭社区居务监督委员会成员花名册')
    ws3.append(['序号', '姓名', '所在小组', '性别', '年龄', '身份证号码', '文化程度', '政治面貌', '联系电话', '备注', '职务'])
    ws3.append([1, '王监委', '2组', '男', 55, '511324197101010033', '高中', '中共党员', '13981723003', '', '主任'])
    # 4. 居民小组长 (B组)
    ws4 = wb.create_sheet('居民小组长花名册')
    ws4.append(['序号', '姓名', '所在小组', '性别', '年龄', '身份证号码', '文化程度', '政治面貌', '联系电话', '备注'])
    ws4.append([1, '赵组长', '3组', '男', 52, '511324197402020044', '初中', '群众', '13781724004', ''])
    # 5. 居民代表 (B组)
    ws5 = wb.create_sheet('居民代表花名册')
    ws5.append(['序号', '姓名', '所在小组', '性别', '年龄', '身份证号码', '文化程度', '政治面貌', '联系电话', '备注'])
    ws5.append([1, '孙代表', '1组', '女', 49, '511324197703030055', '高中', '群众', '13681725005', '热心公益'])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_180_org_physical_militia_and_backup_policy(tmp_path, monkeypatch):
    import config
    from app import create_app
    from models import OrganizationMember, User, db
    from utils.crypto import generate_salt, key_holder

    if not key_holder.is_initialized:
        key_holder.initialize('p180-test', salt=generate_salt())
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(config.Config, 'UPLOAD_FOLDER', str(tmp_path / 'uploads'))
    monkeypatch.setattr(config.Config, 'BACKUP_FOLDER', str(tmp_path / 'backups'))
    os.makedirs(tmp_path / 'uploads', exist_ok=True)
    os.makedirs(tmp_path / 'backups', exist_ok=True)

    monkeypatch.setattr(config.Config, 'SQLALCHEMY_DATABASE_URI', f'sqlite:///{tmp_path / "t180.db"}')
    app = create_app(skip_startup_hooks=True)
    app.config['TESTING'] = True
    with app.app_context():
        u = User.query.filter_by(username='admin').first()
        if not u:
            u = User(username='admin', real_name='管理员', role='admin')
            u.set_password('Admin1234!')
            db.session.add(u)
            db.session.commit()
        uid = u.id

    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = uid
        sess['username'] = 'admin'
        sess['role'] = 'admin'

    # 1) 页面渲染检查：组织架构去软表按钮 + d2 详情页 + 民兵独立胶囊
    r_org = client.get('/organization/')
    assert r_org.status_code == 200
    org_html = r_org.get_data(as_text=True)
    assert '批量导入三委花名册' in org_html
    assert 'd2BtnToggleMask' in org_html
    assert 'd2BtnPrev' in org_html
    assert '民兵管理' in org_html
    assert '从花名册同步' not in org_html
    assert '软表套打工作台' not in org_html

    r_mil = client.get('/organization/militia')
    assert r_mil.status_code == 200
    mil_html = r_mil.get_data(as_text=True)
    assert '普通民兵独立物理台账' in mil_html
    assert 'militiaDetailModal' in mil_html

    # 2) 多 Sheet 预解析与直导物理表
    xlsx_bytes = _make_three_committee_xlsx()
    r_sh = client.post(
        '/organization/api/import-roster/sheets',
        data={'file': (io.BytesIO(xlsx_bytes), '1、社区三委、小组长、居民代表成员花名册.xlsx')},
        content_type='multipart/form-data',
    ).get_json()
    assert r_sh['success'] is True
    assert len(r_sh['data']['sheets']) == 5
    assert r_sh['data']['sheets'][0]['org_type'] == '党委成员'
    assert r_sh['data']['sheets'][0]['group'] == 'A组'
    assert r_sh['data']['sheets'][2]['org_type'] == '居务监督委员会'
    assert r_sh['data']['sheets'][2]['group'] == 'B组'

    r_imp = client.post(
        '/organization/api/import-roster',
        data={
            'file': (io.BytesIO(xlsx_bytes), '1、社区三委、小组长、居民代表成员花名册.xlsx'),
            'sheet_names': json.dumps([s['sheet_name'] for s in r_sh['data']['sheets']], ensure_ascii=False),
        },
        content_type='multipart/form-data',
    ).get_json()
    assert r_imp['success'] is True
    assert r_imp['data']['inserted'] == 5, f'r_imp={r_imp} r_sh={r_sh}'
    assert r_imp['data']['counts']['ALL'] == 5

    # 3) 新增 1 名普通民兵，验证 scope=org 与 scope=militia 完全隔离
    r_add_m = client.post('/organization/api/save', data={
        'org_type': '普通民兵', 'serial_no': '1', 'name': '林连长',
        'position': '连长', 'politics_status': '中共党员',
        'id_card': '511324199211164734', 'phone': '18781796699',
        'is_veteran': '否', 'work_unit': '石垭社区党委副书记', 'is_two_committee': '是',
        'is_current': '1',
    }).get_json()
    assert r_add_m['success'] is True

    org_lst = client.get('/organization/api/list?scope=org').get_json()
    assert org_lst['total'] == 5
    assert all(x['org_type'] != '普通民兵' for x in org_lst['data'])
    party_item = next(x for x in org_lst['data'] if x['name'] == '张书记')
    assert party_item['join_party_date'] == '2006.07'
    assert party_item['division'] == '主持全面工作'
    assert party_item['id_card'] == '511324197805180011'

    mil_lst = client.get('/organization/api/list?scope=militia').get_json()
    assert mil_lst['total'] == 1
    assert mil_lst['data'][0]['name'] == '林连长'
    assert mil_lst['data'][0]['extra_info']['工作单位及职务'] == '石垭社区党委副书记'

    # 清空 __ORG_ALL__ 严禁影响民兵
    r_clr = client.post('/organization/api/clear-by-type', json={'org_type': '__ORG_ALL__'}).get_json()
    assert r_clr['success'] is True
    assert r_clr['data']['deleted'] == 5
    assert client.get('/organization/api/list?scope=militia').get_json()['total'] == 1

    # 4) 五.1 数据库安全：.wbak 统一口径说明 + 拒绝旧版 .db 上传恢复
    r_bk_page = client.get('/backup/')
    assert r_bk_page.status_code == 200
    bk_html = r_bk_page.get_data(as_text=True)
    assert '.wbak 加密备份包' in bk_html
    assert '备份格式' in bk_html

    r_db_rej = client.post(
        '/backup/api/restore-upload',
        data={'file': (io.BytesIO(b'SQLite format 3\x00'), 'legacy.db')},
        content_type='multipart/form-data',
    ).get_json()
    assert r_db_rej['success'] is False
    assert '.wbak' in r_db_rej['msg']
