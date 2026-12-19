# -*- coding: utf-8 -*-
"""tests/test_160_medical_pension_real_mount.py — 160 回归：医保14列+农保16列真实整合表无损导入、动态年份识别、真实业务模板/导出与清空重导。"""
import io
import os
import sys
import time

import openpyxl
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

REAL_MED_XLSX = '/working_dir/c_f0e2db1019e6b7d5/user_uploaded_files/ttl=63d/user_uploaded/整合表-石垭社区医保参保台账（2027主+2026补）.xlsx'
REAL_PEN_XLSX = '/working_dir/c_f0e2db1019e6b7d5/user_uploaded_files/ttl=63d/user_uploaded/整合表-石垭社区农保台账（农保主+户籍补+死亡增量）.xlsx'


def _make_client(tmp_path, monkeypatch):
    import config
    from app import create_app
    from models import User, db
    from utils.crypto import generate_salt, key_holder

    if not key_holder.is_initialized:
        key_holder.initialize('p160-test', salt=generate_salt())
    db_uri = f'sqlite:///{tmp_path}/t160.db'
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(config, 'TEMP_DIR', str(tmp_path / 'temp'))
    monkeypatch.setattr(config.Config, 'UPLOAD_FOLDER', str(tmp_path / 'uploads'))
    monkeypatch.setattr(config.Config, 'SQLALCHEMY_DATABASE_URI', db_uri)
    os.makedirs(tmp_path / 'uploads', exist_ok=True)
    os.makedirs(tmp_path / 'temp', exist_ok=True)

    app = create_app({'TESTING': True, 'SQLALCHEMY_DATABASE_URI': db_uri})
    with app.app_context():
        db.create_all()
        admin = User.query.filter_by(username='admin').first()
        admin_id = admin.id

    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = admin_id
        sess['username'] = 'admin'
        sess['role'] = 'admin'
    return app, client


