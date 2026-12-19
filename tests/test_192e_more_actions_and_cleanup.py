# -*- coding: utf-8 -*-
"""192E 回归测试：全站页头「更多操作 ▼」折叠菜单 + 撤销医保/农保 .mi-actions-row 第二排按钮带。

覆盖：
- components.css 提供通用折叠菜单组件（且使用设计令牌，无裸色值）；
- 模板/JS/CSS 中不再残留 .mi-actions-row / .mi-tabs-actions 历史债；
- 医保、农保、商铺页头折叠后原 DOM ID / 调用入口全部保留；
- 全站所有页头（字面 <header> 与 {% call page_head %} 宏两种形态）
  显性动作按钮 <= 3 个，其余必须收进 .sc-more-menu；
- 首页快捷入口仍在各自权限判断内。
"""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent.parent


def _balanced_div_end(s: str, start: int) -> int:
    depth = 0
    i = start
    while True:
        nxt_open = s.find("<div", i)
        nxt_close = s.find("</div>", i)
        if nxt_close == -1:
            return len(s)
        if nxt_open != -1 and nxt_open < nxt_close:
            depth += 1
            i = nxt_open + 4
        else:
            depth -= 1
            i = nxt_close + 6
            if depth == 0:
                return i


def _strip_more_menus(html: str) -> str:
    out = html
    while True:
        m = re.search(r'<div[^>]*class="[^"]*\bsc-more-menu\b[^"]*"', out)
        if not m:
            return out
        end = _balanced_div_end(out, m.start())
        out = out[: m.start()] + "<div></div>" + out[end:]


def _visible_count(html: str) -> int:
    html = _strip_more_menus(html)
    count = 0
    for m in re.finditer(r"<(?:button|a)\b[^>]*>", html):
        tag = m.group(0)
        if re.search(r"\bhidden\b", tag):
            continue
        if re.search(r'class="[^"]*\bd-none\b', tag):
            continue
        if 'data-bs-toggle="dropdown"' in tag:
            continue
        count += 1
    return count


def _actions_regions(txt: str):
    txt = re.sub(r"\{#.*?#\}", "", txt, flags=re.S)
    for m in re.finditer(r'<div[^>]*class="[^"]*\bsc-page-head__actions\b[^"]*"[^>]*>', txt):
        end = _balanced_div_end(txt, m.start())
        yield txt[m.end(): end - 6]
    for m in re.finditer(r"{%\s*call\s+(?:page_head|settings_head_actions)\b[^%]*%}", txt):
        end = txt.find("{% endcall %}", m.end())
        if end == -1:
            continue
        yield txt[m.end(): end]


def test_components_css_defines_more_actions_dropdown():
    css = (ROOT / "static/css/components.css").read_text(encoding="utf-8")
    for token in (
        ".sc-more-actions",
        ".sc-more-menu",
        ".sc-more-menu__item",
        ".sc-more-menu__divider",
        ".sc-more-menu__item--danger",
    ):
        assert token in css, f"components.css missing {token}"
    block = css[css.index(".sc-more-actions"):]
    for legacy in ("#e4e4e7", "#18181b", "#f4f4f5", "#fef2f2", "#b91c1c"):
        assert legacy not in block, f"sc-more-actions should use tokens, found {legacy}"


def test_no_legacy_mi_actions_row_anywhere():
    offenders = []
    for sub in ("templates", "static/js", "static/css"):
        for f in sorted((ROOT / sub).rglob("*")):
            if f.suffix not in (".html", ".js", ".css"):
                continue
            txt = f.read_text(encoding="utf-8", errors="ignore")
            if "mi-actions-row" in txt or "mi-tabs-actions" in txt:
                offenders.append(str(f.relative_to(ROOT)))
    assert offenders == [], f"Legacy .mi-actions-row found in: {offenders}"


def test_medical_insurance_page_head_folded_and_ids_preserved():
    tpl = (ROOT / "templates/medical_insurance/list.html").read_text(encoding="utf-8")
    assert "sc-more-actions" in tpl
    assert 'id="btnMedMoreActions"' in tpl
    assert "sc-more-menu__item--danger" in tpl
    for required in (
        'id="statsYear"',
        "openImportMedical()",
        "exportMedical()",
        'id="btnStatsToggle"',
        'id="templateLink"',
        "generateFromResidents()",
        'id="btnMedClearYear"',
        "clearMedicalYear()",
        "openAddMedical()",
    ):
        assert required in tpl, f"medical_insurance/list.html missing {required}"


def test_pension_ledger_page_head_folded_and_ids_preserved():
    tpl = (ROOT / "templates/pension/ledger.html").read_text(encoding="utf-8")
    assert "sc-more-actions" in tpl
    assert 'id="btnRpMoreActions"' in tpl
    assert "sc-more-menu__item--danger" in tpl
    for required in (
        'id="rpStatsYear"',
        'id="btnRpImport"',
        'id="btnRpExport"',
        'id="btnRpStatsToggle"',
        "/pension/api/template",
        'id="btnRpGenerate"',
        'id="btnRpClear"',
        'id="btnRpAdd"',
    ):
        assert required in tpl, f"pension/ledger.html missing {required}"


