# -*- coding: utf-8 -*-
"""tests/test_158_party_militia_election.py — 158 回归：民兵直导组织管理 + 党建计划独立 Word 挂载 + 妇联/残协换届直导与全删除。"""
import io
import os
import sys

import openpyxl
from docx import Document

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _make_militia_xlsx():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(['日兴镇普通民兵花名册'])
    ws.append(['', '', '', '', '', '', '填报时间：2023年5月6日'])
    ws.append(['序号', '姓名', '职务', '身份证号', '政治面貌', '是否为退役军人', '工作单位及职务', '联系电话', '是否为“两委”成员'])
    ws.append(['日兴镇石垭社区普通民兵连'])
    ws.append([1, '林 蛟', '连长', '511324199211164734', '中共党员', '否', '石垭社区党委副书记职务', '18781796699', '是'])
    ws.append([2, '刘桂芳', '政治指导员', '51292719781216088X', '中共党员', '否', '石垭社区副主任职务', '18783928223', '是'])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_fl_committee_xlsx():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(['仪陇县日兴镇石垭社区妇联组织换届情况统计表'])
    ws.append(['填报乡镇（街道）：日兴镇石垭社区'])
    ws.append(['乡镇名称', '村名称', '主任是否为女', '委员', '', '村（社区）妇联班子人员情况'])
    ws.append(['', '', '', '总人数', '女性人数', '姓名', '年龄', '政治面貌', '学历', '联系电话', '从事职业', '在村（社区）妇联职务'])
    ws.append(['日兴镇', '石垭社区', '否', 7, 4, '刘桂芳', 47, '党员', '大专', '18783928223', '社区工作者', '主席'])
    ws.append(['', '', '', '', '', '杨柳', 32, '群众', '大专', '17390803631', '社区工作者', '副主席'])
    ws.append(['说明：从事职业一栏填写本人当前职业'])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_cx_review_xlsx():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(['日兴镇石垭社区残疾人协会代表大会代表综合考察报告'])
    ws.append(['为规范做好村（社区）残疾人协会换届选举工作'])
    ws.append(['序号', '姓名', '性别', '民族', '身份证号码', '考察情况', '备注'])
    ws.append([1, '邓冰', '男', '汉族', '511324199203264639', '严守纪律规矩，自觉做到依法行事。', '残疾人'])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_docx(text):
    doc = Document()
    doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_militia_org_import_party_word_and_election_ext_e2e(tmp_path, monkeypatch):
    import config
    from app import create_app
    from models import OrganizationMember, User, db
    from utils import roster_facade
    from utils.crypto import generate_salt, key_holder

    if not key_holder.is_initialized:
        key_holder.initialize('p158-test', salt=generate_salt())
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(config.Config, 'UPLOAD_FOLDER', str(tmp_path / 'uploads'))
    os.makedirs(tmp_path / 'uploads', exist_ok=True)

    app = create_app({'TESTING': True, 'SQLALCHEMY_DATABASE_URI': f'sqlite:///{tmp_path}/t158.db'})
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

    # 1) 组织管理：民兵花名册站内直导（自动归入「普通民兵」+ extra_info + R12 加密）+ 清空重导
    r_mb = client.post(
        '/organization/api/import-militia',
        data={'org_type': '普通民兵', 'file': (io.BytesIO(_make_militia_xlsx()), '7.2、普通民兵.xlsx')},
        content_type='multipart/form-data',
    ).get_json()
    assert r_mb['success'] is True and r_mb['data']['total'] == 2

    lst = client.get('/organization/api/list?org_type=普通民兵').get_json()
    assert lst['success'] is True and lst['total'] == 2
    assert '普通民兵' in lst['org_types']
    lin = next(x for x in lst['data'] if x['name'] == '林蛟')
    assert lin['position'] == '连长'
    assert lin['extra_info'].get('是否为“两委”成员') == '是'

    clr = client.post('/organization/api/clear-by-type', json={'org_type': '普通民兵'}).get_json()
    assert clr['success'] is True and clr['data']['deleted'] == 2

    # 2) 党务活动：党建工作计划独立挂载 Word 引擎（module_key=party）+ 删除
    w_p = client.post(
        '/word-form/api/template/upload',
        data={'module_key': 'party', 'category': 'plan', 'file': (io.BytesIO(_make_docx('2026年党建工作计划')), '党建计划.docx')},
        content_type='multipart/form-data',
    ).get_json()
    assert w_p['success'] is True
    p_tpl_id = w_p['data']['id']
    assert len(client.get('/word-form/api/templates?module_key=party').get_json()['data']) == 1
    assert client.post(f'/word-form/api/template/{p_tpl_id}/delete').get_json()['success'] is True

    # 3) 选举管理：14 号双层合并表头妇联班子 + 7.3 残协考察直导（零顶部杂胶囊）+ 单删 + 清空
    r_fl = client.post(
        '/election/api/ext-rosters/import',
        data={'kind': 'fl_committee', 'file': (io.BytesIO(_make_fl_committee_xlsx()), '14、妇联换届统计表.xlsx')},
        content_type='multipart/form-data',
    ).get_json()
    assert r_fl['success'] is True and r_fl['data']['imported'] == 2

    r_cx = client.post(
        '/election/api/ext-rosters/import',
        data={'kind': 'cx_review', 'file': (io.BytesIO(_make_cx_review_xlsx()), '残协代表考察报告.xlsx')},
        content_type='multipart/form-data',
    ).get_json()
    assert r_cx['success'] is True and r_cx['data']['imported'] == 1

    ext_cx = client.get('/election/api/ext-rosters?kind=cx_review').get_json()['data']
    assert ext_cx['counts']['fl_committee'] == 2
    assert ext_cx['counts']['cx_review'] == 1
    assert ext_cx['rows'][0]['姓名'] == '邓冰'

    with app.app_context():
        assert roster_facade.list_dynamic_tabs('election')['items'] == []

    rid = ext_cx['rows'][0]['id']
    assert client.post(f'/election/api/ext-rosters/cx_review/{rid}/delete').get_json()['success'] is True
    assert client.post('/election/api/ext-rosters/clear', json={'kind': 'fl_committee'}).get_json()['success'] is True
