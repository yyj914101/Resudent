# -*- coding: utf-8 -*-
"""Patch 192A 回归测试：
1. 民兵管理补齐公共分页渲染 (#militiaPagination) 与连续页内序号；
2. 全站统一表格密度令牌 (--sc-table-row-h: 44px / --sc-table-font-size: 13px / --sc-table-header-h: 40px)；
3. 全站分页按钮 (.page-link 与 .sc-pagination__btn) 圆角视觉统一；
4. 医保/农保及民政 6 张冻结列表统一收口为「左 ≤2 列 + 右仅 1 列」且悬停底色同步。
"""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel_path: str) -> str:
    with open(os.path.join(ROOT, rel_path), encoding="utf-8") as f:
        return f.read()


def test_militia_pagination_and_continuous_row_seq():
    js = _read("static/js/pages/militia_list.js")
    tpl = _read("templates/organization/militia.html")
    assert 'id="militiaPagination"' in tpl
    assert "renderPagination('#militiaPagination'" in js
    assert "(currentPage - 1) * 15 + i + 1" in js
    assert "第 ' + currentPage + '/' + totalPages + ' 页'" in js


def test_global_table_density_tokens_and_pagination_unification():
    css = _read("static/css/components.css")
    assert "--sc-table-header-h: 40px;" in css
    assert "--sc-table-row-h: 44px;" in css
    assert "--sc-table-font-size: 13px;" in css
    assert "--sc-table-th-font-size: 12.5px;" in css
    assert "height: var(--sc-table-row-h);" in css
    assert ".sc-pagination .page-link,\n.sc-pagination__btn" in css
    assert "border-radius: 6px;" in css


def test_page_css_tables_aligned_to_global_density_tokens():
    aligned_files = [
        "static/css/pages/medical_insurance.css",
        "static/css/pages/civilization.css",
        "static/css/pages/demand_detail.css",
        "static/css/pages/governance_petition.css",
        "static/css/pages/party_dev_detail.css",
        "static/css/pages/party_list.css",
        "static/css/pages/party_list_v2.css",
        "static/css/pages/certificate_v2.css",
        "static/css/pages/workflow_shared.css",
    ]
    for path in aligned_files:
        css = _read(path)
        assert "var(--sc-table-row-h, 44px)" in css, f"{path} missing unified row height token"
        assert "var(--sc-table-font-size, 13px)" in css, f"{path} missing unified font size token"


def test_page_css_table_headers_aligned_to_global_density_tokens():
    aligned_files = [
        "static/css/pages/medical_insurance.css",
        "static/css/pages/civilization.css",
        "static/css/pages/demand_detail.css",
        "static/css/pages/governance_petition.css",
        "static/css/pages/party_dev_detail.css",
        "static/css/pages/party_list.css",
        "static/css/pages/certificate_v2.css",
        "static/css/pages/workflow_shared.css",
    ]
    for path in aligned_files:
        css = _read(path)
        assert "var(--sc-table-header-h, 40px)" in css, f"{path} missing unified header height token"
        assert "var(--sc-table-th-font-size, 12.5px)" in css, f"{path} missing unified th font size token"


def test_medical_and_pension_sticky_columns_capped_at_2_left_1_right():
    css = _read("static/css/pages/medical_insurance.css")
    # 医保与农保不再锁第 3/4/5 列
    assert ".sc-mi-freeze-table tr > *:nth-child(3)" not in css
    assert ".sc-mi-freeze-table tr > *:nth-child(4)" not in css
    assert ".sc-mi-freeze-table tr > *:nth-child(5)" not in css
    assert ".sc-rp-freeze-table tr > *:nth-child(3)" not in css
    assert ".sc-rp-freeze-table tr > *:nth-child(4)" not in css
    # 保留左 2 列 + 右 1 列 + hover 同步
    assert ".sc-mi-freeze-table tr > *:nth-child(1)" in css
    assert ".sc-mi-freeze-table tr > *:nth-child(2)" in css
    assert ".sc-mi-freeze-table tr > *:nth-last-child(1)" in css
    assert ".sc-mi-freeze-table tbody tr:hover > *:nth-last-child(1)" in css


def test_civil_freeze_tables_capped_at_2_left_1_right():
    css = _read("static/css/pages/civil_pages.css")
    # 禁止左侧第 3 列冻结或右侧多列冻结（nth-last-child(2)/(3)）
    assert ".ds-fl-2" not in css
    assert ".vt-fl-2" not in css
    assert ".db-fl-1" not in css
    assert ".ys-fl-1" not in css
    assert ".es-fl-1" not in css
    assert "nth-last-child(2)" not in css
    assert "nth-last-child(3)" not in css
    # 每张表仍保留核心冻结列与 hover 同步
    for cls in (
        ".sc-dibao-freeze-table",
        ".sc-disabled-freeze-table",
        ".sc-care-freeze-table",
        ".sc-youshu-freeze-table",
        ".sc-veteran-freeze-table",
        ".sc-es-freeze-table",
    ):
        assert f"{cls} tbody tr:hover" in css, f"{cls} missing hover background sync"
        assert re.search(re.escape(cls) + r"[^{]*nth-last-child\(1\)", css), f"{cls} missing right-1 sticky"


def test_dynatable_wide_table_freezes_at_most_two_left_columns():
    css = _read("static/css/pages/dynatable_v2.css")
    assert "dtv2-sticky-2" not in css
    assert ".sc-table th.dtv2-sticky-1, .sc-table td.dtv2-sticky-1 { position: sticky; left: 56px;" in css
    assert "box-shadow: 4px 0 8px -4px rgba(17, 24, 39, 0.12);" in css

    js = _read("static/js/pages/dynatable_list.js")
    assert "pos <= 1" in js
    assert "pos <= 2" not in js

    tpl = _read("templates/dynatable/list.html")
    assert "loop.index0 <= (1 if has_seq_field else 0)" in tpl
