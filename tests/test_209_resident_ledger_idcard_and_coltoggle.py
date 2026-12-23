# -*- coding: utf-8 -*-
"""Patch 209 回归测试：居民台账去户主姓名、备注展示、身份证宽容入库标错、空号防重与列选择修复。"""
import io
import openpyxl
import pytest


def _make_app(tmp_path, monkeypatch):
    db_path = str(tmp_path / "shucun.db")
    import config
    monkeypatch.setenv("SHUCUN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SHUCUN_DB_PATH", db_path)
    monkeypatch.setenv("SHUCUN_UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setenv("SHUCUN_BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setenv("SHUCUN_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("SHUCUN_TEMP_DIR", str(tmp_path / "temp"))
    monkeypatch.setenv("SHUCUN_DEVICE_ADMISSION", "0")
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(config.Config, "SQLALCHEMY_DATABASE_URI",
                        f"sqlite:///{db_path}?check_same_thread=False")
    for d in ("uploads", "backups", "logs", "temp", "data"):
        (tmp_path / d).mkdir(parents=True, exist_ok=True)
    from app import create_app
    application = create_app()
    application.config["TESTING"] = True
    from utils.crypto import key_holder
    if not key_holder.is_initialized:
        key_holder.initialize("test-passphrase-209", iterations=1000)
    return application


def _admin_client(app):
    from models import User
    c = app.test_client()
    with app.app_context():
        uid = User.query.filter_by(username="admin").first().id
    with c.session_transaction() as s:
        s["user_id"] = uid
        s["username"] = "admin"
    return c


def _make_xlsx_bytes(headers, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def test_patch209_import_remark_invalid_id_and_empty_dedup(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch)
    c = _admin_client(app)

    headers = [
        "户号", "姓名", "身份证号", "性别", "民族", "与户主关系",
        "联系电话", "住址", "所在组", "是否本地", "备注",
    ]
    rows = [
        # 1. 合法 18 位身份证 + 备注
        ["H0001", "张合法", "110101199001011237", "男", "汉族", "户主", "13800000001", "一街1号", "1组", "是", "正常户主备注"],
        # 2. GB 11643 校验位错误 + 备注（应入库并标错，保留原备注）
        ["H0001", "张错位", "110101199001011234", "女", "汉族", "妻", "13800000002", "一街1号", "1组", "是", "原表备注：末位待公安核实"],
        # 3. 15 位旧号 + 备注（应入库并标错）
        ["H0002", "李旧号", "110101900101123", "男", "汉族", "户主", "13800000003", "一街2号", "1组", "是", "老一代15位证号"],
        # 4. 身份证为空 + 备注（应入库并标错，且 id_card_hash 为 NULL）
        ["H0003", "王缺号", "", "女", "汉族", "户主", "13800000004", "一街3号", "1组", "是", "待补录身份证"],
    ]

    buf1 = _make_xlsx_bytes(headers, rows)
    r1 = c.post("/resident/api/import", data={
        "file": (buf1, "test_p209_v1.xlsx"),
        "mode": "overwrite",
    }, content_type="multipart/form-data")
    assert r1.status_code == 200
    d1 = r1.get_json()
    assert d1["success"] is True, d1
    assert d1["data"]["imported"] == 4
    assert d1["data"]["failed"] == 0

    # 检查 KPI 看板统计「身份证错误」= 3
    st = c.get("/resident/api/stats").get_json()
    assert st["success"] is True
    assert st["data"]["id_card_error_count"] == 3

    # 检查 /resident/api/list 返回 remark 非空，且 id_card_invalid=1 精准筛出 3 人
    lst_all = c.get("/resident/api/list?limit=50").get_json()["data"]["data"]
    by_name = {x["name"]: x for x in lst_all}
    assert by_name["张合法"]["remark"] == "正常户主备注"
    assert by_name["张合法"]["id_card_invalid"] is False
    assert by_name["张错位"]["remark"] == "原表备注：末位待公安核实"
    assert by_name["张错位"]["id_card_invalid"] is True
    assert "校验位" in by_name["张错位"]["id_card_issue"]
    assert by_name["王缺号"]["remark"] == "待补录身份证"
    assert by_name["王缺号"]["id_card_invalid"] is True

    lst_err = c.get("/resident/api/list?id_card_invalid=1&limit=50").get_json()["data"]["data"]
    assert len(lst_err) == 3
    assert {x["name"] for x in lst_err} == {"张错位", "李旧号", "王缺号"}

    # 覆盖更新模式再次导入修改备注后的空身份证行：按（姓名+户号）唯一命中更新，绝不产生重复行
    rows_v2 = [
        ["H0003", "王缺号", "", "女", "汉族", "户主", "13800000004", "一街3号", "1组", "是", "二次覆盖更新备注"],
    ]
    buf2 = _make_xlsx_bytes(headers, rows_v2)
    r2 = c.post("/resident/api/import", data={
        "file": (buf2, "test_p209_v2.xlsx"),
        "mode": "overwrite",
    }, content_type="multipart/form-data")
    assert r2.status_code == 200
    d2 = r2.get_json()
    assert d2["success"] is True, d2
    assert d2["data"]["imported"] == 0
    assert d2["data"]["updated"] == 1

    lst_after = c.get("/resident/api/list?limit=50").get_json()["data"]["data"]
    assert len(lst_after) == 4
    wang = [x for x in lst_after if x["name"] == "王缺号"][0]
    assert wang["remark"] == "二次覆盖更新备注"


def test_patch209_list_html_no_household_name_and_coltoggle_fixed(tmp_path, monkeypatch):
    from pathlib import Path
    html = Path("templates/resident/list.html").read_text(encoding="utf-8")
    detail_block = html.split('id="detailHead"')[1].split('</tr>')[0]
    assert "户主姓名" not in detail_block
    assert 'data-kpi="id_card_error"' in html

    js = Path("static/js/pages/resident_list.js").read_text(encoding="utf-8")
    assert "headRow: '#detailHead'" in js
    assert "headRow: '#householdHead'" in js
    app_js = Path("static/js/app.js").read_text(encoding="utf-8")
    assert "opts.headRow" in app_js


def test_patch209_empty_id_ambiguous_refuses_overwrite(tmp_path, monkeypatch):
    """库内存在两条同名同址无身份证记录时，覆盖导入必须拒绝盲覆。"""
    app = _make_app(tmp_path, monkeypatch)
    c = _admin_client(app)
    from models import db, Resident
    with app.app_context():
        for i in range(2):
            r = Resident(
                name="陈同名",
                id_card="",
                id_card_enc=None,
                id_card_hash=None,
                id_card_invalid=True,
                id_card_issue="身份证号为空",
                village_group="3组",
                address="三街9号",
                remark=f"原始备注{i}",
            )
            db.session.add(r)
        db.session.commit()

    headers = ["户号", "姓名", "身份证号", "性别", "民族", "与户主关系", "住址", "所在组", "是否本地", "备注"]
    rows = [["", "陈同名", "", "男", "汉族", "", "三街9号", "3组", "否", "企图覆盖的备注"]]
    buf = _make_xlsx_bytes(headers, rows)
    resp = c.post("/resident/api/import", data={
        "file": (buf, "test_p209_ambiguous.xlsx"),
        "mode": "overwrite",
    }, content_type="multipart/form-data")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["data"]["updated"] == 0
    assert data["data"]["imported"] == 0
    assert data["data"]["failed"] >= 1
    with app.app_context():
        rs = Resident.query.filter_by(name="陈同名").all()
        assert len(rs) == 2
        assert {r.remark for r in rs} == {"原始备注0", "原始备注1"}


def test_patch209_manual_correct_invalid_id_clears_flag(tmp_path, monkeypatch):
    """手工把异常证件号改为合法 18 位后保存：放行、清除异常标记并阻止撞号。"""
    app = _make_app(tmp_path, monkeypatch)
    c = _admin_client(app)

    from models import db, Resident
    from utils.crypto import key_holder, sha256_hash
    invalid_id = "110101199001011234"
    with app.app_context():
        row = Resident(
            name="待修正",
            household_name="待修正户",
            source="导入",
            id_card_invalid=True,
            id_card_issue="身份证校验位不正确（GB 11643）",
            id_card_enc=key_holder.encrypt(invalid_id),
            id_card_hash=sha256_hash(invalid_id),
        )
        db.session.add(row)
        db.session.commit()
        rid = row.id

    r2 = c.post("/resident/api/save", data={
        "id": rid,
        "id_card": "110101199001011237",
    }).get_json()
    assert r2["success"] is True, r2

    with app.app_context():
        row = Resident.query.get(rid)
        assert row.id_card_invalid is False
        assert row.id_card_issue == ""
        assert key_holder.decrypt(row.id_card_enc) == "110101199001011237"

    # 合法身份证仍保持不可修改，且异常号修正时不能撞到已有居民的证件号。
    r3 = c.post("/resident/api/save", data={
        "name": "已占用",
        "id_card": "110101199001011237",
        "household_name": "已占用户",
    }).get_json()
    assert r3["success"] is True
    with app.app_context():
        row = Resident(
            name="待撞号",
            household_name="待撞号户",
            source="导入",
            id_card_invalid=True,
            id_card_issue="身份证校验位不正确（GB 11643）",
            id_card_enc=key_holder.encrypt(invalid_id),
            id_card_hash=sha256_hash(invalid_id),
        )
        db.session.add(row)
        db.session.commit()
        rid_dup = row.id
    r5 = c.post("/resident/api/save", data={
        "id": rid_dup,
        "id_card": "110101199001011237",
    }).get_json()
    assert r5["success"] is False
    assert "已被居民" in r5["msg"]

    r6 = c.post("/resident/api/save", data={
        "id": rid,
        "id_card": "110101199001011245",
    }).get_json()
    assert r6["success"] is False
    assert r6["msg"] == "居民身份证号不可修改"
