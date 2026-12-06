# -*- coding: utf-8 -*-
"""Patch 178 — 软表 V2 复杂表（原样表单画布 form_sheet / 超宽表 / .xls 合并感知）全链路回归测试。"""
import io
import json
from pathlib import Path

import openpyxl
import pytest

from models import DynamicRecord, DynamicTable, Resident, db
from utils.crypto import key_holder
from utils.softtable_layout import export_styled_table_xlsx
from utils.softtable_v2_parser import parse_workbook_v2

ROOT = Path(__file__).resolve().parent.parent
def _find_real_sample(*candidates):
    """实测样本定位：按候选路径顺序探测（作者侧沙箱/领导机项目数据目录）。"""
    for c in candidates:
        p = Path(c)
        if p.exists():
            return p
    return Path(candidates[0])  # 保持原 skipif 语义：首候选不存在即 skip

REAL_CHILD_XLSX = _find_real_sample(
    "/working_dir/c_7b5e8e59aadf5d00/user_uploaded_files/ttl=63d/user_uploaded/"
    "留守、困境儿童走访相关表册(1).xlsx",
    "D:/Desktop/项目数据/民政/儿童/留守、困境儿童走访相关表册(1).xlsx",
)
REAL_ASSIST_XLS = _find_real_sample(
    "/working_dir/c_7b5e8e59aadf5d00/user_uploaded_files/ttl=63d/user_uploaded/"
    "2026年残疾人辅具审批情况表 - 副本.xls",
    "D:/Desktop/项目数据/民政/残疾/2026年残疾人辅具审批情况表 - 副本.xls",
)


@pytest.fixture
def app(isolated_app_factory):
    a = isolated_app_factory()
    if not key_holder.is_initialized:
        key_holder.initialize("TestPass123!")
    return a


@pytest.fixture
def admin_client(app):
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["user_id"] = 1
        sess["username"] = "admin"
        sess["role"] = "admin"
    return client


