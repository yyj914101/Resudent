# -*- coding: utf-8 -*-
"""Patch 192D 回归测试：全站 Excel / Word A4 防撑爆底座 + 证明开具与台账打印补齐。"""
from pathlib import Path
from openpyxl import Workbook
from docx import Document
from docx.shared import Inches, Mm

from utils.a4_print_setup import (
    apply_excel_a4_setup,
    apply_workbook_a4_setup,
    ensure_docx_a4_guard,
)

ROOT = Path(__file__).resolve().parent.parent


def test_excel_a4_narrow_portrait_and_headers():
    wb = Workbook()
    ws = wb.active
    ws.append(["序号", "姓名", "性别", "联系电话"])
    ws.append([1, "张三", "男", "13800138000"])

    apply_workbook_a4_setup(wb)

    assert int(ws.page_setup.paperSize) == int(ws.PAPERSIZE_A4)
    assert ws.page_setup.orientation == ws.ORIENTATION_PORTRAIT
    assert ws.sheet_properties.pageSetUpPr.fitToPage is True
    assert ws.page_setup.fitToWidth == 1
    assert ws.page_setup.fitToHeight == 0
    assert ws.print_title_rows in ("1:1", "$1:$1")
    assert ws.print_options.horizontalCentered is True
    assert ws["B2"].alignment.wrap_text is True


def test_excel_a4_wide_landscape_and_col_clamp():
    wb = Workbook()
    ws = wb.active
    headers = [f"字段{i}" for i in range(1, 11)]
    ws.append(headers)
    ws.append(["超长备注说明文本" * 20] + ["数据"] * 9)

    apply_excel_a4_setup(ws)

    assert int(ws.page_setup.paperSize) == int(ws.PAPERSIZE_A4)
    assert ws.page_setup.orientation == ws.ORIENTATION_LANDSCAPE
    assert ws.sheet_properties.pageSetUpPr.fitToPage is True
    assert ws.page_setup.fitToWidth == 1
    assert ws.page_setup.fitToHeight == 0
    assert ws.column_dimensions["A"].width <= 34.0
    assert ws["A2"].alignment.wrap_text is True


def test_docx_a4_guard_portrait_and_oversized_table():
    doc = Document()
    sec = doc.sections[0]
    sec.page_width = Inches(8.5)
    sec.page_height = Inches(11.0)
    sec.left_margin = Mm(4)
    sec.right_margin = Mm(50)

    tbl = doc.add_table(rows=2, cols=4)
    for col in tbl.columns:
        col.width = Mm(80)

    ensure_docx_a4_guard(doc)

    assert abs(sec.page_width.mm - 210.0) < 1.0
    assert abs(sec.page_height.mm - 297.0) < 1.0
    assert 7.5 <= sec.left_margin.mm <= 38.5
    assert 7.5 <= sec.right_margin.mm <= 38.5
    assert tbl.autofit is True

    printable_emu = int(sec.page_width) - int(sec.left_margin) - int(sec.right_margin)
    total_table_w = sum(int(col.width) for col in tbl.columns if col.width)
    assert total_table_w <= printable_emu + 2000


def test_docx_a4_guard_landscape():
    doc = Document()
    sec = doc.sections[0]
    sec.page_width = Inches(11.0)
    sec.page_height = Inches(8.5)

    ensure_docx_a4_guard(doc)

    assert abs(sec.page_width.mm - 297.0) < 1.0
    assert abs(sec.page_height.mm - 210.0) < 1.0


def test_helpers_and_routes_hook_excel_a4_setup():
    helpers_text = (ROOT / "utils/helpers.py").read_text(encoding="utf-8")
    assert helpers_text.count("apply_workbook_a4_setup(") >= 3

    expected_routes = [
        "routes/care.py",
        "routes/dibao.py",
        "routes/disabled.py",
        "routes/elder_subsidy.py",
        "routes/election.py",
        "routes/mediation.py",
        "routes/medical_insurance.py",
        "routes/party.py",
        "routes/report.py",
        "routes/safety.py",
        "routes/sanitation.py",
        "routes/shop.py",
        "routes/welfare_job.py",
        "routes/youshu.py",
    ]
    for rel in expected_routes:
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "apply_workbook_a4_setup(" in text, f"{rel} missing apply_workbook_a4_setup"


def test_docx_engine_and_certificate_hook_a4_guard():
    engine_text = (ROOT / "utils/docx_form_engine.py").read_text(encoding="utf-8")
    cert_route_text = (ROOT / "routes/certificate.py").read_text(encoding="utf-8")
    assert "ensure_docx_a4_guard(" in engine_text
    assert "ensure_docx_a4_guard(" in cert_route_text


def test_certificate_and_global_print_ui_contract():
    tpl = (ROOT / "templates/certificate/list.html").read_text(encoding="utf-8")
    js = (ROOT / "static/js/certificate_v2.js").read_text(encoding="utf-8")
    cert_css = (ROOT / "static/css/pages/certificate_v2.css").read_text(encoding="utf-8")
    comp_css = (ROOT / "static/css/components.css").read_text(encoding="utf-8")

    assert 'id="btnPrintCurrentCert"' in tpl
    assert 'id="btnPrintSnapshotCert"' in tpl
    assert "function triggerCertPrint" in js
    assert "window.print()" in js
    assert "@media print" in cert_css
    assert "size: A4" in cert_css
    assert "@media print" in comp_css
    assert "position: static !important" in comp_css


def test_certificate_print_selectors_match_real_dom():
    tpl = (ROOT / "templates/certificate/list.html").read_text(encoding="utf-8")
    cert_css = (ROOT / "static/css/pages/certificate_v2.css").read_text(encoding="utf-8")

    for cls in (
        "cert-sider-card",
        "cert-quick-bar",
        "cert-canvas-workspace",
        "cert-paper-stage",
        "cert-action-footer",
        "cert-page-settings-panel",
        "cert-a4-tip",
        "sc-page-head",
    ):
        assert cls in tpl, "模板缺少打印所需容器 %s" % cls
        assert cls in cert_css, "打印样式未覆盖真实容器 %s" % cls

    assert "#snapshotModal" in cert_css
    assert "#voidModal" in cert_css
    assert "body.cert-print-snapshot #snapshotModal" in cert_css
    assert ".cert-left-rail" not in cert_css
    assert ".cert-workspace" not in cert_css
    assert ".cert-canvas-wrap" not in cert_css
    assert ".cert-footer," not in cert_css
