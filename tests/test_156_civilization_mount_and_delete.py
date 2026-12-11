# -*- coding: utf-8 -*-
"""tests/test_156_civilization_mount_and_delete.py — 156 文明实践站挂载漏洞与全模块删除重导端到端回归。"""
import io
import os
import sys

import openpyxl
import pytest
from docx import Document

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _make_team_xlsx():
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = '领导小组'
    ws1.append(['石垭社区新时代文明实践站领导小组花名册'])
    ws1.append(['单位：石垭社区新时代文明实践站'])
    ws1.append(['序号', '姓名', '性别', '年龄', '文化 程度', '身份证号码', '联系电话', '居住地', '整治面貌', '从事行业', '个人特长'])
    ws1.append([1, '林 蛟', '男', 29, '大专', '511324199211164734', '18781796699', '新建街', '党员', '基层干部', '综合服务'])

    ws2 = wb.create_sheet('专家队伍')
    ws2.append(['石垭社区新时代文明实践站专家队伍花名册'])
    ws2.append(['单位：石垭社区新时代文明实践站'])
    ws2.append(['序号', '姓名', '性别', '年龄', '文化 程度', '身份证号码', '联系电话', '居住地', '整治面貌', '从事行业', '个人特长'])
    ws2.append([1, '李珑', '男', 37, '大学', '512927198503061878', '13990751069', '平安街', '党员', '行政干部', '政策宣传'])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_plan_xlsx():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = '公示版'
    ws.append(['时间', '地点', '活动主题及内容', '活动类型'])
    ws.append(['一月：爱心暖心月', None, None, None])
    ws.append(['2026.01', '石垭社区', '安全巡查与关爱帮扶', '培育践行主流价值'])
    ws.append(['二月：和谐新春月', None, None, None])
    ws.append(['2026.02.17', '石垭社区', '闹新春·大拜年文艺演出', '持续深入移风易俗'])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_docx_bytes(text='日兴镇石垭社区新时代文明实践站组织架构'):
    doc = Document()
    doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_smart_route_does_not_misroute_civ_roster_to_activity():
    from utils.softtable_smart_route import detect_smart_route

    parsed_roster = {
        'sheets': [{'tables': [{'headers': ['序号', '姓名', '性别', '年龄', '文化程度', '身份证号码', '联系电话', '居住地']}]}]
    }
    res = detect_smart_route('4、新时代文明实践站花名册.xlsx', parsed_roster)
    assert res.get('builtin_code') != 'civilization_activity'

    parsed_plan = {
        'sheets': [{'tables': [{'headers': ['时间', '地点', '活动主题及内容', '活动类型']}]}]
    }
    res2 = detect_smart_route('2026年文明实践活动计划清单.xlsx', parsed_plan)
    assert res2.get('builtin_code') != 'civilization_activity'


def test_civilization_direct_import_mount_no_extra_tabs_and_delete_all(tmp_path, monkeypatch):
    import config
    from app import create_app
    from models import User, db
    from utils import roster_facade

    from utils.crypto import generate_salt, key_holder
    if not key_holder.is_initialized:
        key_holder.initialize('civ-156-test', salt=generate_salt())
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(config.Config, 'UPLOAD_FOLDER', str(tmp_path / 'uploads'))
    os.makedirs(tmp_path / 'uploads', exist_ok=True)

    app = create_app({'TESTING': True, 'SQLALCHEMY_DATABASE_URI': f'sqlite:///{tmp_path}/t156.db'})
    with app.app_context():
        db.create_all()
        admin = User.query.filter_by(username='admin').first()
        if not admin:
            admin = User(username='admin', role='admin')
            admin.set_password('Admin@123456')
            db.session.add(admin)
            db.session.commit()
        admin_id = admin.id

    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = admin_id
        sess['username'] = 'admin'
        sess['role'] = 'admin'

    # 1) 多 Sheet 实践队伍花名册直导 → 2 支队伍全部落库且不冒顶部动态胶囊
    r = client.post(
        '/civilization/api/teams/import',
        data={'kind': 'team', 'file': (io.BytesIO(_make_team_xlsx()), '4、新时代文明实践站花名册.xlsx')},
        content_type='multipart/form-data',
    )
    assert r.status_code == 200 and r.get_json()['success'] is True
    assert r.get_json()['data']['imported'] == 2

    rows_resp = client.get('/civilization/api/teams/rows').get_json()['data']
    assert rows_resp['team_total'] == 2
    assert [t['name'] for t in rows_resp['team_counts']] == ['领导小组', '专家队伍']
    assert rows_resp['team_members'][0]['name'] == '林蛟'

    with app.app_context():
        tabs = roster_facade.list_dynamic_tabs('civilization')
        assert tabs['items'] == [], f"不应出现顶部杂胶囊：{tabs['items']}"

    # 2) 清空实践队伍花名册
    c_resp = client.post('/civilization/api/teams/clear', json={'kind': 'team'})
    assert c_resp.status_code == 200 and c_resp.get_json()['success'] is True
    assert client.get('/civilization/api/teams/rows').get_json()['data']['team_total'] == 0

    # 3) 年度计划清单直导 + 清空
    p_resp = client.post(
        '/civilization/api/plans/import',
        data={'file': (io.BytesIO(_make_plan_xlsx()), '2026年文明实践活动计划清单.xlsx')},
        content_type='multipart/form-data',
    )
    assert p_resp.status_code == 200 and p_resp.get_json()['success'] is True
    assert client.get('/civilization/api/plans/rows').get_json()['data']['total'] == 2
    assert client.post('/civilization/api/plans/clear').get_json()['success'] is True
    assert client.get('/civilization/api/plans/rows').get_json()['data']['total'] == 0

    # 4) 活动记录手工新增 + 单条删除 + 清空
    s1 = client.post('/civilization/api/activities/save', json={'date': '2026-08-18', 'theme': '第三届集体升学礼', 'place': '体育广场'}).get_json()
    assert s1['success'] is True
    aid = s1['data']['id']
    assert client.get('/civilization/api/activities/rows').get_json()['data']['total'] == 1
    assert client.post(f'/civilization/api/activities/{aid}/delete').get_json()['success'] is True
    assert client.get('/civilization/api/activities/rows').get_json()['data']['total'] == 0

    # 5) Word 公文上传 + 删除
    w_up = client.post(
        '/word-form/api/template/upload',
        data={'module_key': 'civilization', 'category': 'doc', 'file': (io.BytesIO(_make_docx_bytes()), '组织架构.docx')},
        content_type='multipart/form-data',
    ).get_json()
    assert w_up['success'] is True
    tpl_id = w_up['data']['id']
    w_del = client.post(f'/word-form/api/template/{tpl_id}/delete').get_json()
    assert w_del['success'] is True
    assert client.get('/word-form/api/templates?module_key=civilization').get_json()['data'] == []
