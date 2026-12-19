# -*- coding: utf-8 -*-
"""Patch 192G 回归测试：生产表头「缴费状态」映射 + 全站是非值归一化 + 导入未识别表头告警 + 全站下拉筛选自动刷新。"""
import io
import os
import sys
from pathlib import Path

import openpyxl

from utils.header_aliases import DOMAIN_ALIASES, normalize_yes_no
from utils import medical_field_catalog as mfc
from routes.medical_insurance import _med_inspect_headers, _normalize_med_raw_row

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def test_normalize_yes_no_variants():
    for v in ("是", "已缴", "已缴费", "已交", "已缴纳", "正常缴费", "已认证", "有", "在", "true", "YES", "1", "✓"):
        assert normalize_yes_no(v) == "是", f"Expected 是 for {v!r}"
    for v in ("否", "未缴", "未缴费", "未交", "未缴纳", "欠费", "未认证", "待认证", "无", "不在", "false", "NO", "0", "×"):
        assert normalize_yes_no(v) == "否", f"Expected 否 for {v!r}"
    assert normalize_yes_no("") == ""
    assert normalize_yes_no(None, default="否") == "否"
    assert normalize_yes_no("手工新增", default="手工新增") == "手工新增"


def test_medical_production_14_headers_zero_unknown_and_paid_normalized():
    prod_headers = [
        "所在组", "姓名", "身份证号", "性别", "联系电话", "缴费年度",
        "人员类型", "缴费状态", "居民医保参保状态", "退休性质",
        "医保类别", "是否本地户籍", "户籍住址", "备注",
    ]
    res = _med_inspect_headers(prod_headers, {"insurance_type": "resident"})
    assert res["unknown_headers"] == [], f"Unexpected unknown headers: {res['unknown_headers']}"

    l2k = mfc.label_to_key_map("resident")
    l2k["保险类型"] = "insurance_type"
    l2k["医保类别"] = "insurance_type"

    paid_row = _normalize_med_raw_row(
        {
            "姓名": "测试已缴",
            "身份证号": "511324199001011234",
            "缴费年度": "2027",
            "缴费状态": "已缴费",
            "是否本地户籍": "是",
            "医保类别": "居民医保",
        },
        l2k,
        "resident",
    )
    assert paid_row["is_paid"] == "是"
    assert paid_row["is_local_hukou"] == "是"
    assert paid_row["insurance_type"] == "resident"

    unpaid_row = _normalize_med_raw_row(
        {
            "姓名": "测试未缴",
            "身份证号": "511324199001015678",
            "缴费年度": "2027",
            "缴费状态": "未缴费",
            "是否本地户籍": "否",
            "医保类别": "居民医保",
        },
        l2k,
        "resident",
    )
    assert unpaid_row["is_paid"] == "否"
    assert unpaid_row["is_local_hukou"] == "否"


def test_death_report_domain_aliases_cover_production_headers():
    dr = DOMAIN_ALIASES.get("death_report", {})
    for col in (
        "编号", "姓名", "身份证号码", "户籍地址", "死亡时间",
        "社会保障类型", "对象类型", "上报时间", "上报给谁", "上报单位",
        "监护人姓名", "监护人身份证号", "监护人电话", "安葬方式", "葬于地址",
    ):
        assert col in dr, f"death_report alias missing {col}"


def test_frontend_auto_filter_and_unknown_headers_warning_contract():
    spa_js = (ROOT / "static/js/spa.js").read_text(encoding="utf-8")
    dbi_js = (ROOT / "static/js/pages/domain_batch_import.js").read_text(encoding="utf-8")

    assert "change.scToolbarAutoFilter" in spa_js
    assert ".sc-toolbar select" in spa_js
    assert "ud.unknown_headers" in dbi_js
    assert "未识别" in dbi_js
    assert "_scHasOwnChangeHandler" in spa_js, "缺已有 change 处理器去重保护（防双请求）"
    assert "sim-unknown-warn" in dbi_js


