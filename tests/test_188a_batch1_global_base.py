# -*- coding: utf-8 -*-
"""Patch 188A（第 1 批）：极薄全局底座 + 跨页硬缺陷清零 回归守卫。"""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


def test_global_default_page_size_15():
    from utils.helpers import DEFAULT_PAGE_SIZE, paginate_query
    import inspect

    assert DEFAULT_PAGE_SIZE == 15
    sig = inspect.signature(paginate_query)
    assert sig.parameters["per_page"].default == 15

    # 前端不再残留默认 20 / 50 的列表分页变量
    js_files = [
        "static/js/pages/care_child_list.js",
        "static/js/pages/care_special_list.js",
        "static/js/pages/care_target_list.js",
        "static/js/pages/dibao_list.js",
        "static/js/pages/disabled_list.js",
        "static/js/pages/elder_subsidy_list.js",
        "static/js/pages/party_list.js",
        "static/js/pages/todo_list.js",
        "static/js/pages/veteran_list.js",
        "static/js/pages/youshu_list.js",
        "static/js/pages/militia_list.js",
        "static/js/pages/organization_list.js",
        "static/js/pages/subsidy_record.js",
    ]
    for rel in js_files:
        txt = _read(rel)
        assert not re.search(r"\b(ps|tps)\s*=\s*20\b", txt), f"{rel} still has ps/tps=20"
        assert "limit: 50" not in txt and "limit=50" not in txt, f"{rel} still has limit 50"

    res_tpl = _read("templates/resident/list.html")
    assert '<option value="15" selected>15 条/页</option>' in res_tpl


def test_sc_col_toggle_v2_schema_sig_and_civil_unification():
    app_js = _read("static/js/app.js")
    assert "var schemaSig = cols.map(" in app_js
    assert "hiddenLabels" in app_js and "orderLabels" in app_js
    assert "defaultVisibleLabels" in app_js
    assert "MutationObserver" in app_js

    civil_js = _read("static/js/civil_pages.js")
    assert "scColToggle.init(" in civil_js
    assert "defaultVisibleLabels" in civil_js


def test_modal_width_and_org_form_label_flex_fixes():
    org_css = _read("static/css/pages/organization_list.css")
    assert ".org-modal-dialog .sc-modal" in org_css
    assert ".org-d2-dialog .sc-modal" in org_css
    assert "flex: 0 0 auto;" in org_css
    assert "line-height: 1.4;" in org_css

    civ_css = _read("static/css/pages/civilization.css")
    assert ".cv-modal-wide .sc-modal" in civ_css


def test_spa_inline_style_support_and_externalized_css():
    spa_js = _read("static/js/spa.js")
    assert 'data-spa-inline-style' in spa_js

    el_html = _read("templates/election/index.html")
    assert "css/pages/election_index.css" in el_html
    assert "<style>" not in el_html
    assert os.path.exists(os.path.join(ROOT, "static/css/pages/election_index.css"))

    sf_html = _read("templates/safety/archive.html")
    assert "css/pages/safety_archive.css" in sf_html
    assert "<style>" not in sf_html
    assert os.path.exists(os.path.join(ROOT, "static/css/pages/safety_archive.css"))


def test_dynatable_double_toast_guard_and_resident_alias():
    dt_js = _read("static/js/pages/dynatable_list.js")
    assert dt_js.count("xhr.__handled = true") >= 2

    from utils.import_engine import FIELD_CATALOG
    id_detail = [f for f in FIELD_CATALOG if f[0] == "identity_detail"]
    assert id_detail and "身份细节" in id_detail[0][2]


def test_remaining_page_size_20_50_cleared():
    # 后端接口默认值
    assert "request.args.get('size', 15, type=int)" in _read("routes/safety.py")
    assert "DEFAULT_PAGE_SIZE" in _read("routes/demand.py")

    # 前端分页换算与文案
    for rel in [
        "static/js/pages/log_list.js",
        "static/js/pages/role_mgmt_list.js",
        "static/js/pages/user_mgmt_list.js",
    ]:
        txt = _read(rel)
        assert "Math.ceil(resp.total / 15)" in txt, f"{rel} 未按 15 行换算"
        assert "每页 15 条" in txt, f"{rel} 文案未改 15"

    checks = _read("static/js/pages/safety_checks.js")
    assert "* 15 + i + 1" in checks
    assert "Math.ceil(total / 15)" in checks
    assert "20/页" not in _read("static/js/pages/safety_archive.js")

    res_tpl = _read("templates/resident/list.html")
    assert '<option value="20"' not in res_tpl
    assert '<option value="50"' not in res_tpl


def test_sc_col_toggle_wired_on_new_pages():
    militia = _read("static/js/pages/militia_list.js")
    assert "scColToggle.init('#militiaTable'" in militia
    assert "storageKey: 'militia_col_v2'" in militia
    assert "fixed: [0, 1, 9, 10]" in militia

    party = _read("static/js/pages/party_list.js")
    assert "scColToggle.init('#partyTable'" in party
    assert "storageKey: 'party_col_v2'" in party
    assert "fixed: [0, 1, 15]" in party

    san = _read("static/js/pages/sanitation.js")
    assert "scColToggle.init('#cleanersTable'" in san
    assert "scColToggle.init('#binsTable'" in san
    assert "storageKey: 'sanitation_cleaners_v2'" in san
    assert "storageKey: 'sanitation_bins_v2'" in san

    org = _read("static/js/pages/organization_list.js")
    assert "scColToggle.init('#dataTable'" in org
    assert "orgColSig" in org

    # 模板必须挂载菜单/计数宿主，否则 init 无处落位
    for rel, host, count in [
        ("templates/organization/list.html", "orgColHost", "orgColCount"),
        ("templates/organization/militia.html", "militiaColHost", "militiaColCount"),
        ("templates/party/list.html", "partyColHost", "partyColCount"),
        ("templates/sanitation/index.html", "cleanersColHost", "cleanersColCount"),
        ("templates/sanitation/index.html", "binsColHost", "binsColCount"),
    ]:
        txt = _read(rel)
        assert f'id="{host}"' in txt, f"{rel} 缺 {host}"
        assert f'id="{count}"' in txt, f"{rel} 缺 {count}"


def test_sc_col_toggle_v2_engine_contract():
    app_js = _read("static/js/app.js")
    assert "var schemaSig = cols.map(" in app_js
    assert "hiddenLabels" in app_js and "orderLabels" in app_js
    # tbody 全量重绘后仍要按已保存顺序重排（不能因默认序提前 return）
    body = app_js.split("function reorderDom()")[1].split("function updateCount()")[0]
    assert "isDefault" not in body
    assert "$table.find('tr').each(" in body


def test_modal_and_form_css_root_rules():
    css = _read("static/css/components.css")
    assert "width: var(--sc-modal-w, 480px)" in css
    assert ".sc-modal--lg { width: 640px; }" in css
    assert ".sc-modal--detail { width: 820px; }" in css
    assert ".sc-modal-dialog > .sc-modal { --sc-modal-w: 100%; margin-inline: auto; }" in css
    assert ".modal-dialog > .sc-modal { margin-inline: auto; }" in css

    label_block = css.split(".sc-field__label {")[1].split("}")[0]
    assert "flex: 0 0 auto;" in label_block
    assert "width: 108px;" in label_block
    assert "line-height: 1.4;" in label_block

    org_css = _read("static/css/pages/organization_list.css")
    org_label = org_css.split(".org-form-grid .sc-field__label {")[1].split("}")[0]
    assert "flex: 0 0 auto;" in org_label
    assert "width: auto;" in org_label
    assert "line-height: 1.4;" in org_label
