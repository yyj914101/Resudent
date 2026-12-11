# -*- coding: utf-8 -*-
"""tests/test_188d_batch4_final.py — Patch 188D（第 4 批全量收尾）回归测试。

覆盖：
1) Election：7.1/7.3 扩展名册单条详情/编辑 API 与弹窗 DOM；
2) Party：流动党员编辑弹窗防长标签挤压 CSS + 详情 4 维身份徽章条 + resident_id 穿透；
3) Safety：21 类实务目录台账总览 API + 中文 table_label（消除裸英文 code 暴露）+ 同页应急闭环 Tab；
4) Notice：补贴公示左侧类型快搜 + 保持无弹窗/零裸色值契约；
5) 并入第 2 批尾项：
   - Medical Insurance：#miTypeSeg 计数徽章 type_counts +「无此人」快捷筛选；
   - Resident Add：手工新增页 7 个生产字段落位与保存闭环。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _make_client(tmp_path, monkeypatch):
    import config
    from utils.crypto import key_holder, generate_salt

    db_path = str(tmp_path / 'shucun.db')
    monkeypatch.setenv('SHUCUN_DB_PATH', db_path)
    monkeypatch.setenv('SHUCUN_TEMP_DIR', str(tmp_path / 'temp'))
    monkeypatch.setenv('SHUCUN_UPLOAD_DIR', str(tmp_path / 'uploads'))
    monkeypatch.setenv('SHUCUN_BACKUP_DIR', str(tmp_path / 'backups'))
    monkeypatch.setenv('SHUCUN_DATA_DIR', str(tmp_path / 'data'))
    monkeypatch.setenv('SHUCUN_LAN_AUTHORIZED', '1')
    monkeypatch.setattr(config, 'DB_PATH', db_path)
    monkeypatch.setattr(config, 'TEMP_DIR', str(tmp_path / 'temp'))
    monkeypatch.setattr(
        config.Config, 'SQLALCHEMY_DATABASE_URI',
        f'sqlite:///{db_path}?check_same_thread=False',
    )
    monkeypatch.setattr(config.Config, 'IMPORTS_DIR', str(tmp_path / 'temp' / 'imports'))

    key_holder.initialize('test-passphrase-188d', salt=generate_salt())
    from app import create_app
    app = create_app()
    app.config['TESTING'] = True
    client = app.test_client()
    with client.session_transaction() as s:
        s['user_id'] = 1
        s['username'] = 'admin'
    return app, client


def test_election_ext_roster_detail_and_update(tmp_path, monkeypatch):
    app, client = _make_client(tmp_path, monkeypatch)
    with app.app_context():
        from routes.election import _ensure_election_table
        from utils import roster_facade as facade

        tbl = _ensure_election_table('fl_reps', operator='admin')
        specs = facade.field_specs(tbl)
        label_to_code = {(sp.get('display_name') or sp['code']).strip(): sp['code'] for sp in specs}
        name_code = label_to_code.get('姓名') or specs[0]['code']
        facade.save_row(tbl, None, {name_code: '李秀英'}, created_by='admin')

    r_list = client.get('/election/api/ext-rosters?kind=fl_reps')
    assert r_list.status_code == 200
    rows = r_list.get_json()['data']['rows']
    assert len(rows) == 1
    rid = rows[0]['id']

    r_det = client.get(f'/election/api/ext-rosters/fl_reps/{rid}')
    assert r_det.status_code == 200
    det = r_det.get_json()
    assert det['success'] is True
    assert det['data']['row']['姓名'] == '李秀英'

    r_upd = client.post(
        f'/election/api/ext-rosters/fl_reps/{rid}/update',
        json={'fields': {'姓名': '李秀英（已修订）'}},
    )
    assert r_upd.status_code == 200
    upd = r_upd.get_json()
    assert upd['success'] is True
    assert upd['data']['row']['姓名'] == '李秀英（已修订）'

    html = client.get('/election/').get_data(as_text=True)
    assert 'id="elExtDetailModal"' in html
    assert 'id="elExtEditModal"' in html
    assert 'sc-modal__body--grid' not in html


def test_party_detail_resident_link_and_layout_guards(tmp_path, monkeypatch):
    app, client = _make_client(tmp_path, monkeypatch)
    with app.app_context():
        from models import db, Resident, PartyMember
        from utils.crypto import key_holder, sha256_hash

        idc = '510101198501011234'
        res = Resident(
            name='张先锋',
            id_card=key_holder.encrypt(idc),
            id_card_hash=sha256_hash(idc),
            gender='男',
            politics_status='中共党员',
        )
        db.session.add(res)
        db.session.flush()
        pm = PartyMember(
            name='张先锋',
            id_card=key_holder.encrypt(idc),
            id_card_hash=sha256_hash(idc),
            member_identity='正式党员',
            member_mobility='流动',
            employment_status='在职',
            party_status='在册',
            managed_by_inflow_org='是',
            outflow_destination='成都市武侯区',
        )
        db.session.add(pm)
        db.session.commit()
        pid, resid = pm.id, res.id

    r_det = client.get(f'/party/api/detail/{pid}')
    assert r_det.status_code == 200
    body = r_det.get_json()
    assert body['success'] is True
    assert body['data']['resident_id'] == resid

    html = client.get('/party/').get_data(as_text=True)
    assert 'id="dtBadgeStrip"' in html
    css = open('static/css/pages/party_list_v2.css', encoding='utf-8').read()
    assert '.pm-mobility-box .pm-form-grid' in css
    assert '.pm-form-grid .sc-field__label' in css


def test_safety_catalog_overview_cn_label_and_inline_emergency(tmp_path, monkeypatch):
    app, client = _make_client(tmp_path, monkeypatch)
    r_ov = client.get('/safety/api/catalog-overview')
    assert r_ov.status_code == 200
    body = r_ov.get_json()
    assert body['success'] is True
    assert body['data']['category_count'] >= 20
    assert 'emergency' in body['data']
    assert 'hazards_open' in body['data']['emergency']

    from routes.safety import _safety_table_cn_label
    assert _safety_table_cn_label('sf_fire_2026', '2026消防台账') == '消防安全台账'
    assert _safety_table_cn_label('custom_unknown_code', '自建房摸排表') == '自建房摸排表'

    html = client.get('/safety/').get_data(as_text=True)
    assert 'id="sfCatalogOverview"' in html
    assert 'id="safetyEmergencyPane"' in html
    assert 'data-sftab="emergency"' in html
    js = open('static/js/pages/safety_archive.js', encoding='utf-8').read()
    assert "V2 软表' + (n.table_code" not in js
    assert 'n.table_label' in js


def test_notice_type_search_hook(tmp_path, monkeypatch):
    _app, client = _make_client(tmp_path, monkeypatch)
    html = client.get('/notice/').get_data(as_text=True)
    assert 'id="noticeTypeSearch"' in html


def test_medical_insurance_type_counts_and_no_such_person_filter(tmp_path, monkeypatch):
    """分流计数与「无此人」过滤：口径以 188B 已合并实现为准。

    补丁原稿另起 `type_counts` / `exception_tag` 一套参数；188B 已用
    `by_type` / `none_person` + `insurance_status` 交付同一能力并由
    test_188b 守卫，故此处按既有契约断言，不重复造第二套过滤参数。
    """
    app, client = _make_client(tmp_path, monkeypatch)
    with app.app_context():
        from models import db, MedicalInsurance

        db.session.add_all([
            MedicalInsurance(name='王居民', payment_year=2026, insurance_type='resident', is_paid='是'),
            MedicalInsurance(name='赵职工', payment_year=2026, insurance_type='employee', is_paid='是'),
            MedicalInsurance(
                name='陈失联', payment_year=2026, insurance_type='other',
                is_paid='否', insurance_status='医保系统无此人',
            ),
        ])
        db.session.commit()

    r_stats = client.get('/medical-insurance/api/stats?payment_year=2026')
    assert r_stats.status_code == 200
    stats = r_stats.get_json()['data']
    assert stats['total'] == 3
    assert stats['by_type'] == {'resident': 1, 'employee': 1, 'other': 1}
    assert stats['none_person'] == 1

    r_list = client.get('/medical-insurance/api/list?payment_year=2026&insurance_status=医保系统无此人')
    assert r_list.status_code == 200
    data = r_list.get_json()['data']
    assert len(data) == 1
    assert data[0]['name'] == '陈失联'

    html = client.get('/medical-insurance/').get_data(as_text=True)
    assert 'data-type="none"' in html
    assert 'id="miStatusFilter"' in html


def test_resident_add_seven_production_fields(tmp_path, monkeypatch):
    _app, client = _make_client(tmp_path, monkeypatch)
    html = client.get('/resident/add').get_data(as_text=True)
    for field_name in (
        'is_local', 'is_dibao', 'is_disabled', 'is_retired',
        'is_party_member', 'identity_detail', 'death_time',
    ):
        assert f'name="{field_name}"' in html, f'resident/add 缺失字段 {field_name}'

    r_save = client.post('/resident/api/save', data={
        'household_name': '周测试',
        'name': '周测试',
        'id_card': '510101197002023456',
        'gender': '男',
        'nation': '汉族',
        'politics_status': '群众',
        'education': '初中',
        'health_status': '健康',
        'military_status': '未服兵役',
        'relationship': '户主本人',
        'is_local': '是',
        'is_dibao': '是',
        'is_disabled': '否',
        'is_retired': '否',
        'is_party_member': '否',
        'identity_detail': '农村低保A类',
        'death_time': '',
    })
    assert r_save.status_code == 200
    body = r_save.get_json()
    assert body['success'] is True