def _make_xlsx_bytes(headers, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _run_domain_batch(client, prefix, file_bytes, filename, extra=None):
    up = client.post(
        f'{prefix}/api/import-upload',
        data={'file': (io.BytesIO(file_bytes), filename), **(extra or {})},
        content_type='multipart/form-data',
    ).get_json()
    assert up and up['success'] is True, up
    token = up['data']['token']
    ex = client.post(
        f'{prefix}/api/import-execute',
        json={'token': token, **(extra or {})},
    ).get_json()
    assert ex and ex['success'] is True, ex
    task_id = ex['data'].get('task_id')
    if task_id:
        for _ in range(300):
            st = client.get(f'{prefix}/api/import-status/{task_id}').get_json()
            if st['data']['status'] in ('done', 'failed'):
                assert st['data']['status'] == 'done', st
                return up['data'], st['data']
            time.sleep(0.1)
        raise AssertionError('async domain_batch timeout')
    return up['data'], ex['data']


def test_dynamic_year_headers_templates_exports_and_batch_ops(tmp_path, monkeypatch):
    app, client = _make_client(tmp_path, monkeypatch)
    from models import MedicalInsurance
    from utils import medical_field_catalog as mfc

    # 1. 真实业务模板下载（医保 14 列 + 农保 16 列）
    r_mt = client.get('/medical-insurance/api/template?mode=business')
    assert r_mt.status_code == 200
    wb_mt = openpyxl.load_workbook(io.BytesIO(r_mt.data))
    assert [c.value for c in wb_mt.active[1]] == mfc.REAL_MEDICAL_TEMPLATE_HEADERS

    r_pt = client.get('/pension/api/template')
    assert r_pt.status_code == 200
    wb_pt = openpyxl.load_workbook(io.BytesIO(r_pt.data))
    assert [c.value for c in wb_pt.active[1]] == mfc.REAL_PENSION_TEMPLATE_HEADERS

    # 2. 医保动态年份缴费列 + 医保类别自动分流 + 人员类型自动代缴 + ext_data 留存
    med_bytes = _make_xlsx_bytes(
        mfc.REAL_MEDICAL_TEMPLATE_HEADERS,
        [
            ['2', '蔡恩道', '512927196001013854', '男', '19900008628', 2027, '低保、优抚', '2026已交', '正常参保', '失地农民', '', '是', '四川省仪陇县日兴镇广东街314号', '居委会'],
            ['4', '陈勇', '512927196501010872', '男', '无', 2027, '一般户', '', '医保系统无此人', '农业局', '职工医保', '是', '四川省仪陇县日兴镇新建街7号', ''],
            ['3', '蔡进', '512927197001013850', '男', '18900005481', 2027, '低保', '', '暂停参保', '', '外地参保', '是', '四川省仪陇县日兴镇广东街110号', ''],
        ],
    )
    up_m, _ = _run_domain_batch(client, '/medical-insurance', med_bytes, '医保测试.xlsx', {'insurance_type': 'resident'})
    assert up_m.get('unknown_headers') == []

    # 追加未来年份列「2027年医保缴费情况」增量合并（不冲掉 2026）
    med_2027 = _make_xlsx_bytes(
        ['姓名', '身份证号', '缴费年度', '2027年医保缴费情况'],
        [['蔡恩道', '512927196001013854', 2027, '2027已交']],
    )
    up_m2, _ = _run_domain_batch(client, '/medical-insurance', med_2027, '医保2027增量.xlsx', {'insurance_type': 'resident'})
    assert up_m2.get('unknown_headers') == []

    with app.app_context():
        rows = MedicalInsurance.query.filter(MedicalInsurance.insurance_type != mfc.PENSION_INSURANCE_TYPE).all()
        assert len(rows) == 3
        by_name = {r.name: r for r in rows}
        assert by_name['蔡恩道'].village_group == '2'
        assert by_name['蔡恩道'].is_paid == '是'
        assert by_name['蔡恩道'].is_state_paid == '是'
        assert by_name['蔡恩道'].state_paid_identity == '低保对象'
        ext_cai = mfc.read_ext_data(by_name['蔡恩道'].ext_data)
        assert ext_cai['retire_type'] == '失地农民' and ext_cai['is_local_hukou'] == '是'
        assert ext_cai['paid_history'] == {'2026': '2026已交', '2027': '2027已交'}
        assert by_name['陈勇'].insurance_type == 'employee'
        assert by_name['陈勇'].insurance_status == '医保系统无此人'
        assert by_name['蔡进'].insurance_type == 'other'
        assert by_name['蔡进'].is_deductible == '是' and by_name['蔡进'].deduction_reason == '异地参保'

    # 医保导出应含退休性质、是否本地户籍与动态 2026/2027 缴费列
    r_me = client.get('/medical-insurance/api/export')
    assert r_me.status_code == 200
    me_headers = [c.value for c in openpyxl.load_workbook(io.BytesIO(r_me.data)).active[1]]
    assert '退休性质' in me_headers and '是否本地户籍' in me_headers
    assert '2026年医保缴费情况' in me_headers and '2027年医保缴费情况' in me_headers

    # 3. 农保 16 列 + 动态未来年份「认证2023」「2026年认证」无损合并 + 导出 + 批量已认证 + 清空隔离
    pen_bytes = _make_xlsx_bytes(
        mfc.REAL_PENSION_TEMPLATE_HEADERS + ['认证2023', '2026年认证'],
        [
            ['王永碧', '512927195001013987', '女', '19300002823', '农保待遇领取人', '已认证', '是', '四川省仪陇县日兴镇广东街110号', '广东街110号', '健康', '认', '认', '认', '微认', '认', '日兴工商所住户', '认', '2026微认'],
            ['任素云', '512927195201013984', '女', '15100002803', '农保待遇领取人', '未认证', '是', '四川省仪陇县日兴镇新建街382号', '新建街382号', '', '', '', '', '', '', '待联系', '', ''],
        ],
    )
    up_p, _ = _run_domain_batch(client, '/pension', pen_bytes, '农保测试.xlsx')
    assert up_p.get('unknown_headers') == []

    # 农保全年度统计 + 批量标记已认证 + 导出动态认证年份列
    st_p = client.get('/pension/api/ledger-stats').get_json()['data']
    assert st_p['total'] == 2 and st_p['certified'] == 1

    with app.app_context():
        p_rows = MedicalInsurance.query.filter_by(insurance_type=mfc.PENSION_INSURANCE_TYPE).all()
        by_p = {r.name: r for r in p_rows}
        ext_w = mfc.read_ext_data(by_p['王永碧'].ext_data)
        assert ext_w['person_type'] == '农保待遇领取人'
        assert ext_w['hukou_address'] == '四川省仪陇县日兴镇广东街110号'
        assert ext_w['cert_history'] == {'2018': '认', '2019': '认', '2020': '认', '2021': '微认', '2022': '认', '2023': '认', '2026': '2026微认'}
        ren_id = by_p['任素云'].id

    r_bc = client.post('/pension/api/batch-cert', json={'ids': [ren_id]}).get_json()
    assert r_bc['success'] is True and r_bc['data']['updated'] == 1
    assert client.get('/pension/api/ledger-stats').get_json()['data']['certified'] == 2

    r_pe = client.get('/pension/api/export')
    assert r_pe.status_code == 200
    pe_headers = [c.value for c in openpyxl.load_workbook(io.BytesIO(r_pe.data)).active[1]]
    assert '认证2018' in pe_headers and '认证2023' in pe_headers and '认证2026' in pe_headers

    # 清空医保绝不波及农保，清空农保绝不波及医保
    assert client.post('/medical-insurance/api/clear', json={'payment_year': 2027}).get_json()['data']['deleted'] == 3
    assert client.get('/pension/api/ledger-stats').get_json()['data']['total'] == 2
    assert client.post('/pension/api/clear', json={}).get_json()['data']['deleted'] == 2


@pytest.mark.skipif(not (os.path.exists(REAL_MED_XLSX) and os.path.exists(REAL_PEN_XLSX)), reason='real excel files not present')
def test_real_uploaded_excel_files_end_to_end(tmp_path, monkeypatch):
    """使用用户上传的两份真实整合表（3,685 行医保 + 184 行农保）全量端到端验收。"""
    app, client = _make_client(tmp_path, monkeypatch)
    from models import MedicalInsurance
    from utils import medical_field_catalog as mfc

    # 1. 真实医保整合表（3,685 行 > 500，真实走 A1 异步分批导入）
    med_raw = open(REAL_MED_XLSX, 'rb').read()
    up_m, _ = _run_domain_batch(client, '/medical-insurance', med_raw, os.path.basename(REAL_MED_XLSX), {'insurance_type': 'resident'})
    assert up_m.get('unknown_headers') == [], up_m

    with app.app_context():
        med_all = MedicalInsurance.query.filter(MedicalInsurance.insurance_type != mfc.PENSION_INSURANCE_TYPE).all()
        assert len(med_all) == 3685
        assert sum(1 for r in med_all if r.payment_year == 2027) == 3678
        assert sum(1 for r in med_all if r.payment_year == 2026) == 7
        assert sum(1 for r in med_all if r.insurance_status == '医保系统无此人') == 1133
        assert sum(1 for r in med_all if r.is_paid == '是') == 1900
        assert sum(1 for r in med_all if r.is_state_paid == '是') == 177
        assert sum(1 for r in med_all if r.insurance_type == 'employee') == 115
        assert sum(1 for r in med_all if r.insurance_type == 'other') == 5

    # 2. 真实农保整合表（184 行 ≤ 500，走 A1 同步导入）
    pen_raw = open(REAL_PEN_XLSX, 'rb').read()
    up_p, _ = _run_domain_batch(client, '/pension', pen_raw, os.path.basename(REAL_PEN_XLSX))
    assert up_p.get('unknown_headers') == [], up_p

    with app.app_context():
        pen_all = MedicalInsurance.query.filter_by(insurance_type=mfc.PENSION_INSURANCE_TYPE).all()
        assert len(pen_all) == 184
        assert sum(1 for r in pen_all if r.benefit_cert_status == '已认证') == 168
        assert sum(1 for r in pen_all if r.benefit_cert_status == '未认证') == 16
        assert sum(1 for r in pen_all if mfc.read_ext_data(r.ext_data).get('cert_history')) >= 130