def test_shop_page_head_folded_and_ids_preserved():
    tpl = (ROOT / "templates/shop/list.html").read_text(encoding="utf-8")
    assert "sc-more-actions" in tpl
    assert 'id="btnShopMoreActions"' in tpl
    for required in (
        'id="importButton"',
        'id="exportLink"',
        'id="templateLink"',
        'id="feeBatchButton"',
        'id="feeUploadLink"',
        'id="feePivotLink"',
        'id="addButton"',
    ):
        assert required in tpl, f"shop/list.html missing {required}"


def test_remaining_overloaded_heads_folded_with_ids_preserved():
    cases = {
        "templates/care/child_list.html": ("btnChildMoreActions", 'id="btnAdd"', "exportChildData()", "/care/api/child/template"),
        "templates/care/special_list.html": ("btnSpecialMoreActions", 'id="btnAdd"', "exportSpecialData()", "/care/api/special/template"),
        "templates/care/target_list.html": ("btnTargetMoreActions", 'id="btnTAdd"', 'id="btnPullSpecialElders"', 'id="btnTClear"'),
        "templates/dibao/list.html": ("btnDibaoMoreActions", "openAdd()", 'id="btnDibaoClear"', "exportData()"),
        "templates/disabled/list.html": ("btnDisabledMoreActions", "openAdd()", "clearDisabledAll()", "exportDisabledData()"),
        "templates/elder_subsidy/list.html": ("btnEsMoreActions", "openAdd()", 'id="btnEsClear"', "exportData()"),
        "templates/youshu/list.html": ("btnYsMoreActions", "openAdd()", 'id="btnYoushuClear"', "exportData()"),
        "templates/dynatable/list.html": ("btnDtMoreActions", 'id="appendImportButton"', "/structure", "/dynatable/"),
        "templates/components/roster/roster_page.html": ("btnRosterMoreActions", 'id="appendImportButton"', 'id="exportButton"', 'id="addButton"'),
    }
    for path, needles in cases.items():
        txt = (ROOT / path).read_text(encoding="utf-8")
        assert "sc-more-menu__item" in txt, f"{path} missing more-actions menu"
        for needle in needles:
            assert needle in txt, f"{path} missing {needle}"


def test_dashboard_shortcuts_keep_permission_guards():
    tpl = (ROOT / "templates/dashboard/dashboard.html").read_text(encoding="utf-8")
    assert 'id="btnDashMoreActions"' in tpl
    for perm in ("resident.add", "subsidy.view", "death_report.view", "certificate.view"):
        assert f"has_perm('{perm}')" in tpl, f"dashboard lost has_perm('{perm}') guard"


def test_no_page_head_exceeds_three_visible_actions():
    overloaded = []
    for tpl in sorted((ROOT / "templates").rglob("*.html")):
        txt = tpl.read_text(encoding="utf-8", errors="ignore")
        for region in _actions_regions(txt):
            n = _visible_count(region)
            if n > 3:
                overloaded.append((str(tpl.relative_to(ROOT)), n))
    assert overloaded == [], f"页头显性动作 > 3: {overloaded}"


def test_more_action_toggles_have_stable_ids():
    problems = []
    for tpl in sorted((ROOT / "templates").rglob("*.html")):
        txt = tpl.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r'<div[^>]*class="[^"]*\bsc-more-actions\b[^"]*"', txt):
            end = _balanced_div_end(txt, m.start())
            block = txt[m.start():end]
            if 'data-bs-toggle="dropdown"' not in block:
                problems.append((str(tpl.relative_to(ROOT)), "no data-bs-toggle"))
            elif not re.search(r'id="[^"]+"', block):
                problems.append((str(tpl.relative_to(ROOT)), "no stable id"))
    assert problems == [], f"不规范的更多操作菜单: {problems}"


def test_more_actions_uses_native_tokens_and_avoids_sc_btn_dropdown_toggle_collision():
    css = (ROOT / "static/css/components.css").read_text(encoding="utf-8")
    assert ".sc-btn.dropdown-toggle::after" in css
    assert ".sc-more-chevron" in css
    block = css[css.index("Patch 192E / 192F"):]
    for foreign in ("--c-border", "--c-bg-hover", "--c-text", "--r-md", "#fef2f2"):
        assert foreign not in block, f"Foreign token/hardcoded color leaked into .sc-more-menu: {foreign}"
    for native in ("var(--c-line-3)", "var(--c-ink-2)", "var(--c-hover)", "var(--c-badge-danger-bg)"):
        assert native in block, f"Native token missing in .sc-more-menu: {native}"

    pages = []
    for tpl in sorted((ROOT / "templates").rglob("*.html")):
        txt = tpl.read_text(encoding="utf-8", errors="ignore")
        if "sc-more-actions" not in txt:
            continue
        rel = str(tpl.relative_to(ROOT))
        pages.append(rel)
        assert "sc-btn sc-btn--secondary dropdown-toggle" not in txt, \
            f"{rel} still collides .sc-btn with .dropdown-toggle"
        assert "bi-three-dots" not in txt, f"{rel} still carries the redundant three-dots icon"
        assert "sc-more-chevron" in txt, f"{rel} missing the unified chevron"
    assert len(pages) == 19, f"expected 19 more-actions pages, got {len(pages)}: {pages}"
