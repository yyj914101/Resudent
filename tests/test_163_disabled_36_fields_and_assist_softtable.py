# -*- coding: utf-8 -*-
"""tests/test_163_disabled_36_fields_and_assist_softtable.py — 163 回归：
1. 残疾查询 36 真实业务字段（ext_data + R12 加密固话）、双通道统一导入、覆盖导入补贴保护、居民标签回填、38 列模板（防 chr 越界）、全量导出、批量删除与清空重导；
2. 残疾人辅具审批情况表走软表 V2：.xls/.csv 第 2 行表头自动探测 + header_overrides、直搜残疾物理表、新增与编辑已有行从残疾物理表一键回填 8 关键字段且不覆盖审批字段。
"""
import io
import os
import sys
import time

import openpyxl

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _make_client(tmp_path, monkeypatch):
    import config
    from app import create_app
    from models import User, db
    from utils.crypto import generate_salt, key_holder

    if not key_holder.is_initialized:
        key_holder.initialize('p163-test', salt=generate_salt())
    db_uri = f'sqlite:///{tmp_path}/t163.db'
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


def _make_36col_disabled_xlsx(rows):
    from routes.disabled import DISABLED_REAL_36_HEADERS
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = '测试社区'
    ws.append(list(DISABLED_REAL_36_HEADERS))
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_disabled_36_fields_import_subsidy_protection_template_export_clear(tmp_path, monkeypatch):
    app, client = _make_client(tmp_path, monkeypatch)
    from models import Disabled, DisabledServiceRecord, Resident, ResidentTag, db
    from routes.disabled import DISABLED_REAL_36_HEADERS
    from utils.crypto import key_holder, sha256_hash

    # 1. 下载 38 列业务模板（超过 26 列，验证 get_column_letter 不再 chr 越界）
    r_tpl = client.get('/disabled/api/template')
    assert r_tpl.status_code == 200
    wb_tpl = openpyxl.load_workbook(io.BytesIO(r_tpl.data))
    assert [c.value for c in wb_tpl.active[1]] == DISABLED_REAL_36_HEADERS + ['困难生活补贴', '重度护理补贴']

    # 2. 预置居民主档（验证导入后自动关联并回填「残疾」标签）
    with app.app_context():
        res = Resident(
            name='测试对象甲',
            id_card_enc=key_holder.encrypt('510000196203150011'),
            id_card_hash=sha256_hash('510000196203150011'),
        )
        db.session.add(res)
        db.session.commit()

    # 3. 通过 A1 domain_batch 导入 36 列纯模拟持证数据
    xlsx_bytes = _make_36col_disabled_xlsx([
        [
            '测试对象甲', '510000196203150011', '男', '汉族', '小学', '已婚', '农业户口',
            '0817-0001001', '13900001111', '测试镇', '测试社区1组', '测试镇测试社区1组12号', '测试镇测试社区1组12号',
            '测试监护人甲', '配偶', '0817-0001002', '13900001112',
            '51000019620315001142', '肢体', '二级', '下肢功能受限',
            '2022-05-10', '持证', '2022-05-08', '否',
            '否', '否', '否', '否', '否', '否',
            '', '', '换证', '2025-04-12', '2014-06-01',
        ],
        [
            '测试对象乙', '510000195508220022', '女', '汉族', '文盲', '丧偶', '农业户口',
            '', '13800002221', '测试镇', '测试社区2组', '测试镇测试社区2组5号', '测试镇测试社区2组5号',
            '测试监护人乙', '子女', '', '13800002222',
            '51000019550822002211', '视力', '一级', '双眼低视力一级',
            '2021-11-01', '注销', '2021-10-28', '是',
            '是', '否', '否', '否', '否', '否',
            '2026-07-05', '死亡注销', '注销', '2026-07-05', '2011-11-01',
        ],
    ])
    up = client.post(
        '/disabled/api/import-upload',
        data={'file': (io.BytesIO(xlsx_bytes), '残疾持证测试.xlsx')},
        content_type='multipart/form-data',
    ).get_json()
    assert up['success'] is True and up['data']['unknown_headers'] == [], up

    ex = client.post('/disabled/api/import-execute', json={'token': up['data']['token'], 'mode': 'append'}).get_json()
    assert ex['success'] is True, ex
    batch_id = ex['data']['batch_id']
    rep = None
    for _ in range(100):
        rep = client.get(f'/disabled/api/import-report/{batch_id}').get_json()['data']
        if rep['status'] in ('done', 'failed'):
            break
        time.sleep(0.05)
    assert rep and rep['status'] == 'done' and rep['inserted_rows'] == 2 and rep['fail_rows'] == 0, rep

    # 验证居民主档已自动回填「残疾」标签 + R12 加密固话不明文落库
    with app.app_context():
        d_a = Disabled.query.filter_by(name='测试对象甲').first()
        assert d_a is not None and d_a.resident_id is not None
        assert '0817-0001001' not in (d_a.ext_data or '')
        assert '0817-0001002' not in (d_a.ext_data or '')
        tag = ResidentTag.query.filter_by(resident_id=d_a.resident_id, tag_code='残疾').first()
        assert tag is not None
        # 先手工写入两项补贴金额与 1 条服务记录
        d_a.subsidy_living = 100.0
        d_a.subsidy_nursing = 110.0
        db.session.add(DisabledServiceRecord(disabled_id=d_a.id, service_item='两项补贴申报', service_status='已完成'))
        db.session.commit()
        da_id = d_a.id

    # 4. 同步导入 overwrite 模式重导同一份不含补贴列的 36 列表：必须保护原补贴金额不清零！
    r_sync = client.post(
        '/disabled/api/import',
        data={'file': (io.BytesIO(xlsx_bytes), '残疾持证测试.xlsx'), 'mode': 'overwrite'},
        content_type='multipart/form-data',
    ).get_json()
    assert r_sync['success'] is True and r_sync['data']['updated'] == 2, r_sync

    det_a = client.get(f'/disabled/api/detail/{da_id}').get_json()['data']
    assert det_a['subsidy_living'] == 100.0 and det_a['subsidy_nursing'] == 110.0
    assert det_a['landline'] == '0817-0001001' and det_a['guardian_landline'] == '0817-0001002'
    assert det_a['street_area'] == '测试镇' and det_a['community_area'] == '测试社区1组'
    assert det_a['marital_status'] == '已婚' and det_a['first_issue_date'] == '2014-06-01'

    # 5. 全量导出、批量删除与清空重导（同步清理服务子表）
    r_exp = client.get('/disabled/api/export')
    assert r_exp.status_code == 200
    exp_hdrs = [c.value for c in openpyxl.load_workbook(io.BytesIO(r_exp.data)).active[1]]
    assert exp_hdrs[:36] == DISABLED_REAL_36_HEADERS

    lst = client.get('/disabled/api/list').get_json()['data']['data']
    b_id = [x['id'] for x in lst if x['name'] == '测试对象乙'][0]
    r_bd = client.post('/disabled/api/batch-delete', json={'ids': [b_id]}).get_json()
    assert r_bd['success'] is True and r_bd['data']['deleted'] == 1

    r_clr = client.post('/disabled/api/clear').get_json()
    assert r_clr['success'] is True and r_clr['data']['deleted'] == 1
    with app.app_context():
        assert DisabledServiceRecord.query.count() == 0


