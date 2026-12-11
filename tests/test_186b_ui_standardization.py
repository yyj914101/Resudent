# -*- coding: utf-8 -*-
"""[186] 任务 186B 全站 UI 规范统一回归测试（patch_186b 套打 + 真模型修）。

覆盖范围：
1. B1 全局台账字号统一（常规表 th=13px / td=14px，豁免 A4 打印纸 .dtv2-table 与 .dtv2-form-table）。
2. B3 居民明细表 16 列单字段单列重构、文明实践活动/队伍表拆列去副行叠字、党员台账行高收口。
3. B6 9 处缺横滚包裹 <table> 全部补齐 .sc-table-wrap，并配 @media print 防打印截断。
"""
import subprocess
import sys
import json
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _read(rel: str) -> str:
    return (BASE_DIR / rel).read_text(encoding="utf-8")


def test_b1_regular_tables_unified_and_print_tables_exempt():
    assert "font-size: 13px;" in _read("static/css/app.css")
    assert ".sc-todo-table td { height: 40px; font-size: 14px; }" in _read("static/css/app.css")

    cv = _read("static/css/pages/civilization.css")
    assert ".cv-table { font-size: 14px; }" in cv
    assert "font-size: 13px;" in cv

    mi = _read("static/css/pages/medical_insurance.css")
    assert ".medical-page .sc-table th { height: var(--sc-table-header-h, 40px); background: var(--c-side); color: var(--c-muted); font-weight: 500; font-size: var(--sc-table-th-font-size, 12.5px); }" in mi
    assert ".medical-page .sc-table td { height: var(--sc-table-row-h, 44px); color: var(--c-ink-3); font-size: var(--sc-table-font-size, 13px); }" in mi

    dt = _read("static/css/pages/dynatable_v2.css")
    assert ".dtv2-sub-table {\n    width: 100%;\n    border-collapse: collapse;\n    font-size: 14px;" in dt
    # A4 打印编辑器与纸质表单还原豁免，不被一刀切破坏
    assert ".dtv2-table th, .dtv2-table td { border: 1px solid var(--c-ink); padding: 4px 5px; font-size: 12px;" in dt
    assert ".dtv2-form-table td { border: 1px solid var(--c-ink); padding: 6px 8px; font-size: 12.5px;" in dt

    assert "font-size: 14px;" in _read("static/css/pages/retired_persons.css")
    assert '<td class="small text-muted d-none d-xl-table-cell">' not in _read("templates/device/list.html")


def test_b3_resident_and_civilization_single_field_columns_and_party_row_height():
    res_tpl = _read("templates/resident/list.html")
    for col in ["姓名", "性别", "年龄", "民族", "所在组", "户号", "户主姓名", "家庭住址", "政治面貌",
                "户口类型", "是否本地", "与户主关系", "户属性", "身份细节", "标签", "状态", "死亡时间", "流动", "备注"]:
        assert f">{col}</th>" in res_tpl
    assert 'colspan="23"' in res_tpl

    res_js = _read("static/js/pages/resident_list.js")
    assert 'colspan="23"' in res_js
    assert '<div class="rq-cell-sub">' not in res_js.split("function loadHouseholdSummary")[0]

    cv_tpl = _read("templates/civilization/index.html")
    assert ">活动主题</th>" in cv_tpl and ">内容摘要</th>" in cv_tpl
    assert ">从事行业</th>" in cv_tpl and ">个人特长</th>" in cv_tpl
    assert 'colspan="8"' in cv_tpl and 'colspan="11"' in cv_tpl

    cv_js = _read("static/js/pages/civilization.js")
    assert "cv-cell-sub" not in cv_js
    assert 'colspan="8"' in cv_js and 'colspan="11"' in cv_js

    party_css = _read("static/css/pages/party_list_v2.css")
    assert ".pm-row td { height: var(--sc-table-row-h, 44px); padding: 0 12px; font-size: var(--sc-table-font-size, 13px); vertical-align: middle; }" in party_css
    assert ".pm-row .col-address," in party_css
    assert "flex-wrap: nowrap;" in party_css


def test_b6_all_tables_wrapped_with_print_safeguard():
    assert "@media print {\n  .sc-table-wrap { overflow: visible !important; }\n}" in _read("static/css/components.css")

    proc = subprocess.run(
        [sys.executable, str(BASE_DIR / "scripts/checks/ui_walk_186.py"), "--static"],
        cwd=str(BASE_DIR),
        capture_output=True,
        text=True,
        check=True,
    )
    audit = json.loads((BASE_DIR / "gui-test-screenshots/186/static-audit.json").read_text(encoding="utf-8"))
    assert audit["tpl_table_no_wrap"] == [], f"仍有未包裹 <table>: {audit['tpl_table_no_wrap']}"
    assert audit["js_blocking_alert"] == [], f"仍有 window.alert: {audit['js_blocking_alert']}"
    # 仅剩 2 处明确豁免的 dynatable A4/表单打印样式
    non_exempt_css = [
        x for x in audit["css_table_font"]
        if not (x["file"].endswith("dynatable_v2.css") and x["selector"] in (".dtv2-table th, .dtv2-table td", ".dtv2-form-table td"))
    ]
    assert non_exempt_css == [], f"仍有未统一常规表格字号: {non_exempt_css}"


def test_b3_real_model_fix_res_msg_and_esc_attr_titles():
    """真模型修钉子（对补丁原样树先红）：端点契约是 msg，title 属性上下文须 escAttr。"""
    res_js = _read("static/js/pages/resident_list.js")
    # /resident/api/list 与 /resident/api/import 均走 json_response，回执字段是 msg 不是 message
    assert "res.message" not in res_js, "resident_list.js 仍有 res.message 死字段读"
    assert res_js.count("res.msg") >= 5

    cv_js = _read("static/js/pages/civilization.js")
    res_tpl_ctx = _read("static/js/pages/resident_list.js")
    # title="..." 属性上下文必须用 escAttr（esc 不转义双引号，可逃逸出属性）
    import re
    leak = re.findall(r"title=\"' \+ esc\(", cv_js + res_tpl_ctx)
    assert leak == [], f"title 属性仍用 esc(): {len(leak)} 处"