def _make_client(tmp_path, monkeypatch):
    import config
    from app import create_app
    from models import User, db
    from utils.crypto import generate_salt, key_holder

    if not key_holder.is_initialized:
        key_holder.initialize('p192g-test', salt=generate_salt())
    db_uri = f'sqlite:///{tmp_path}/t192g.db'
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(config, 'TEMP_DIR', str(tmp_path / 'temp'))
    monkeypatch.setattr(config.Config, 'UPLOAD_FOLDER', str(tmp_path / 'uploads'))
    monkeypatch.setattr(config.Config, 'SQLALCHEMY_DATABASE_URI', db_uri)
    os.makedirs(tmp_path / 'uploads', exist_ok=True)
    os.makedirs(tmp_path / 'temp', exist_ok=True)

    application = create_app({'TESTING': True, 'SQLALCHEMY_DATABASE_URI': db_uri})
    with application.app_context():
        db.create_all()
        admin = User.query.filter_by(username='admin').first()
        admin_id = admin.id

    client = application.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = admin_id
        sess['username'] = 'admin'
        sess['role'] = 'admin'
    return application, client


def _xlsx_bytes(headers, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_death_report_import_16_columns_and_unknown_headers(tmp_path, monkeypatch):
    application, client = _make_client(tmp_path, monkeypatch)
    from models import DeathReport, db
    from routes.death_report import DEATH_REPORT_HEADERS, _decrypt

    headers = list(DEATH_REPORT_HEADERS)
    headers.insert(5, '死亡时间')   # 生产原表第 6 列「死亡时间（主表原值）」重复表头
    headers.append('外星列')
    rows = [
        [1, '张三', '511324195001011234', '石垭村二组', '2026-01-02',
         '主表原值',
         '城乡居民', '低保户', '2026-01-03 09:30', '民政办', '石垭社区',
         '张小明', '511324198001011234', '13800000001', '火葬', '公墓A区', '无', '多余'],
        [2, '李四', '', '石垭村三组', '2026-02-03',
         '',
         '', '', '', '', '', '', '', '', '', '', '无身份证', '多余'],
    ]
    payload = _xlsx_bytes(headers, rows)
    resp = client.post(
        '/death-report/api/import',
        data={'file': (io.BytesIO(payload), '整合表-死亡上报业务数据.xlsx')},
        content_type='multipart/form-data',
    ).get_json()
    assert resp['success'] is True, resp
    assert resp['data']['imported'] == 2, resp
    assert resp['data']['unknown_headers'] == ['外星列'], resp

    with application.app_context():
        dr = DeathReport.query.filter_by(deceased_name='张三').first()
        assert dr is not None
        assert dr.social_security_type == '城乡居民'
        assert dr.person_type == '低保户'
        assert dr.report_to == '民政办'
        assert dr.report_unit == '石垭社区'
        assert dr.guardian_name == '张小明'
        assert _decrypt(dr, 'guardian_id_card') == '511324198001011234'
        assert _decrypt(dr, 'guardian_phone') == '13800000001'
        assert dr.burial_method == '火葬'
        assert dr.burial_address == '公墓A区'
        assert dr.report_time.strftime('%Y-%m-%d %H:%M') == '2026-01-03 09:30'

    # 重导同文件 → 更新而非重复插入
    resp2 = client.post(
        '/death-report/api/import',
        data={'file': (io.BytesIO(payload), '整合表-死亡上报业务数据.xlsx')},
        content_type='multipart/form-data',
    ).get_json()
    assert resp2['data']['updated'] == 2, resp2
    with application.app_context():
        assert DeathReport.query.count() == 2


def test_death_report_export_16_columns(tmp_path, monkeypatch):
    application, client = _make_client(tmp_path, monkeypatch)
    from routes.death_report import DEATH_REPORT_HEADERS

    resp = client.post('/death-report/api/export', json={
        'year': '2026', 'month': '01', 'rows': [{
            'name': '张三', 'id_card': '511324195001011234',
            'address': '石垭村二组', 'death_date': '2026-01-02',
            'social_security_type': '城乡居民', 'person_type': '低保户',
            'report_time': '2026-01-03', 'report_to': '民政办',
            'report_unit': '石垭社区', 'guardian_name': '张小明',
            'guardian_id_card': '511324198001011234', 'guardian_phone': '13800000001',
            'burial_method': '火葬', 'burial_address': '公墓A区', 'remark': '无',
        }],
    })
    assert resp.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(resp.data))
    header_row = [c.value for c in wb.active[3]]
    assert header_row == DEATH_REPORT_HEADERS


