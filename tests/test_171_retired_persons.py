# -*- coding: utf-8 -*-
"""tests/test_171_retired_persons.py — Patch 171 退休人员独立物理表与社会保障第 4 胶囊回归单测。

全部采用合成脱敏测试数据（零真实居民个人信息）。
"""
import io
import json
import os
import sqlite3
import sys
import tempfile

import openpyxl

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models import MedicalInsurance, Resident, RetiredPerson, Role, User, db
from scripts.migrations.m049_retired_persons import migrate as run_m049
from utils.crypto import generate_fernet_key, generate_salt, key_holder, sha256_hash


def _login_admin(app):
    if not key_holder.is_initialized:
        key_holder.initialize('patch171-test', salt=generate_salt())
    client = app.test_client()
    with app.app_context():
        admin = User.query.filter_by(username='admin').first()
        assert admin is not None
        with client.session_transaction() as sess:
            sess['user_id'] = admin.id
            sess['username'] = admin.username
            sess['role_id'] = admin.role_id
    return client


def _make_xlsx(sheets: dict) -> io.BytesIO:
    wb = openpyxl.Workbook()
    first = True
    for name, rows in sheets.items():
        ws = wb.active if first else wb.create_sheet(title=name)
        ws.title = name
        first = False
        for r in rows:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def test_retired_page_renders_and_has_fourth_social_capsule(isolated_app_factory):
    app = isolated_app_factory()
    client = _login_admin(app)
    resp = client.get('/pension/retired/')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert '退休人员' in html
    assert '#tab=retired' in html
    assert 'rpRelinkBanner' in html
    assert 'rpDropZone' in html


def test_m049_migration_is_idempotent():
    with tempfile.NamedTemporaryFile(suffix='.db', delete=False) as tf:
        db_path = tf.name
    try:
        run_m049(db_path)
        run_m049(db_path)  # 第二次重放必须幂等
        conn = sqlite3.connect(db_path)
        cols = [r[1] for r in conn.execute('PRAGMA table_info(retired_persons)').fetchall()]
        conn.close()
        for expected in ('name', 'id_card_enc', 'id_card_hash', 'unit_type',
                         'village_group', 'snap_in_resident', 'snap_in_medical',
                         'resident_id', 'link_status', 'in_medical_insurance', 'verify_status'):
            assert expected in cols
    finally:
        os.unlink(db_path)


def test_crud_r12_encryption_group_norm_and_17char_id_fix(isolated_app_factory):
    app = isolated_app_factory()
    client = _login_admin(app)

    # 1. 新增 17 位异常身份证 + 纯数字所在组 '2'
    resp = client.post('/pension/retired/api/save', data={
        'name': '合成测试甲',
        'id_card': '51132419580412031',  # 17 位合成号
        'phone': '13800134210',
        'unit_type': '失地农民',
        'retire_nature': '失地',
        'village_group': '2',
        'household_type': '城镇户口',
    })
    assert resp.status_code == 200
    body = resp.get_json()
    assert body['success'] is True
    rid = body['data']['id']
    assert body['data']['village_group'] == '2组'
    assert body['data']['verify_status'] == '身份证异常'

    # 2. 验证 R12 加密落库：明文列严格为 NULL
    with app.app_context():
        row = db.session.get(RetiredPerson, rid)
        assert row.id_card is None
        assert row.phone is None
        assert row.id_card_enc and row.id_card_hash == sha256_hash('51132419580412031')

    # 3. 编辑补齐为 18 位身份证 → 自动清除异常并推导性别（第 17 位 1 → 男）
    resp2 = client.post('/pension/retired/api/save', data={
        'id': rid,
        'name': '合成测试甲',
        'id_card': '511324195804120315',
        'phone': '13800134210',
        'unit_type': '失地农民',
        'retire_nature': '失地',
        'village_group': '3',
    })
    assert resp2.status_code == 200
    d2 = resp2.get_json()['data']
    assert d2['verify_status'] == '正常'
    assert d2['gender'] == '男'
    assert d2['village_group'] == '3组'

    # 4. 重复身份证号拦截
    resp_dup = client.post('/pension/retired/api/save', data={
        'name': '合成重复人',
        'id_card': '511324195804120315',
    })
    assert resp_dup.status_code == 400
    assert resp_dup.get_json()['success'] is False

    # 5. 删除
    resp_del = client.post(f'/pension/retired/api/delete/{rid}')
    assert resp_del.status_code == 200
    assert resp_del.get_json()['success'] is True


