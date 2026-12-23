# -*- coding: utf-8 -*-
"""tests/test_176_party_members_extended.py — 176 党员物理表 6 列扩展与 24 列生产导入/查询回归单测（纯 Mock）。"""
import io
import os
import sys
from datetime import date

import openpyxl
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _make_valid_id(area='510104', birth='19740512', seq='101'):
    body = f'{area}{birth}{seq}'
    weights = [7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2]
    check = '10X98765432'
    return body + check[sum(int(c) * w for c, w in zip(body, weights)) % 11]


@pytest.fixture
def client(tmp_path, monkeypatch):
    import config
    db_path = str(tmp_path / 'shucun.db')
    for k, v in {
        'SHUCUN_DB_PATH': db_path,
        'SHUCUN_TEMP_DIR': str(tmp_path / 'temp'),
        'SHUCUN_UPLOAD_DIR': str(tmp_path / 'uploads'),
        'SHUCUN_BACKUP_DIR': str(tmp_path / 'backups'),
        'SHUCUN_DATA_DIR': str(tmp_path / 'data'),
        'SHUCUN_LAN_AUTHORIZED': '1',
    }.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(config, 'DB_PATH', db_path)
    monkeypatch.setattr(
        config.Config,
        'SQLALCHEMY_DATABASE_URI',
        f'sqlite:///{db_path}?check_same_thread=False',
    )
    from app import create_app
    from utils.crypto import key_holder

    app = create_app()
    app.config['TESTING'] = True
    if not key_holder.is_initialized:
        key_holder.initialize('test-passphrase-176', iterations=1000)

    c = app.test_client()
    with c.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = 'admin'
    c.application = app
    return c


