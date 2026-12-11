# -*- coding: utf-8 -*-
"""Patch 189A 回归守卫：P0 阻断项 + 全局底座 + WordWorkbench 抽屉遮罩。"""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding='utf-8')


def test_veteran_and_youshu_load_detail_v2_before_page_js():
    vet = _read('templates/veteran/list.html')
    assert 'js/detail_v2.js' in vet
    assert vet.index('js/detail_v2.js') < vet.index('js/pages/veteran_list.js')

    vet_js = _read('static/js/pages/veteran_list.js')
    idx_show = vet_js.index("$('#detailModal').modal('show');", vet_js.index('function showDetail'))
    idx_render = vet_js.index('d2Render({', vet_js.index('function showDetail'))
    assert idx_render < idx_show, '退役军人详情弹窗须在 d2Render 渲染完成后再打开，避免空白壳'

    ys = _read('templates/youshu/list.html')
    assert 'js/detail_v2.js' in ys
    assert ys.index('js/detail_v2.js') < ys.index('js/pages/youshu_list.js')


def test_dynatable_workbench_back_button_for_all_business_modules():
    dt_py = _read('routes/dynatable.py')
    assert "label_for(table.module_key) if table.module_key != 'dynatable' else ''" in dt_py

    dt_tpl = _read('templates/dynatable/list.html')
    assert "back_url != '/dynatable/'" in dt_tpl
    assert 'id="dtBackAnchorBtn"' in dt_tpl

    from utils.dynatable_modules import MODULE_KEYS, effective_anchor_key, anchor_meta_for, home_url_for, label_for
    for mk in MODULE_KEYS:
        if mk == 'dynatable':
            continue
        ak = effective_anchor_key(mk, '')
        am = anchor_meta_for(mk, ak)
        bu = home_url_for(mk, ak if am else '')
        al = am['label'] if am else label_for(mk)
        assert al and bu and bu != '/dynatable/', f'{mk} 缺少返回按钮解析'


def test_election_and_civilization_default_15_per_page():
    el_tpl = _read('templates/election/index.html')
    assert 'id="elFlPagination"' in el_tpl and 'id="elCxPagination"' in el_tpl
    el_js = _read('static/js/pages/election_ext.js')
    assert 'var PER_PAGE = 15;' in el_js
    assert 'window.renderPagination' in el_js
    assert 'sc-row-actions' in el_js

    civ_tpl = _read('templates/civilization/index.html')
    assert 'id="civActPagination"' in civ_tpl and 'id="civTeamPagination"' in civ_tpl
    civ_js = _read('static/js/pages/civilization.js')
    assert 'var CIV_PER_PAGE = 15;' in civ_js
    assert 'window.renderPagination' in civ_js


def test_dibao_panorama_removed_and_column_count_fixed():
    db_tpl = _read('templates/dibao/list.html')
    assert 'data-db-tab="panorama"' not in db_tpl
    assert 'dibaoPanoramaSection' not in db_tpl
    assert '低保台账（23列）' in db_tpl

    db_js = _read('static/js/pages/dibao_list.js')
    assert 'loadDibaoPanorama' not in db_js


def test_word_workbench_drawer_backdrop_zindex_and_body_scroll_lock():
    wb_css = _read('static/css/components/word_workbench.css')
    assert 'z-index: 3100;' in wb_css
    assert 'overflow: hidden;' in wb_css
    assert 'translateX(20px)' not in wb_css
    assert 'width: 100vw;' in wb_css

    wb_js = _read('static/js/components/word_workbench.js')
    assert '_prevBodyOverflow' in wb_js
    assert "document.body.style.overflow = 'hidden'" in wb_js
