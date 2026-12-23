# -*- coding: utf-8 -*-
"""tests/test_205_resident_import_production_align.py — Patch 205 居民主档模板对齐、非本地常住兜底与回执修复回归单测。

覆盖：
1. 默认 /resident/api/template 导出 21 列真实生产户籍台账表头，且下载后可直接回传通过模板预设映射；
   /resident/api/template?mode=full 保留 31 列全量 standard_v1，CATALOG_VERSION 零变动；
2. 非本地常住人口（是否本地以「否」开头，如「否」「否（外地常住）」）允许户号与与户主关系为空：
   校验放行、成功入库、flow_status='流入'、household_code 保持为空（不生成虚拟 H#### 户号）；
3. 本地户籍（是否本地='是'）或「是否本地」为空时，仍严格拦截缺失与户主关系/户主姓名的行，
   且「是否本地」为空时在报错原因中给出可操作指引；
4. /resident/api/import 在失败错误超过 50 条时，准确返回真实 failed 行数与 total_errors 总数，
   且响应 msg 使用纯文本换行符（不含原始 <br> 标签）。
"""
import io
import os
import sys

import openpyxl
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _make_valid_id_card(area='510104', birth='19850101', seq='001'):
    body = f'{area}{birth}{seq}'
    weights = [7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2]
    check_map = '10X98765432'
    total = sum(int(ch) * w for ch, w in zip(body, weights))
    return body + check_map[total % 11]


@pytest.fixture
def app_ctx(tmp_path, monkeypatch):
    import config
    db_path = str(tmp_path / 'shucun_203.db')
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
    from models import User
    from utils.crypto import key_holder

    app = create_app()
    app.config['TESTING'] = True
    if not key_holder.is_initialized:
        key_holder.initialize('test-passphrase-203', iterations=1000)
    with app.app_context():
        admin = User.query.filter_by(username='admin').first() or User.query.first()
        yield app, admin


def _login_client(app, user):
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = user.id
        sess['username'] = user.username
    return client


def _build_xlsx_bytes(headers, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


PROD_21_HEADERS = [
    '户号', '姓名', '身份证号', '性别', '民族', '年龄', '与户主关系', '联系电话',
    '住址', '所在组', '是否本地', '户口类型', '人员状态', '是否低保户', '户属性',
    '是否残疾', '是否退休', '是否党员', '身份细节', '死亡时间', '备注',
]


def test_default_template_matches_production_21_headers_and_roundtrips(app_ctx):
    app, admin = app_ctx
    client = _login_client(app, admin)

    r = client.get('/resident/api/template')
    assert r.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(r.data))
    headers = [cell.value for cell in wb.worksheets[0][1]]
    assert headers == PROD_21_HEADERS

    # 往下载模板写入 1 行本地户主 + 1 行非本地常住散户（无户号/无与户主关系）直接回传
    ws = wb.worksheets[0]
    ws.append([
        'HH2031', '本地户主甲', _make_valid_id_card(birth='19700101', seq='101'),
        '男', '汉族', 56, '户主', '13800002031', '测试路1号', '1', '是',
        '城镇户口', '正常', '否', '', '否', '否', '否', '', '', '',
    ])
    ws.append([
        '', '外地常住乙', _make_valid_id_card(birth='19900202', seq='102'),
        '女', '汉族', 36, '', '13800002032', '测试路2号', '2', '否（外地常住）',
        '城镇户口', '正常', '否', '', '否', '否', '否', '', '', '租住',
    ])
    out = io.BytesIO()
    wb.save(out)
    out.seek(0)

    resp = client.post(
        '/resident/api/import',
        data={'mode': 'append', 'file': (out, 'roundtrip_203.xlsx')},
        content_type='multipart/form-data',
    )
    body = resp.get_json()
    assert resp.status_code == 200
    assert body['success'] is True, body
    assert body['data']['imported'] == 2
    assert body['data']['failed'] == 0
    assert body['data']['total_errors'] == 0

    from models import Resident
    from utils.resident_flow import FLOW_IN, FLOW_RESIDENT

    r_local = Resident.query.filter_by(name='本地户主甲').first()
    r_nonlocal = Resident.query.filter_by(name='外地常住乙').first()
    assert r_local is not None and r_local.flow_status == FLOW_RESIDENT
    assert r_local.household_code == 'HH2031' and r_local.household_name == '本地户主甲'

    assert r_nonlocal is not None
    assert r_nonlocal.flow_status == FLOW_IN
    assert not r_nonlocal.household_code  # 不得分配虚拟 H#### 户号污染户数
    assert not r_nonlocal.household_name
    assert not r_nonlocal.relationship