def test_import_entries_normalize_yes_no(tmp_path, monkeypatch):
    application, client = _make_client(tmp_path, monkeypatch)
    from models import Dibao, Disabled, MedicalInsurance, OrganizationMember, Resident, Youshu, db
    from routes.dibao import _upsert_dibao_from_dict
    from routes.disabled import _upsert_disabled_from_dict
    from routes.pension import _rp_batch_row_handler
    from routes.youshu import _upsert_youshu_from_dict
    from utils.import_engine import apply_resident_row
    from utils import medical_field_catalog as mfc
    import json

    with application.app_context():
        _upsert_dibao_from_dict({
            '成员姓名': '低保归一', '成员身份证号': '511324195001011234',
            '是否户主': 'YES', '是否死亡成员': 'NO',
        })
        db.session.flush()
        d = Dibao.query.filter_by(name='低保归一').first()
        assert d.is_head == '是' and d.is_deceased == '否'

        _upsert_disabled_from_dict({
            '姓名': '残疾归一', '身份证号': '511324195001011235',
            '是否目测评定': 'YES', '视力是否目测评定': 'NO',
        })
        db.session.flush()
        di = Disabled.query.filter_by(name='残疾归一').first()
        ext = json.loads(di.ext_data or '{}')
        assert ext.get('is_visual_eval') == '是'
        assert ext.get('eval_vision') == '否'

        _upsert_youshu_from_dict({
            'name': '优抚归一', 'id_card': '511324195001011236',
            'is_deceased': 'YES',
        })
        db.session.flush()
        y = Youshu.query.filter_by(name='优抚归一').first()
        assert y.is_deceased == '是'

        ctx = {
            'label_to_key': mfc.pension_label_to_key_map(),
            'import_batch': '192G测试批次',
        }
        _rp_batch_row_handler({
            '姓名': '农保归一', '身份证号': '511324195001011237',
            '缴费年度': 2026, '缴费状态': '已缴费', '是否本地户籍': 'YES',
        }, ctx)
        db.session.flush()
        m = MedicalInsurance.query.filter_by(name='农保归一').first()
        assert m.is_paid == '是'
        assert mfc.read_ext_data(m.ext_data).get('is_local_hukou') == '是'

        r = Resident(name='居民归一', id_card_hash='h-test')
        db.session.add(r)
        apply_resident_row(r, {
            'name': '居民归一', 'id_card': '511324195001011238',
            'is_local': 'YES', 'is_dibao': '1', 'is_disabled': 'NO',
            'is_retired': '未退休', 'is_party_member': '是',
        }, created=True, policy='update_non_empty', hh_state={})
        assert (r.is_local, r.is_dibao, r.is_disabled, r.is_retired, r.is_party_member) == \
            ('是', '是', '否', '否', '是')

        db.session.rollback()


def test_militia_import_normalizes_yes_no_extra(tmp_path, monkeypatch):
    application, client = _make_client(tmp_path, monkeypatch)
    from models import OrganizationMember, db
    import json

    payload = _xlsx_bytes(
        ['姓名', '身份证号', '联系电话', '是否为退役军人', '是否为“两委”成员'],
        [['民兵归一', '511324195001011239', '13800000002', 'YES', 'NO']],
    )
    resp = client.post(
        '/organization/api/import-militia',
        data={
            'file': (io.BytesIO(payload), '普通民兵花名册.xlsx'),
            'org_type': '普通民兵',
        },
        content_type='multipart/form-data',
    ).get_json()
    assert resp['success'] is True, resp
    with application.app_context():
        m = OrganizationMember.query.filter_by(name='民兵归一').first()
        extra = json.loads(m.extra_info or '{}')
        assert extra.get('是否为退役军人') == '是'
        assert extra.get('是否为“两委”成员') == '否'


def test_retired_import_source_uses_normalizer():
    src = (ROOT / 'routes/pension_retired.py').read_text(encoding='utf-8')
    assert 'normalize_yes_no' in src
    assert "snap_in_resident = normalize_yes_no" in src
    assert "snap_in_medical = normalize_yes_no" in src