def test_assist_softtable_row2_parser_and_disabled_oneclick_autofill(tmp_path, monkeypatch):
    app, client = _make_client(tmp_path, monkeypatch)
    from models import Disabled, DynamicField, DynamicTable, db
    from utils.crypto import key_holder, sha256_hash
    from utils.softtable_v2_parser import parse_workbook_v2

    # 1. 验证 .csv/.xls 回退分支自动跳过第 1 行合并大标题，正确识别第 2 行辅具审批表头（及 header_overrides）
    csv_text = (
        "2026年残疾人辅具审批情况表\n"
        "补贴类型,申请日期,申请所在地,现所在地,姓名,身份证号,性别,年龄,残疾类别,残疾等级,辅具名称,审批结果,补贴使用金额\n"
        "基本型辅具补贴,2026-04-12,测试镇,测试社区1组,测试对象甲,510000196203150011,男,64,肢体,二级,铝合金折叠轮椅,通过,760\n"
    ).encode('utf-8-sig')
    parsed = parse_workbook_v2('2026年残疾人辅具审批情况表.csv', io.BytesIO(csv_text))
    t0 = parsed['sheets'][0]['tables'][0]
    hdr_names = [f['display_name'] for f in t0['fields']]
    assert '补贴类型' in hdr_names and '辅具名称' in hdr_names and '审批结果' in hdr_names
    assert len(t0['rows']) == 1

    # 2. 创建残疾物理表记录（刻意不关联 Resident，验证直搜残疾物理表也可一键回填）
    with app.app_context():
        d_obj = Disabled(
            name='测试对象丙',
            id_card_enc=key_holder.encrypt('510000197811030033'),
            id_card_hash=sha256_hash('510000197811030033'),
            gender='男',
            village_group='测试社区3组',
            cert_no='51000019781103003373',
            disability_type='听力',
            disability_level='三级',
            ext_data='{"street_area":"测试镇","community_area":"测试社区3组"}',
        )
        db.session.add(d_obj)
        tbl = DynamicTable(code='assist_2026_test', name='2026年残疾人辅具审批情况表', module_key='civil')
        db.session.add(tbl)
        db.session.flush()
        col_defs = [
            ('f_name', '姓名', 'text', 'normal'),
            ('f_id', '身份证号', 'text', 'identity'),
            ('f_gender', '性别', 'text', 'normal'),
            ('f_age', '年龄', 'text', 'normal'),
            ('f_dtype', '残疾类别', 'text', 'normal'),
            ('f_dlevel', '残疾等级', 'text', 'normal'),
            ('f_apply', '申请所在地', 'text', 'normal'),
            ('f_cur', '现所在地', 'text', 'normal'),
            ('f_dev', '辅具名称', 'text', 'normal'),
            ('f_res', '审批结果', 'text', 'normal'),
        ]
        for idx, (fc, dn, ft, sens) in enumerate(col_defs):
            db.session.add(DynamicField(
                table_id=tbl.id, code=fc, display_name=dn, data_type=ft,
                sensitivity=sens, sort_order=idx,
            ))
        db.session.commit()
        did = d_obj.id

    # 3. 直搜残疾物理表
    sr = client.get('/dynatable/api/disabled/search?q=测试对象丙').get_json()
    assert sr['success'] is True and len(sr['data']) == 1 and sr['data'][0]['disabled_id'] == did

    # 4. 新增辅具软表行时按 disabled_id 一键回填
    cr = client.post(
        '/dynatable/api/t/assist_2026_test/record/create',
        json={'disabled_id': did, 'values': {'f_dev': '数字助听器', 'f_res': '审核中'}},
    ).get_json()
    assert cr['success'] is True, cr
    rec = cr['data']
    assert rec['f_name'] == '测试对象丙'
    assert rec['f_dtype'] == '听力' and rec['f_dlevel'] == '三级'
    assert rec['f_apply'] == '测试镇测试社区3组' and rec['f_cur'] == '测试社区3组'
    assert rec['f_dev'] == '数字助听器' and rec['f_res'] == '审核中'
    assert rec['f_age'].isdigit() and int(rec['f_age']) >= 40

    # 5. 编辑已有行：先修改残疾物理表等级，再调用 record/<rid>/autofill 一键刷新，验证保留原辅具名称与审批结果
    with app.app_context():
        d_edit = Disabled.query.get(did)
        d_edit.disability_level = '二级'
        db.session.commit()
    af = client.post(
        f'/dynatable/api/t/assist_2026_test/record/{rec["id"]}/autofill',
        json={'disabled_id': did},
    ).get_json()
    assert af['success'] is True, af
    af_rec = af['data']['record']
    assert af_rec['f_dlevel'] == '二级'
    assert af_rec['f_dev'] == '数字助听器' and af_rec['f_res'] == '审核中'


def test_disabled_ui_freeze_columns_and_36_field_modal():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    tpl = open(os.path.join(root, 'templates/disabled/list.html'), encoding='utf-8').read()
    js = open(os.path.join(root, 'static/js/pages/disabled_list.js'), encoding='utf-8').read()
    css = open(os.path.join(root, 'static/css/pages/civil_pages.css'), encoding='utf-8').read()
    assert 'sc-disabled-freeze-table' in tpl and 'ds-fl-0' in tpl and 'clearDisabledAll' in tpl
    assert 'name="marital_status"' in tpl and 'name="landline"' in tpl and 'name="first_issue_date"' in tpl
    assert 'clearDisabledAll' in js and 'batchDeleteDisabled' in js
    assert '.sc-disabled-freeze-table .ds-fl-0' in css and 'position: sticky' in css
