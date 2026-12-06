# -*- coding: utf-8 -*-
"""tests/test_162_dibao_30_fields_and_freeze.py — 162 回归：低保 30 真实业务字段（第 2 行表头）双通道无损导入、主档电话优先回退、30 列模板/导出、清空重导与左右冻结列。"""
import io
import time
import os
import sys

import openpyxl

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _make_client(tmp_path, monkeypatch):
    import config
    from app import create_app
    from models import User, db
    from utils.crypto import generate_salt, key_holder

    if not key_holder.is_initialized:
        key_holder.initialize('p162-test', salt=generate_salt())
    db_uri = f'sqlite:///{tmp_path}/t162.db'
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
        admin.must_change_password = False
        db.session.commit()
        admin_id = admin.id

    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = admin_id
        sess['username'] = 'admin'
        sess['role'] = 'admin'
    return app, client


def _make_row2_30col_xlsx(rows):
    from routes.dibao import DIBAO_REAL_30_HEADERS
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = '人员档案2025'
    # 第 1 行模拟合并大标题，第 2 行才是真实 30 业务字段表头
    ws.append(['城镇低保人员档案（模拟测试表）'])
    ws.append(list(DIBAO_REAL_30_HEADERS))
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_dibao_30_fields_sync_and_a1_import_template_export_and_clear(tmp_path, monkeypatch):
    app, client = _make_client(tmp_path, monkeypatch)
    from models import Dibao, Resident, db
    from routes.dibao import DIBAO_REAL_30_HEADERS
    from utils.crypto import key_holder, sha256_hash

    # 1. 下载 30 列业务模板（超过 26 列，验证 get_column_letter 不再 chr 越界）
    r_tpl = client.get('/dibao/api/template')
    assert r_tpl.status_code == 200
    wb_tpl = openpyxl.load_workbook(io.BytesIO(r_tpl.data))
    assert [c.value for c in wb_tpl.active[1]] == DIBAO_REAL_30_HEADERS

    # 2. 预置一名居民主档（验证主档电话优先，未关联对象则回退读 ext_data 加密电话）
    with app.app_context():
        res = Resident(
            name='测试对象甲',
            id_card_enc=key_holder.encrypt('510000196001010011'),
            id_card_hash=sha256_hash('510000196001010011'),
            phone_enc=key_holder.encrypt('13900001111'),
        )
        db.session.add(res)
        db.session.commit()

    # 3. 通过 A1 domain_batch 导入第 2 行表头的 30 列测试表
    xlsx_bytes = _make_row2_30col_xlsx([
        [
            'FAM0001', '测试对象甲', '男', '510000196001010011', 66, '1960-01-01',
            '户主', '测试对象甲', '510000196001010011', '测试对象甲', '农商银行', '6228480000000011111',
            2, 960, '城镇低保', '老年人', 120,
            '汉族', '13800009999', '慢性病', '小学', 260,
            '测试社区1组', '测试街道1号', '二级', '肢体', '冠心病',
            '城乡居民医保', '2025-03-18', '2021-01',
        ],
        [
            'FAM0002', '测试对象乙', '女', '510000197002020022', 56, '1970-02-02',
            '本人', '测试对象乙', '510000197002020022', '测试对象乙', '邮储银行', '6217990000000022222',
            1, 540, '单人保', '重病患者', 150,
            '汉族', '13700002222', '重病', '初中', 180,
            '测试社区2组', '测试街道2号', '', '', '尿毒症',
            '城乡居民医保', '2025-04-02', '2022-07',
        ],
    ])
    up = client.post(
        '/dibao/api/import-upload',
        data={'file': (io.BytesIO(xlsx_bytes), '低保测试.xlsx')},
        content_type='multipart/form-data',
    ).get_json()
    assert up['success'] is True and up['data']['unknown_headers'] == [], up

    ex = client.post('/dibao/api/import-execute', json={'token': up['data']['token'], 'mode': 'append'}).get_json()
    assert ex['success'] is True, ex
    batch_id = ex['data']['batch_id']
    rep = None
    for _ in range(100):
        rep = client.get(f'/dibao/api/import-report/{batch_id}').get_json()['data']
        if rep['status'] in ('done', 'failed'):
            break
        time.sleep(0.05)
    assert rep and rep['status'] == 'done' and rep['inserted_rows'] == 2 and rep['fail_rows'] == 0, rep

    # 同步导入通道 /dibao/api/import（overwrite 模式）同步回归验证
    r_sync = client.post(
        '/dibao/api/import',
        data={'file': (io.BytesIO(xlsx_bytes), '低保测试.xlsx'), 'mode': 'overwrite'},
        content_type='multipart/form-data',
    ).get_json()
    assert r_sync['success'] is True and r_sync['data']['updated'] == 2, r_sync

    lst = client.get('/dibao/api/list').get_json()['data']['data']
    assert len(lst) == 2
    by_name = {x['name']: x for x in lst}

    # 主档已关联的测试对象甲：电话走主档优先（13900001111），30 列扩展字段完整无损
    a = by_name['测试对象甲']
    assert a['phone'] == '13900001111'
    assert a['family_code'] == 'FAM0001'
    assert a['is_head'] == '是'
    assert a['beneficiary_count'] == 2 and a['household_amount'] == 960
    assert a['sub_amount'] == '120' and a['monthly_income'] == '260'
    assert a['disability_level'] == '二级' and a['serious_disease'] == '冠心病'
    assert a['insurance_type_ext'] == '城乡居民医保'

    # 未关联主档的测试对象乙：回退读 ext_data 加密电话（13700002222），且原数据库密文不含明文电话
    b = by_name['测试对象乙']
    assert b['phone'] == '13700002222'
    assert b['is_head'] == '是' and b['dibao_type'] == '单人保' and b['sub_category'] == '重病患者'
    with app.app_context():
        db_b = Dibao.query.filter_by(name='测试对象乙').first()
        assert '13700002222' not in (db_b.ext_data or '')

    # 4. 30 列导出与批量删除 / 清空重导
    r_exp = client.get('/dibao/api/export')
    assert r_exp.status_code == 200
    exp_headers = [c.value for c in openpyxl.load_workbook(io.BytesIO(r_exp.data)).active[1]]
    assert exp_headers[:30] == DIBAO_REAL_30_HEADERS

    r_bd = client.post('/dibao/api/batch-delete', json={'ids': [b['id']]}).get_json()
    assert r_bd['success'] is True and r_bd['data']['deleted'] == 1
    r_clr = client.post('/dibao/api/clear').get_json()
    assert r_clr['success'] is True and r_clr['data']['deleted'] == 1


def test_dibao_ui_freeze_columns_and_30_field_modal():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    tpl = open(os.path.join(root, 'templates/dibao/list.html'), encoding='utf-8').read()
    mod = open(os.path.join(root, 'templates/dibao/detail_modal.html'), encoding='utf-8').read()
    js = open(os.path.join(root, 'static/js/pages/dibao_list.js'), encoding='utf-8').read()
    css = open(os.path.join(root, 'static/css/pages/civil_pages.css'), encoding='utf-8').read()

    assert 'sc-dibao-freeze-table' in tpl and 'db-fl-0' in tpl and '<th class="sc-table__th">保障状态</th>' in tpl
    assert 'clearDibaoAll' in tpl and 'clearDibaoAll' in js
    assert 'name="family_code"' in mod and 'name="sub_amount"' in mod and 'name="monthly_income"' in mod and 'name="serious_disease"' in mod
    assert '.sc-dibao-freeze-table .db-fl-0' in css and 'nth-last-child(2)' in css and 'position: sticky' in css
