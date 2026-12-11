# -*- coding: utf-8 -*-
"""Patch 189C 回归测试：医保缴费 + 养老保险（农保）+ 安全工作双栏三段同屏工作台。"""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as f:
        return f.read()


class TestMedicalInsurance189C:
    def test_type_seg_below_stats_and_above_search_form(self):
        html = _read('templates/medical_insurance/list.html')
        idx_stats = html.index('id="medicalStats"')
        idx_seg = html.index('id="miTypeSeg"')
        idx_form = html.index('id="searchForm"')
        assert idx_stats < idx_seg < idx_form, (
            '参保分流条 #miTypeSeg 应位于 #medicalStats 下方、#searchForm 上方'
        )
        assert 'class="mi-seg-row"' in html

    def test_redundant_filters_and_columns_removed(self):
        html = _read('templates/medical_insurance/list.html')
        assert 'id="searchVerify"' not in html
        assert 'id="searchBenefitCert"' not in html
        assert 'sc-mi-freeze-wrap' in html
        assert 'sc-mi-freeze-table' in html

        js = _read('static/js/pages/medical_insurance.js')
        assert "['benefit_cert_status', '待遇认证状态']" not in js
        assert "['verify_status', '核对状态']" not in js
        assert "field: 'paid_history'" not in js


class TestPensionLedger189C:
    def test_redundant_filter_and_columns_removed_and_freeze_added(self):
        html = _read('templates/pension/ledger.html')
        assert 'id="rpSearchVerify"' not in html
        assert 'sc-rp-freeze-wrap' in html
        assert 'sc-rp-freeze-table' in html

        js = _read('static/js/pages/pension_ledger.js')
        assert "['insurance_status', '参保状态']" not in js
        assert "['verify_status', '核对状态']" not in js

    def test_hist_pills_single_line_and_freeze_css(self):
        css = _read('static/css/pages/medical_insurance.css')
        assert 'flex-wrap: nowrap;' in css
        assert 'max-width: none;' in css
        assert '.sc-mi-freeze-table' in css
        assert '.sc-rp-freeze-table' in css
        assert 'position: sticky;' in css


class TestSafetyWorkbench189C:
    def test_dual_column_three_section_layout_and_inline_preview(self):
        html = _read('templates/safety/archive.html')
        # 兼容旧契约 ID
        assert 'id="sfCatalogOverview"' in html
        assert 'id="cardWrap"' in html
        assert 'id="sfNodeGrid"' in html
        # 三段同屏顺序：#listCard -> #sfInlinePreviewCard -> #safetyWordPane 均在 .sf-archive-main 内
        idx_main = html.index('class="sf-archive-main"')
        idx_list = html.index('id="listCard"')
        idx_prev = html.index('id="sfInlinePreviewCard"')
        idx_word = html.index('id="safetyWordPane"')
        idx_em = html.index('id="safetyEmergencyPane"')
        assert idx_main < idx_list < idx_prev < idx_word < idx_em
        # Word 表单区默认展示（不再带 style="display:none"）
        assert 'id="safetyWordPane" style="display:none"' not in html

    def test_inline_preview_js_and_css(self):
        js = _read('static/js/pages/safety_archive.js')
        assert 'js-sf-inline-preview' in js
        assert '展开 V2 数据预览' in js
        assert '/dynatable/api/t/' in js
        assert 'btnSfClosePreview' in js

        css = _read('static/css/pages/safety_archive.css')
        assert '.sf-inline-preview__head' in css
        assert '.sf-preview-sheets' in css
        assert '.sf-preview-sheet-btn.is-active' in css
