# -*- coding: utf-8 -*-
"""tests/test_164_care_refactor_and_softtable_autofill.py — 164 回归：
1. 关爱对象 4 分类独立台账（特殊困难老人 / 困境儿童 / 流动儿童 41 列 / 留守儿童 21 列）模板、导入、独立落库与 R12 加密；
2. 特困供养与事实无人抚养儿童覆盖导入金额保护、出生日期导出、批量删除与清空重导；
3. 重叠身份跨账徽章（特困/重残）、60+ 特困老人一键引入与全局按人去重统计；
4. 软表 V2 智能路由对《适老化改造》与《留守、困境儿童走访相关表册》豁免挂 civil，及直搜关爱物理库一键回填（新增/编辑不覆盖器材列）。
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
        key_holder.initialize('p164-test', salt=generate_salt())
    db_uri = f'sqlite:///{tmp_path}/t164.db'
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


def _make_xlsx(headers, rows, title_rows=None):
    wb = openpyxl.Workbook()
    ws = wb.active
    for tr in (title_rows or []):
        ws.append(tr)
    ws.append(list(headers))
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_care_4_categories_migrant_unlinked_overlap_badges_and_pull_elders(tmp_path, monkeypatch):
    app, client = _make_client(tmp_path, monkeypatch)
    from models import CareTarget, Disabled, SpecialSupport, db
    from routes.care import CARE_CATEGORY_HEADERS
    from utils.crypto import key_holder, sha256_hash

    # 1. 41 列流动儿童模板下载（超过 26 列，验证 get_column_letter 不再 chr 越界）
    r_tpl = client.get('/care/api/target/template?category=migrant')
    assert r_tpl.status_code == 200
    wb_tpl = openpyxl.load_workbook(io.BytesIO(r_tpl.data))
    assert [c.value for c in wb_tpl.active[1]] == CARE_CATEGORY_HEADERS['migrant']

    # 2. 预置 1 位 68 岁特困老人（兼重度残疾）+ 1 位 13 岁特困未成年人
    with app.app_context():
        sp_elder = SpecialSupport(
            village_group='测试社区1组',
            household_name='测试特困老人甲',
            household_id_card_enc=key_holder.encrypt('510000195804100011'),
            household_id_card_hash=sha256_hash('510000195804100011'),
            guarantee_amount=880.0,
            support_mode='分散供养',
            self_care_ability='半失能',
            address='测试社区1组11号',
            phone_enc=key_holder.encrypt('13900001001'),
        )
        sp_minor = SpecialSupport(
            village_group='测试社区1组',
            household_name='测试特困未成年乙',
            household_id_card_enc=key_holder.encrypt('510000201306010055'),
            household_id_card_hash=sha256_hash('510000201306010055'),
            guarantee_amount=880.0,
            support_mode='分散供养',
        )
        dis = Disabled(
            name='测试特困老人甲',
            id_card_enc=key_holder.encrypt('510000195804100011'),
            id_card_hash=sha256_hash('510000195804100011'),
            disability_type='肢体',
            disability_level='二级',
        )
        db.session.add_all([sp_elder, sp_minor, dis])
        db.session.commit()

    # 3. 一键从特困供养引入 60+ 老人（只引入 68 岁老人，跳过 13 岁未成年人），再点一次幂等跳过
    p1 = client.post('/care/api/target/pull-special-elders').get_json()
    assert p1['success'] is True and p1['data']['inserted'] == 1, p1
    p2 = client.post('/care/api/target/pull-special-elders').get_json()
    assert p2['success'] is True and p2['data']['inserted'] == 0 and p2['data']['skipped'] == 1, p2

    # 验证特殊困难老人分类列表返回跨账重叠徽章（特困供养 + 重度残疾）
    el_list = client.get('/care/api/target/list?category=elder').get_json()['data']['data']
    assert len(el_list) == 1 and el_list[0]['name'] == '测试特困老人甲'
    assert '特困供养' in el_list[0]['cross_badges'] and '重度残疾' in el_list[0]['cross_badges']

    # 4. 通过 A1 domain_batch 导入未入居民主档的 41 列流动儿童（验证原 sub_type 崩溃已修 + 独立建档 + 父母身份证 R12 加密）
    m_headers = CARE_CATEGORY_HEADERS['migrant']
    m_row = [''] * len(m_headers)
    m_row[0] = '测试流动儿庚'
    m_row[1] = '510000201405200088'
    m_row[2] = '男'
    m_row[12] = '测试镇中心小学'
    m_row[22] = '测试父庚'
    m_row[23] = '510000198801010081'
    m_row[24] = '13600008801'
    m_xlsx = _make_xlsx(m_headers, [m_row], title_rows=[['流动儿童摸排信息表（模拟测试）']])

    up = client.post(
        '/care/target/api/import-upload',
        data={'file': (io.BytesIO(m_xlsx), '流动儿童摸排.xlsx')},
        content_type='multipart/form-data',
    ).get_json()
    assert up['success'] is True, up
    ex = client.post('/care/target/api/import-execute', json={'token': up['data']['token'], 'mode': 'append'}).get_json()
    assert ex['success'] is True, ex
    bid = ex['data']['batch_id']
    rep = None
    for _ in range(100):
        rep = client.get(f'/care/target/api/import-report/{bid}').get_json()['data']
        if rep['status'] in ('done', 'failed'):
            break
        time.sleep(0.05)
    assert rep and rep['status'] == 'done' and rep['inserted_rows'] == 1 and rep['fail_rows'] == 0, rep

    mig_list = client.get('/care/api/target/list?category=migrant').get_json()['data']['data']
    assert len(mig_list) == 1 and mig_list[0]['name'] == '测试流动儿庚' and mig_list[0]['linked_resident'] is False
    with app.app_context():
        ct_m = CareTarget.query.filter_by(name='测试流动儿庚').first()
        assert ct_m is not None
        assert '510000198801010081' not in (ct_m.ext_data or '')
        assert '13600008801' not in (ct_m.ext_data or '')

    # 5. 全局按人去重统计：SpecialSupport(2) + CareTarget(2，其中1人重叠) = 4条记录，3位独立对象，重叠1人次
    gs = client.get('/care/api/global-stats').get_json()['data']
    assert gs['raw_records'] == 4 and gs['unique_persons'] == 3 and gs['overlap_count'] == 1, gs

    # 6. 特困覆盖导入不含保障金额列时，必须保护原 880 元不清零
    sp_xlsx = _make_xlsx(
        ['姓名', '身份证号码', '性别', '对象类型', '能力程度', '走访次数'],
        [['测试特困老人甲', '510000195804100011', '男', '分散特困', '半失能', '5']],
    )
    r_sp_imp = client.post(
        '/care/api/special/import',
        data={'file': (io.BytesIO(sp_xlsx), '老人摸排.xlsx'), 'mode': 'overwrite'},
        content_type='multipart/form-data',
    ).get_json()
    assert r_sp_imp['success'] is True, r_sp_imp
    with app.app_context():
        sp_chk = SpecialSupport.query.filter_by(household_name='测试特困老人甲').first()
        assert sp_chk.guarantee_amount == 880.0

    # 7. 清空重导（仅清 migrant 分类，不影响 elder 分类）
    clr = client.post('/care/api/target/clear', json={'category': 'migrant'}).get_json()
    assert clr['success'] is True and clr['data']['deleted'] == 1
    assert len(client.get('/care/api/target/list?category=elder').get_json()['data']['data']) == 1


def test_aging_and_child_visit_softtable_routing_and_care_autofill(tmp_path, monkeypatch):
    app, client = _make_client(tmp_path, monkeypatch)
    from models import DynamicField, DynamicTable, SpecialSupport, db
    from utils.crypto import key_holder, sha256_hash
    from utils.softtable_smart_route import detect_smart_route

    # 1. 智能路由：适老化改造表 & 留守困境儿童走访相关表册 均豁免物理拦截并推荐挂 civil
    r_aging = detect_smart_route('特殊困难老年人家庭适老化改造问题台账.xlsx', {
        'workbook_group': '特殊困难老年人家庭适老化改造问题台账',
        'sheets': [{'tables': [{'fields': [{'display_name': '姓名'}, {'display_name': '防滑地垫'}, {'display_name': '金额合计'}]}]}],
    })
    assert r_aging['kind'] == 'softtable_v2' and r_aging['recommended_module'] == 'civil', r_aging

    r_visit = detect_smart_route('留守、困境儿童走访相关表册(1).xlsx', {
        'workbook_group': '留守、困境儿童走访相关表册',
        'sheets': [{'tables': [{'fields': [{'display_name': '困境儿童基本信息表'}]}]}],
    })
    assert r_visit['kind'] == 'softtable_v2' and r_visit['recommended_module'] == 'civil', r_visit

    # 2. 预置特困老人 + 适老化改造软表，测试直搜与新增/编辑一键填写（不覆盖防滑地垫与金额合计）
    with app.app_context():
        sp = SpecialSupport(
            village_group='测试社区1组',
            household_name='测试适老老人甲',
            household_id_card_enc=key_holder.encrypt('510000195201010011'),
            household_id_card_hash=sha256_hash('510000195201010011'),
            address='测试镇测试社区1组99号',
            phone_enc=key_holder.encrypt('13900009999'),
        )
        db.session.add(sp)
        tbl = DynamicTable(code='aging_adapt_2026', name='特殊困难老年人家庭适老化改造问题台账', module_key='civil')
        db.session.add(tbl)
        db.session.flush()
        for idx, (fc, dn, sens) in enumerate([
            ('f_name', '姓名', 'normal'),
            ('f_id', '身份证号码', 'identity'),
            ('f_addr', '家庭住址', 'normal'),
            ('f_phone', '本人或监护人联系电话', 'normal'),
            ('f_mat', '防滑地垫', 'normal'),
            ('f_sum', '金额合计', 'normal'),
        ]):
            db.session.add(DynamicField(table_id=tbl.id, code=fc, display_name=dn, data_type='text', sensitivity=sens, sort_order=idx))
        db.session.commit()
        sp_id = sp.id

    sr = client.get('/dynatable/api/care/search?scope=elder&q=测试适老老人甲').get_json()
    assert sr['success'] is True and len(sr['data']) == 1 and sr['data'][0]['source_id'] == sp_id

    cr = client.post(
        '/dynatable/api/t/aging_adapt_2026/record/create',
        json={'special_id': sp_id, 'values': {'f_mat': '120', 'f_sum': '580'}},
    ).get_json()
    assert cr['success'] is True, cr
    rec = cr['data']
    assert rec['f_name'] == '测试适老老人甲' and rec['f_addr'] == '测试镇测试社区1组99号'
    assert rec['f_mat'] == '120' and rec['f_sum'] == '580'

    # 修改特困老人住址后，对已有行调用 autofill 一键刷新基础信息，验证不覆盖防滑地垫和金额合计
    with app.app_context():
        sp_u = SpecialSupport.query.get(sp_id)
        sp_u.address = '测试镇测试社区1组108号'
        db.session.commit()
    af = client.post(
        f'/dynatable/api/t/aging_adapt_2026/record/{rec["id"]}/autofill',
        json={'special_id': sp_id},
    ).get_json()
    assert af['success'] is True, af
    af_rec = af['data']['record']
    assert af_rec['f_addr'] == '测试镇测试社区1组108号'
    assert af_rec['f_mat'] == '120' and af_rec['f_sum'] == '580'