def _build_synthetic_form_workbook_bytes() -> bytes:
    """构造含 3 个典型非结构化 Sheet（登记表单 + 带右侧附注走访表 + 照片页）的 .xlsx。"""
    wb = openpyxl.Workbook()

    # Sheet 1: 困境儿童基本信息表（密集合并 + 勾选框）
    ws1 = wb.active
    ws1.title = "困境儿童基本信息表"
    ws1.merge_cells("A1:H1")
    ws1["A1"] = "仪陇县困境儿童基本信息表"
    ws1.merge_cells("G2:H2")
    ws1["G2"] = "编号："
    ws1["A3"] = "姓名"
    ws1.merge_cells("B3:C3")
    ws1["D3"] = "性别"
    ws1["E3"] = "□男 □女"
    ws1["F3"] = "民族"
    ws1.merge_cells("G3:H5")
    ws1["G3"] = "近期免冠照片"
    ws1["A4"] = "身份证号"
    ws1.merge_cells("B4:F4")
    ws1["A5"] = "家庭住址"
    ws1.merge_cells("B5:F5")
    ws1["A6"] = "困境类型"
    ws1.merge_cells("B6:H6")
    ws1["B6"] = "□孤儿 □事实无人抚养儿童 □重病 □重残 □其他"
    ws1["A7"] = "监护人姓名"
    ws1.merge_cells("B7:C7")
    ws1["D7"] = "联系电话"
    ws1.merge_cells("E7:H7")
    for r in range(8, 16):
        ws1.merge_cells(start_row=r, start_column=1, end_row=r, end_column=2)
        ws1.merge_cells(start_row=r, start_column=3, end_row=r, end_column=5)
        ws1.merge_cells(start_row=r, start_column=6, end_row=r, end_column=8)
        ws1.cell(row=r, column=1, value=f"家庭成员{r - 7}")
    ws1.merge_cells("A16:H16")
    ws1["A16"] = "填表日期：    年   月   日"

    # Sheet 2: 走访记录表（主表 A:H + 右侧漂浮附注 I3:K6）
    ws2 = wb.create_sheet("走访记录表")
    ws2.merge_cells("A1:H1")
    ws2["A1"] = "困境、留守儿童走访记录表"
    ws2["A2"] = "姓名"
    ws2.merge_cells("B2:C2")
    ws2["D2"] = "走访时间"
    ws2.merge_cells("E2:H2")
    ws2["A3"] = "走访内容"
    ws2.merge_cells("B3:H6")
    ws2.merge_cells("I3:K6")
    ws2["I3"] = "填表说明：原则上每季度走访不少于1次，填写具体情况。"
    ws2["A7"] = "是否异常"
    ws2.merge_cells("B7:H7")
    ws2["B7"] = "¨是  ¨否"

    # Sheet 3: 走访照片（整页单合并块）
    ws3 = wb.create_sheet("走访照片")
    ws3.merge_cells("A1:I30")
    ws3["A1"] = "走访照片"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _build_wide_2d_workbook_bytes(num_cols: int = 90) -> bytes:
    """构造超宽二维表（含第1行全行合并标题 + 第2行表头，列数 > 64，且首列为「序号」）。"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "超宽适老化台账"
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=num_cols)
    ws.cell(row=1, column=1, value="2026年超宽适老化改造问题台账")

    headers = ["序号", "姓名", "身份证号", "联系电话", "家庭住址"] + [
        f"改造项_{i}" for i in range(6, num_cols + 1)
    ]
    for ci, h in enumerate(headers, start=1):
        ws.cell(row=2, column=ci, value=h)
    row_vals = ["1", "张三", "511324195501011234", "13800138000", "秋收社区1组"] + [
        "1" if i % 10 == 0 else "" for i in range(6, num_cols + 1)
    ]
    for ci, v in enumerate(row_vals, start=1):
        ws.cell(row=3, column=ci, value=v)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_parse_form_sheet_and_mode_override():
    """非结构化表单与照片页自动识别为 form_sheet，且支持 mode_overrides 手动切换。"""
    raw = _build_synthetic_form_workbook_bytes()
    parsed = parse_workbook_v2("儿童走访表册.xlsx", io.BytesIO(raw))
    assert len(parsed["sheets"]) == 3

    s0, s1, s2 = parsed["sheets"]
    assert s0["mode"] == "form_sheet"
    assert s1["mode"] == "form_sheet"
    assert s2["mode"] == "form_sheet"

    # 4 锚点 + 1 隐藏 canvas_data，绝无「未命名列」
    for sh in (s0, s1, s2):
        tbl = sh["tables"][0]
        keys = [f["code"] for f in tbl["fields"]]
        labels = [f["display_name"] for f in tbl["fields"]]
        assert keys == [
            "form_code",
            "subject_name",
            "subject_id_card",
            "form_date",
            "canvas_data",
        ]
        assert all("未命名" not in lbl for lbl in labels)
        assert tbl["row_count"] == 1  # 初始 1 份空白底表
        assert tbl["layout"]["form_template"] is not None

    # 校验敏感锚点标记（R12）
    id_field = [f for f in s0["tables"][0]["fields"] if f["code"] == "subject_id_card"][0]
    assert id_field["sensitivity"] == "identity"

    # 校验合并单元格、右侧附注与照片页标记
    assert len(s0["tables"][0]["layout"]["form_template"]["merges"]) >= 10
    assert len(s1["tables"][0]["layout"]["form_template"].get("side_notes", [])) >= 1
    assert s2["tables"][0]["layout"]["form_template"].get("is_photo") is True

    # 手动强制切回 standard
    reparsed = parse_workbook_v2(
        "儿童走访表册.xlsx", io.BytesIO(raw), mode_overrides={"困境儿童基本信息表": "standard"}
    )
    assert reparsed["sheets"][0]["mode"] != "form_sheet"
    assert reparsed["sheets"][1]["mode"] == "form_sheet"


def test_wide_table_90_cols_no_truncation_and_export_no_fit_to_width():
    """90 列超宽二维表不截断（突破旧 64 列上限），标记 is_wide_table，导出不强行 fitToWidth=1。"""
    raw = _build_wide_2d_workbook_bytes(90)
    parsed = parse_workbook_v2("超宽台账.xlsx", io.BytesIO(raw))
    assert len(parsed["sheets"]) == 1
    sh = parsed["sheets"][0]
    assert sh["mode"] == "standard_titled"
    tbl = sh["tables"][0]
    assert len(tbl["fields"]) == 90
    assert tbl["fields"][-1]["display_name"] == "改造项_90"
    assert tbl["layout"].get("is_wide_table") is True
    assert len(tbl["layout"].get("col_px") or []) == 90

    # 验证导出不强制 fitToWidth=1 压成竖条
    headers = [f["display_name"] for f in tbl["fields"]]
    row_lists = [r if isinstance(r, list) else [r.get(f["code"], "") for f in tbl["fields"]] for r in tbl["rows"]]
    out_buf = export_styled_table_xlsx(
        headers,
        row_lists,
        tbl["layout"],
        table_name="超宽适老化台账",
    )
    wb_out = openpyxl.load_workbook(io.BytesIO(out_buf))
    ws_out = wb_out.active
    assert ws_out.max_column == 90
    assert ws_out.page_setup.fitToWidth != 1


def test_form_sheet_e2e_api_r12_autofill_and_styled_export(app, admin_client):
    """端到端：upload-v2 -> reparse-v2(mode_overrides) -> create-batch -> SSR -> form-save(R12) -> autofill -> styled/group export。"""
    raw = _build_synthetic_form_workbook_bytes()

    # 1. 上传解析
    up = admin_client.post(
        "/dynatable/api/upload-v2",
        data={"file": (io.BytesIO(raw), "儿童走访表册.xlsx")},
        content_type="multipart/form-data",
    )
    assert up.status_code == 200
    up_json = up.get_json()
    assert up_json["success"] is True
    token = up_json["data"]["token"]
    sheets_meta = up_json["data"]["sheets"]
    assert len(sheets_meta) == 3
    assert all(s["mode"] == "form_sheet" for s in sheets_meta)

    # 2. mode_overrides 重解析切换再切回
    rp1 = admin_client.post(
        "/dynatable/api/reparse-v2",
        json={"token": token, "mode_overrides": {"困境儿童基本信息表": "standard"}},
    )
    assert rp1.status_code == 200
    assert rp1.get_json()["data"]["sheets"][0]["mode"] != "form_sheet"

    rp2 = admin_client.post(
        "/dynatable/api/reparse-v2",
        json={"token": token, "mode_overrides": {"困境儿童基本信息表": "form_sheet"}},
    )
    assert rp2.status_code == 200
    assert rp2.get_json()["data"]["sheets"][0]["mode"] == "form_sheet"

    # 3. 批量创建软表
    latest_sheets = rp2.get_json()["data"]["sheets"]
    batch_items = []
    for si, sh in enumerate(latest_sheets):
        for ti, tbl in enumerate(sh["tables"]):
            batch_items.append({
                "sheet_name": sh["sheet_name"],
                "table_idx": ti,
                "code": f"child_form_v2_{si}",
                "name": sh["sheet_name"],
            })
    cb = admin_client.post(
        "/dynatable/api/create-batch",
        json={
            "token": token,
            "module_key": "dynatable",
            "group_name": "儿童走访表册",
            "items": batch_items,
        },
    )
    assert cb.status_code == 200, cb.get_json()
    cb_json = cb.get_json()
    assert cb_json["success"] is True
    created = cb_json["data"]["created"]
    assert len(created) == 3
    code0 = created[0]["code"]

    # 4. SSR 列表页注入 layoutMode: "form_sheet"
    page = admin_client.get(f"/dynatable/t/{code0}")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert '"form_sheet"' in html

    # 获取初始空白记录 ID
    rec_resp = admin_client.get(f"/dynatable/api/t/{code0}/records")
    assert rec_resp.status_code == 200
    items = rec_resp.get_json()["data"]
    assert len(items) == 1
    rid = items[0]["id"]

    # 5. 画布保存（单元格 + 勾选框 + 4 锚点，含明文身份证号触发 R12 加密/脱敏）
    plain_id = "511324201506081234"
    save_resp = admin_client.post(
        f"/dynatable/api/t/{code0}/record/{rid}/form-save",
        json={
            "form_code": "KJ-2026-001",
            "form_date": "2026-05-01",
            "cells": {
                "3:2": "王小明",
                "4:2": plain_id,
                "5:2": "秋收社区3组12号",
            },
            "checks": {
                "3:5:0": True,  # □男 -> ☑男
                "6:2:1": True,  # □事实无人抚养儿童 -> ☑事实无人抚养儿童
            },
        },
    )
    assert save_resp.status_code == 200
    assert save_resp.get_json()["success"] is True

    # 验证 R12 落盘加密：DynamicRecord.data_json 绝无明文身份证号，digest 已生成
    with app.app_context():
        rec_db = db.session.get(DynamicRecord, rid)
        assert plain_id not in (rec_db.data or "")
        assert rec_db.digest
        stored_data = json.loads(rec_db.data)
        assert stored_data.get("subject_name") == "王小明"
        assert stored_data.get("form_code") == "KJ-2026-001"
        canvas_obj = json.loads(stored_data.get("canvas_data", "{}"))
        assert canvas_obj["cells"]["4:2"] != plain_id
        assert "*" in canvas_obj["cells"]["4:2"]

    # 验证列表查询返回脱敏身份证号
    rec_resp2 = admin_client.get(f"/dynatable/api/t/{code0}/records")
    row0 = rec_resp2.get_json()["data"][0]
    row0_data = row0.get("data") if isinstance(row0.get("data"), dict) else row0
    assert row0_data["subject_name"] == "王小明"
    assert row0_data["subject_id_card"] != plain_id
    assert "*" in row0_data["subject_id_card"]

    # 6. 一键回填居民信息到当前画布份
    with app.app_context():
        res = Resident(
            name="李小红",
            gender="女",
            village_group="2组",
            address="秋收社区2组8号",
        )
        res.id_card = "511324201608094321"
        res.phone = "13900139000"
        db.session.add(res)
        db.session.commit()
        res_id = res.id

    af_resp = admin_client.post(
        f"/dynatable/api/t/{code0}/record/{rid}/autofill",
        json={"resident_id": res_id},
    )
    assert af_resp.status_code == 200
    assert af_resp.get_json()["success"] is True

    with app.app_context():
        rec_db2 = db.session.get(DynamicRecord, rid)
        assert "511324201608094321" not in (rec_db2.data or "")
        d2 = json.loads(rec_db2.data)
        assert d2.get("subject_name") == "李小红"

    # 7. 单表原样导出（校验合并单元格 + 写入值 + ☑勾选）
    exp = admin_client.get(f"/dynatable/api/t/{code0}/export?styled=1")
    assert exp.status_code == 200
    wb_exp = openpyxl.load_workbook(io.BytesIO(exp.data))
    ws_exp = wb_exp.active
    assert len(ws_exp.merged_cells.ranges) >= 10
    assert "☑" in str(ws_exp["E3"].value or "")
    assert "☑" in str(ws_exp["B6"].value or "")
    assert "秋收社区" in str(ws_exp["B5"].value or "")

    # 8. 整本导出（3 个 Sheet 原样合并完整）
    with app.app_context():
        tbl = DynamicTable.query.filter_by(code=code0).first()
        group_name = tbl.group_name
    gexp = admin_client.get(f"/dynatable/api/group/{group_name}/export")
    assert gexp.status_code == 200
    wb_g = openpyxl.load_workbook(io.BytesIO(gexp.data))
    assert len(wb_g.sheetnames) == 3
    assert len(wb_g.worksheets[0].merged_cells.ranges) >= 10
    assert len(wb_g.worksheets[2].merged_cells.ranges) >= 1


@pytest.mark.skipif(not REAL_CHILD_XLSX.exists(), reason="实测儿童表册附件仅在本地沙箱存在")
def test_real_uploaded_child_visit_workbook():
    """使用用户真实上传的《留守、困境儿童走访相关表册(1).xlsx》验证 4 个 Sheet 全部精准识别。"""
    parsed = parse_workbook_v2(
        REAL_CHILD_XLSX.name, io.BytesIO(REAL_CHILD_XLSX.read_bytes())
    )
    assert len(parsed["sheets"]) == 4
    for sh in parsed["sheets"]:
        assert sh["mode"] == "form_sheet", f"{sh['sheet_name']} 应识别为 form_sheet"
        tbl = sh["tables"][0]
        assert all("未命名" not in f["display_name"] for f in tbl["fields"])
        assert tbl["row_count"] == 1

    # 校验合并单元格与右侧附注、照片页
    assert len(parsed["sheets"][0]["tables"][0]["layout"]["form_template"]["merges"]) >= 50
    assert len(parsed["sheets"][1]["tables"][0]["layout"]["form_template"]["merges"]) >= 75
    assert len(parsed["sheets"][1]["tables"][0]["layout"]["form_template"].get("side_notes", [])) >= 1
    assert len(parsed["sheets"][2]["tables"][0]["layout"]["form_template"].get("side_notes", [])) >= 1
    assert parsed["sheets"][3]["tables"][0]["layout"]["form_template"].get("is_photo") is True


@pytest.mark.skipif(not REAL_ASSIST_XLS.exists(), reason="实测辅具 .xls 附件仅在本地沙箱存在")
def test_real_uploaded_assist_xls_wide_table():
    """使用用户真实上传的《2026年残疾人辅具审批情况表 - 副本.xls》验证 .xls 合并感知与 33 列超宽识别。"""
    parsed = parse_workbook_v2(
        REAL_ASSIST_XLS.name, io.BytesIO(REAL_ASSIST_XLS.read_bytes())
    )
    assert len(parsed["sheets"]) == 1
    sh = parsed["sheets"][0]
    assert sh["mode"] == "standard_titled"
    tbl = sh["tables"][0]
    assert len(tbl["fields"]) == 33
    assert tbl["layout"].get("is_wide_table") is True
    assert tbl["fields"][0]["display_name"] == "序号"


def test_frontend_1to1_prototype_contracts():
    """校验前端模板/JS/CSS 与已确认的 ADR-022 交互原型 1:1 契约钩子。"""
    upload_js = (ROOT / "static/js/pages/dynatable_v2_upload.js").read_text(encoding="utf-8")
    a4_js = (ROOT / "static/js/pages/dynatable_a4_view.js").read_text(encoding="utf-8")
    list_js = (ROOT / "static/js/pages/dynatable_list.js").read_text(encoding="utf-8")
    wb_html = (ROOT / "templates/components/roster/_softtable_workbench.html").read_text(encoding="utf-8")
    list_html = (ROOT / "templates/dynatable/list.html").read_text(encoding="utf-8")
    css = (ROOT / "static/css/pages/dynatable_v2.css").read_text(encoding="utf-8")

    # Step 2 上传分流闸门
    assert "data-mode-override" in upload_js
    assert "/api/reparse-v2" in upload_js
    assert "canvas_data" in upload_js

    # A4 原样表单画布 + 超宽表横滚展开条
    assert "renderFormSheetA4" in a4_js
    assert "/form-save" in a4_js
    assert "dtV2WideNoticeBar" in a4_js and "dtV2WideNoticeBar" in wb_html
    assert "dtV2BtnToggleWide" in a4_js and "dtV2BtnToggleWide" in wb_html
    assert "is-wide-expanded" in a4_js and "is-wide-expanded" in css
    assert "dtv2-form-table" in a4_js and "dtv2-form-table" in css

    # 列表页去双序号 + form_sheet 隐藏 canvas_data
    assert "hasSeqField" in list_js
    assert "canvas_data" in list_js
    assert "layoutMode" in list_html