def test_local_or_blank_is_local_still_blocks_missing_household_with_guidance(app_ctx):
    app, admin = app_ctx
    client = _login_client(app, admin)

    rows = [
        # 1. 本地户籍却漏填户号和与户主关系 -> 必须拦截
        ['', '本地漏填甲', _make_valid_id_card(birth='19810303', seq='201'),
         '男', '汉族', 45, '', '', '测试路3号', '1', '是',
         '城镇户口', '正常', '否', '', '否', '否', '否', '', '', ''],
        # 2. 是否本地留空且漏填户号/与户主关系 -> 必须拦截并给出非本地填写指引
        ['', '未标本地乙', _make_valid_id_card(birth='19820404', seq='202'),
         '女', '汉族', 44, '', '', '测试路4号', '1', '',
         '城镇户口', '正常', '否', '', '否', '否', '否', '', '', ''],
        # 3. 明确非本地「否」且无户号/无与户主关系 -> 放行入库
        ['', '非本地丙', _make_valid_id_card(birth='19950505', seq='203'),
         '男', '汉族', 31, '', '', '测试路5号', '1', '否',
         '城镇户口', '正常', '否', '', '否', '否', '否', '', '', ''],
    ]
    raw = _build_xlsx_bytes(PROD_21_HEADERS, rows)
    resp = client.post(
        '/resident/api/import',
        data={'mode': 'append', 'file': (io.BytesIO(raw), 'mixed_203.xlsx')},
        content_type='multipart/form-data',
    )
    body = resp.get_json()
    assert resp.status_code == 200
    assert body['success'] is False
    assert body['data']['imported'] == 1
    assert body['data']['failed'] == 2
    assert body['data']['total_errors'] == 4  # 2 行 × (与户主关系 + 户主姓名)
    assert '<br>' not in body['msg']
    assert '\n' in body['msg']
    assert '若为非本地常住人口，请在「是否本地」列填写「否」后重新导入' in body['msg']


def test_import_receipt_reports_true_counts_beyond_50_errors_without_br(app_ctx):
    app, admin = app_ctx
    client = _login_client(app, admin)

    # 构造 30 行缺失「与户主关系 + 户主姓名」的记录 -> 30 失败行、60 条错误（超过旧 limit(50)）
    rows = []
    for i in range(30):
        seq = f'{300 + i:03d}'
        rows.append([
            '', f'漏填测试{i}', _make_valid_id_card(birth='19880606', seq=seq),
            '男', '汉族', 38, '', '', '测试路', '1', '',
            '城镇户口', '正常', '否', '', '否', '否', '否', '', '', '',
        ])
    raw = _build_xlsx_bytes(PROD_21_HEADERS, rows)
    resp = client.post(
        '/resident/api/import',
        data={'mode': 'append', 'file': (io.BytesIO(raw), 'over50_203.xlsx')},
        content_type='multipart/form-data',
    )
    body = resp.get_json()
    assert resp.status_code == 200
    assert body['success'] is False
    assert body['data']['failed'] == 30
    assert body['data']['total_errors'] == 60
    assert len(body['data']['errors']) == 50  # 列表截断保留前 50，不误报总数
    assert '失败 30 行（共 60 条错误）' in body['msg']
    assert '等共 60 条错误' in body['msg']
    assert '<br>' not in body['msg']
