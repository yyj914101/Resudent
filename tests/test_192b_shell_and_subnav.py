# -*- coding: utf-8 -*-
"""Patch 192B 回归测试：
1. 顶栏并入「← 上一页 (#btnTopbarPrev)」与「最近访问 (#btnTopbarRecent / #topbarRecentList)」轻下拉；
2. 独立占行 #tabBar 全站隐藏（tabbar.html hidden + skeleton.css display: none !important）；
3. spa.js renderTabs 收敛至顶栏最近访问（统一 TAB_MAX=8）并维护导航返回栈（含 popstate 同步）；
4. 全站二级子导航 (.sc-chips / .cv-tabs / .el-tabs / .sl-tabs) 统一收口为轻量流式底边框风格；
5. 综治四行矩阵改为「分组不拆行」的 sc-chips__group 流式分组。
"""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel_path: str) -> str:
    with open(os.path.join(ROOT, rel_path), encoding="utf-8") as f:
        return f.read()


def test_base_topbar_has_prev_and_recent_dropdown():
    base = _read("templates/base.html")
    assert 'id="topbarNavGroup"' in base
    assert 'id="btnTopbarPrev"' in base
    assert 'id="btnTopbarRecent"' in base
    assert 'id="topbarRecentCount"' in base
    assert 'id="topbarRecentList"' in base
    assert 'id="btnClearRecentTabs"' in base
    assert 'class="sc-topbar-btn__text"' in base


def test_tabbar_hidden_globally_without_breaking_dom_compat():
    tabbar = _read("templates/components/_partials/tabbar.html")
    skel = _read("static/css/skeleton.css")
    assert 'id="tabBar"' in tabbar
    assert 'd-none' in tabbar and 'hidden' in tabbar
    assert ".tab-bar {\n    display: none !important;\n}" in skel
    assert ".sc-topbar__nav" in skel
    assert ".sc-recent-menu" in skel
    # 旧页签条样式随 tabBar 一并下线，避免死代码回潮
    assert ".tab-item" not in skel
    # 窄屏只隐藏文字标签，保留最近访问计数徽章
    assert ".sc-topbar-btn__text { display: none; }" in skel
    assert ".sc-topbar__nav span { display: none; }" not in skel


def test_spa_js_renders_recent_dropdown_and_prev_history():
    spa = _read("static/js/spa.js")
    assert "var TAB_MAX = 8;" in spa
    assert "var _scNavHistory = [];" in spa
    assert "if (tabs.length > TAB_MAX) tabs = tabs.slice(-TAB_MAX);" in spa
    assert ".slice(-12)" not in spa
    assert "$('#tabBar').addClass('d-none');" in spa
    assert "$('#topbarRecentList')" in spa
    assert "$('#btnTopbarPrev')" in spa
    assert "$('#btnClearRecentTabs')" in spa
    assert "_pushNavHistory(state.path);" in spa
    assert 'class="sc-recent-item__main" data-key=' in spa


def test_global_subnav_unified_to_compact_lightweight_style():
    comp = _read("static/css/components.css")
    civ = _read("static/css/pages/civilization.css")
    election = _read("static/css/pages/election_index.css")
    settings = _read("static/css/pages/settings_linkage.css")
    assert "Patch 192B" in comp
    assert "border-bottom: 1px solid var(--c-line-2);" in comp
    assert ".sc-chips--grid .sc-chips__grid {\n  display: flex;\n  flex-wrap: wrap;" in comp
    assert ".sc-chips__group + .sc-chips__group" in comp
    assert "border-radius: 6px;" in civ
    assert "height: 30px;" in civ
    assert "border-radius: 6px;" in election and "height: 30px;" in election
    assert "border-bottom: 1px solid var(--c-line-2);" in election
    assert "border-radius: 6px;" in settings and "height: 30px;" in settings
    assert "border-bottom: 1px solid var(--c-line-2);" in settings


def test_governance_four_row_matrix_uses_grouped_flow():
    macro = _read("templates/components/_macros/module_tabs.html")
    assert '<div class="sc-chips__group">' in macro
    assert "counts[loop.index0] > 0" in macro
    assert "grid-template-columns: 72px" not in macro
    assert 'style="grid-column:1"' not in macro
