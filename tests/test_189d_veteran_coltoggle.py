# -*- coding: utf-8 -*-
"""Patch 189D 回归测试：退伍军人编辑弹窗防压缩遮挡 + 医保/农保列设置生效。"""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as f:
        return f.read()


class TestVeteranEditModalLayout189D:
    def test_veteran_form_fields_use_ed2_field_and_no_bare_sc_field(self):
        html = _read('templates/veteran/list.html')
        start = html.index('id="formModal"')
        end = html.index('id="detailModal"')
        modal = html[start:end]
        assert '<div class="sc-field ed2-field"' in modal
        assert '<div class="sc-field">' not in modal
        assert '<div class="sc-field" ' not in modal

    def test_components_css_guards_ed2_grid_fields_and_select_overflow(self):
        css = _read('static/css/components.css')
        assert '.ed2-grid > .sc-field { display: block; min-width: 0; }' in css
        assert 'overflow: hidden; text-overflow: ellipsis; white-space: nowrap;' in css


class TestSocialColumnToggle189D:
    def test_medical_and_pension_tables_have_ids_and_fixed_column_toggle(self):
        mi_html = _read('templates/medical_insurance/list.html')
        rp_html = _read('templates/pension/ledger.html')
        assert 'id="medicalTable"' in mi_html
        assert 'id="pensionTable"' in rp_html

        mi_js = _read('static/js/pages/medical_insurance.js')
        rp_js = _read('static/js/pages/pension_ledger.js')
        assert 'columnToggle: { fixed: [0, 1, 2, 3, 4] }' in mi_js
        assert 'columnToggle: { fixed: [0, 1, 2, 3] }' in rp_js

    def test_sc_col_toggle_generates_fallback_id_when_missing(self):
        app_js = _read('static/js/app.js')
        assert "tid = (opts.storageKey || 'sc_tbl').replace(/[^a-zA-Z0-9_-]/g, '_');" in app_js