def test_24_col_production_import_and_filters(client):
    from models import PartyMember

    headers = [
        '序号', '姓名', '性别', '民族', '身份证号', '年龄', '学历', '家庭地址', '联系电话',
        '入党时间', '转正时间', '党龄', '所在支部', '党员身份', '党员流动状态', '党员在职状态',
        '党员在册状态', '流入地', '流动原因', '流出时间', '是否纳入流入地党组织管理',
        '党费缴纳情况', '人员类别', '备注',
    ]
    id1 = _make_valid_id(birth='19740512', seq='101')
    id2 = _make_valid_id(birth='19560720', seq='201')
    id3 = _make_valid_id(birth='19901102', seq='302')

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    # 1. 在家在职党员（无出生日期列，测试身份证自动派生）
    ws.append([
        1, '测试党员甲', '男', '汉族', id1, 52, '大专', '测试街道农贸路7号', '13800001001',
        '1995-09-16', '1996-09-16', 30, '第一党支部', '正式党员', '在家', '在职',
        '在册', '', '', '', '', '按期缴纳', '正式党员 · 在家 · 在职', '测试备注1',
    ])
    # 2. 流动退休党员（流出时间='2011年'，未纳入流入地管理='否'）
    ws.append([
        2, '测试党员丙', '', '汉族', id2, 70, '初中', '测试街道南路18号', '13800001003',
        '1992-06-07', '1993-06-07', 33, '第一党支部', '正式党员', '流动', '退休',
        '在册', '测试外市高新区示范路88号', '务工', '2011年', '否',
        '', '正式党员 · 流动 · 退休', '长期外出务工',
    ])
    # 3. 仅填写 4 个独立状态列（人员类别为空），验证 4 独立列优先
    ws.append([
        3, '测试党员戊', '', '汉族', id3, 36, '本科', '测试街道西街12号', '13800001005',
        '2018-07-01', '2019-07-01', 8, '第二党支部', '正式党员', '流动', '在职',
        '在册', '测试省会示范区9号', '务工', '2023年', '是',
        '流入地代缴', '', '',
    ])

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    resp = client.post(
        '/party/api/import',
        data={'file': (buf, 'mock_party_24cols.xlsx'), 'mode': 'append'},
        content_type='multipart/form-data',
    )
    assert resp.status_code == 200
    body = resp.get_json()
    assert body['success'] is True, body

    with client.application.app_context():
        m1 = PartyMember.query.filter_by(name='测试党员甲').first()
        m2 = PartyMember.query.filter_by(name='测试党员丙').first()
        m3 = PartyMember.query.filter_by(name='测试党员戊').first()

        # 身份证自动派生 birth_date & gender
        assert m1.birth_date == date(1974, 5, 12)
        assert m2.birth_date == date(1956, 7, 20)
        assert m2.gender == '男'
        assert m3.birth_date == date(1990, 11, 2)
        assert m3.gender == '女'

        # 6 个新增物理列精确落库
        assert m2.outflow_destination == '测试外市高新区示范路88号'
        assert m2.mobility_reason == '务工'
        assert m2.outflow_date == '2011年'
        assert m2.managed_by_inflow_org == '否'
        assert m2.remark == '长期外出务工'
        assert m1.fee_note == '按期缴纳'
        assert m3.outflow_date == '2023年'
        assert m3.managed_by_inflow_org == '是'
        assert m3.fee_note == '流入地代缴'

    # 校验 /party/api/summary 新增口径
    s = client.get('/party/api/summary').get_json()['data']
    assert s['on_roll'] == 3
    assert s['home'] == 1
    assert s['floating'] == 2
    assert s['unmanaged_floating'] == 1
    assert s['employed'] == 2
    assert s['retired'] == 1

    # 校验 /party/api/list 多维筛选 + 关键词匹配流入地
    r_float = client.get('/party/api/list?member_mobility=流动&managed_by_inflow_org=否').get_json()
    assert r_float['data']['total'] == 1
    assert r_float['data']['data'][0]['name'] == '测试党员丙'
    assert r_float['data']['data'][0]['outflow_date'] == '2011年'

    r_kw = client.get('/party/api/list?keyword=高新区示范路').get_json()
    assert r_kw['data']['total'] == 1
    assert r_kw['data']['data'][0]['name'] == '测试党员丙'

    # 校验 /party/api/export 含全部 6 个新字段表头
    exp_resp = client.get('/party/api/export')
    assert exp_resp.status_code == 200
    exp_wb = openpyxl.load_workbook(io.BytesIO(exp_resp.data))
    exp_headers = [c.value for c in exp_wb.active[1]]
    for col_name in ('流入地', '流动原因', '流出时间', '是否纳入流入地党组织管理', '党费缴纳情况', '备注'):
        assert col_name in exp_headers, f'导出表头缺 {col_name}'


def test_save_and_detail_roundtrip_extended_fields(client):
    ic = _make_valid_id(birth='19820310', seq='401')
    resp = client.post('/party/api/save', data={
        'name': '测试手工录入',
        'id_card': ic,
        'phone': '13800009999',
        'branch': '第三党支部',
        'member_identity': '正式党员',
        'member_mobility': '流动',
        'employment_status': '在职',
        'party_status': '在册',
        'outflow_destination': '测试新区创业园A座',
        'mobility_reason': '经商',
        'outflow_date': '2024年',
        'managed_by_inflow_org': '否',
        'fee_note': '季度转账',
        'remark': '手工补录验证',
    })
    body = resp.get_json()
    assert body['success'] is True, body
    pid = body['data']['id']

    dt = client.get(f'/party/api/detail/{pid}').get_json()['data']
    assert dt['birth_date'] == '1982-03-10'
    assert dt['gender'] == '男'
    assert dt['outflow_destination'] == '测试新区创业园A座'
    assert dt['mobility_reason'] == '经商'
    assert dt['outflow_date'] == '2024年'
    assert dt['managed_by_inflow_org'] == '否'
    assert dt['fee_note'] == '季度转账'
    assert dt['remark'] == '手工补录验证'
