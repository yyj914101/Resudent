# -*- coding: utf-8 -*-
"""Patch 189B 回归守卫：列设置 UI 重构 + 组织/全站高弹窗滚动收口 + 党员弹窗作用域 + 高龄补贴原型对齐。"""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding='utf-8')


def test_column_picker_ui_rebuilt_globally():
    app_js = _read('static/js/app.js')
    assert 'sc-col-trigger' in app_js
    assert 'sc-col-trigger__badge' in app_js
    assert 'sc-col-chip__grip' in app_js
    assert "toggleClass('is-checked'" in app_js

    comp_css = _read('static/css/components.css')
    assert '.sc-col-trigger' in comp_css
    assert '.sc-col-groups-host' in comp_css
    assert '.sc-col-chip.is-checked' in comp_css


def test_org_and_global_d2_ed2_modals_have_viewport_containment():
    org_css = _read('static/css/pages/organization_list.css')
    assert 'max-height: calc(100vh - 2.5rem);' in org_css
    assert 'overflow-y: auto;' in org_css

    comp_css = _read('static/css/components.css')
    assert '.d2-shell' in comp_css and '.ed2-shell' in comp_css
    assert comp_css.count('max-height: calc(100vh - 2.5rem);') >= 2
    assert '.ed2-shell > form { display: flex; flex-direction: column;' in comp_css


def test_party_modals_inherit_pm_tokens_and_align_remarks():
    pm_css = _read('static/css/pages/party_list_v2.css')
    assert '#dtModal' in pm_css and '#fmModal' in pm_css and '#impModal' in pm_css

    assert '#dtModal .sc-modal,' in pm_css and '#fmModal .sc-modal {' in pm_css
    assert 'max-height: calc(100vh - 2.5rem);' in pm_css

    pm_tpl = _read('templates/party/list.html')
    assert 'sc-field pm-form-span3' in pm_tpl


def test_elder_subsidy_detail_and_edit_aligned_and_masked_save_guarded():
    es_tpl = _read('templates/elder_subsidy/list.html')
    assert 'd2-shell d2-shell--cards' in es_tpl
    assert 'id_card_hash, subsidy_month' in es_tpl

    es_js = _read('static/js/pages/elder_subsidy_list.js')
    assert "title: '13 真实字段明细', card: true" in es_js
    assert 'd2-hist-table' in es_js
    assert '补贴标准</th><th>补发金额</th><th>补贴总额</th><th>发放状态</th><th>备注</th>' in es_js

    comp_css = _read('static/css/components.css')
    assert '.d2-shell--cards' in comp_css
    assert '.ed2-section__title' in comp_css

    es_py = _read('routes/elder_subsidy.py')
    assert "if existing and '*' in id_card:" in es_py
    assert "if existing and '*' in raw_phone:" in es_py