def test_multisheet_import_and_three_layer_relink(isolated_app_factory):
    app = isolated_app_factory()
    client = _login_admin(app)

    # 先导入退休人员（此时居民主档与医保库为空）
    headers = ['序号', '姓名', '性别', '身份证号', '联系电话', '退休性质', '单位类型',
               '家庭住址', '户籍地址', '所在组', '户口类型', '是否在户籍表', '是否在医保表', '备注']
    xlsx_buf = _make_xlsx({
        '统计': [['维度', '取值', '人数'], ['单位类型', '失地农民', 2]],
        '退休人员台账': [
            headers,
            [1, '合成张一', '男', '511324195501010112', '13800130001', '失地', '失地农民', '示范小区1栋', '石垭社区1组1号', '1', '城镇户口', '是', '是', ''],
            [2, '合成张一', '男', '511324195501010112', '13800130001', '失地', '失地农民', '示范小区1栋', '石垭社区1组1号', '1', '城镇户口', '是', '是', '重复行测试'],
            [3, '合成李二', '女', '511324195602020224', '13900130002', '五冶', '企业', '滨河苑2栋', '石垭社区2组2号', '2', '统一居民户口', '是', '是', ''],
            [4, '合成王三', '', '51132419570303031', '13700130003', '教师', '教育系统', '学府路3号', '', '', '', '否', '否', '17位异常'],
        ],
    })
    resp = client.post(
        '/pension/retired/api/import',
        data={'file': (xlsx_buf, '退休人员合成测试.xlsx')},
        content_type='multipart/form-data',
    )
    assert resp.status_code == 200
    res_json = resp.get_json()
    assert res_json['success'] is True
    assert res_json['data']['sheet_used'] == '退休人员台账'
    assert res_json['data']['inserted'] == 3
    assert res_json['data']['updated'] == 1
    assert res_json['data']['anomaly_count'] == 1

    # 居民库尚为空 → need_relink_hint 必须为 False
    st0 = client.get('/pension/retired/api/stats').get_json()['data']
    assert st0['total'] == 3
    assert st0['unlinked'] == 3
    assert st0['anomaly'] == 1
    assert st0['need_relink_hint'] is False

    # 模拟后续导入了居民主档（合成张一匹配、合成李二姓名不一致）及医保库（合成张一在保）
    with app.app_context():
        r1 = Resident(
            name='合成张一',
            id_card_enc=key_holder.encrypt('511324195501010112'),
            id_card_hash=sha256_hash('511324195501010112'),
            village_group='1组',
            status='normal',
        )
        r2 = Resident(
            name='合成李二改名',
            id_card_enc=key_holder.encrypt('511324195602020224'),
            id_card_hash=sha256_hash('511324195602020224'),
            village_group='2组',
            status='normal',
        )
        m1 = MedicalInsurance(
            payment_year=2026,
            name='合成张一',
            id_card_enc=key_holder.encrypt('511324195501010112'),
            id_card_hash=sha256_hash('511324195501010112'),
            insurance_type='medical',
            is_paid='是',
        )
        db.session.add_all([r1, r2, m1])
        db.session.commit()

    # 此时存在未关联记录且居民库非空 → 防遗忘只读横幅必须亮起（且未静默写库）
    st1 = client.get('/pension/retired/api/stats').get_json()['data']
    assert st1['need_relink_hint'] is True
    assert st1['linked'] == 0

    # 执行显式一键重关联
    relink = client.post('/pension/retired/api/relink').get_json()
    assert relink['success'] is True
    assert relink['data']['newly_linked'] == 1
    assert relink['data']['name_mismatch'] == 1
    assert relink['data']['medical_active'] == 1

    # 复查统计与脱敏导出
    st2 = client.get('/pension/retired/api/stats').get_json()['data']
    assert st2['linked'] == 1
    assert st2['medical_active'] == 1
    assert st2['anomaly'] == 2  # 1 条 17位异常 + 1 条 姓名不一致

    exp = client.get('/pension/retired/api/export')
    assert exp.status_code == 200
    assert 'spreadsheetml' in exp.content_type
    tpl = client.get('/pension/retired/api/template')
    assert tpl.status_code == 200


def test_pension_permission_isolation(isolated_app_factory):
    """验证 /pension/retired/ 自动复用 pension 权限位：无 pension.view 返回 403。"""
    app = isolated_app_factory()
    client = app.test_client()
    with app.app_context():
        role = Role(name='仅低保测试角色', permissions=json.dumps({'__schema_version__': 3, 'dibao.view': True}))
        db.session.add(role)
        db.session.flush()
        u = User(username='no_pension_user', password_hash='x', role_id=role.id)
        db.session.add(u)
        db.session.commit()
        with client.session_transaction() as sess:
            sess['user_id'] = u.id
            sess['username'] = u.username
            sess['role_id'] = u.role_id

    resp = client.get('/pension/retired/api/stats')
    assert resp.status_code == 403
