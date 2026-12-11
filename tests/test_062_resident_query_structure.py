# -*- coding: utf-8 -*-
"""tests/test_062_resident_query_structure.py — 居民查询页 ADR-022 结构守卫（173 同步升级）。

守护：
  1) 065 胶囊：module_tabs('resident','query') 且「居民查询」唯一激活（#tab=query）
  2) 页头：sc-page-head + 唯一 primary（新增居民）+ 页内批量导入 + 导出
  3) 4 卡 KPI 概览 + 所在组快筛药丸 + 双视图模式切换（data-mode-group）
  4) 搜索区：统一关键词框 + 3 快捷下拉 + 折叠 4 列高级筛选（8 控件默认收起）+ 筛选芯片条
  5) 双段表：sc-table + detailHead 23 列（188B 生产 21 字段透出）/ householdHead 8 列 + 分页/跳页契约 id
  6) 弹窗：detailModal / memberDetailModal / addMemberModal + 页内 importModal（File Drop Zone）
  7) ?name= seam：服务端注入 window.__RESIDENT_INIT__，且首屏自动加载 KPI 与第 1 页
  8) ADR-022 纯中性灰样式（resident_list.css）+ JS 渲染层零裸色值、零 oninput 密文风暴
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

HTML_IDS = [
    'kpiAll', 'kpiHousehold', 'kpiInflow', 'kpiInactive',
    'kpiActiveVal', 'kpiHhVal', 'kpiInflowVal', 'kpiInactiveVal',
    'groupRail', 'modeToggle',
    'searchForm', 'searchKeyword', 'searchStatus', 'searchFlowStatus', 'searchHouseholdProp',
    'searchGender', 'searchAgeMin', 'searchAgeMax', 'searchPoliticsStatus',
    'searchHouseholdType', 'searchVillageGroup', 'searchAddress',
    'searchHouseholdCode', 'searchPhone',
    'btnSearch', 'btnReset', 'btnToggleAdv', 'advancedSearch', 'activeChips', 'statsText',
    'residentTable', 'tableHead', 'detailHead', 'householdHead', 'residentTbody',
    'pagination', 'jumpPage', 'btnJumpPage', 'totalCount', 'pageInfo', 'footerInfo',
    'pageSizeSelect', 'btnExport', 'btnImportOpen',
    'importModal', 'importDropZone', 'importFileInput', 'btnImportSubmit',
    'detailModal', 'detailModalBody', 'detailModalTitle',
    'memberDetailModal', 'memberDetailBody', 'memberDetailTitle',
    'addMemberModal', 'addMemberForm', 'btnAddMemberSubmit',
]

JS_IDS = [
    'editHouseholdForm', 'memberEditForm', 'btnSaveHousehold', 'btnAddMember',
    'chOldRelation', 'chSelectedName', 'btnChSubmit', 'subsidyOverviewArea',
]

ADD_MEMBER_FIELDS = [
    'household_code', 'name', 'id_card', 'gender', 'birth_date', 'relationship',
    'village_group', 'nation', 'phone', 'politics_status', 'education',
    'health_status', 'marital_status', 'military_status', 'bank_name',
    'bank_card', 'remark',
]


def _make_app(tmp_path, monkeypatch):
    import config
    db_path = str(tmp_path / "shucun.db")
    for k, v in {
        "SHUCUN_DB_PATH": db_path,
        "SHUCUN_TEMP_DIR": str(tmp_path / "temp"),
        "SHUCUN_UPLOAD_DIR": str(tmp_path / "uploads"),
        "SHUCUN_BACKUP_DIR": str(tmp_path / "backups"),
        "SHUCUN_DATA_DIR": str(tmp_path / "data"),
        "SHUCUN_LAN_AUTHORIZED": "1",
    }.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(config.Config, "SQLALCHEMY_DATABASE_URI",
                        f"sqlite:///{db_path}?check_same_thread=False")
    from app import create_app
    application = create_app()
    application.config["TESTING"] = True
    return application


def _page_html(tmp_path, monkeypatch, query=''):
    app = _make_app(tmp_path, monkeypatch)
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = 1
    resp = client.get('/resident/' + query)
    assert resp.status_code == 200, resp.status_code
    return resp.get_data(as_text=True)


def _js(name):
    with open(os.path.join(BASE, 'static', 'js', 'pages', name), encoding='utf-8') as f:
        return f.read()


def _block(html, start, end):
    i = html.index(start)
    j = html.index(end, i)
    assert i < j, f'锚点顺序异常：{start} 应在 {end} 之前'
    return html[i:j]


def test_chips_resident_query_active(tmp_path, monkeypatch):
    html = _page_html(tmp_path, monkeypatch)
    assert html.count('sc-chip is-active') == 1
    assert re.search(r'class="sc-chip is-active"[^>]*href="[^"]*#tab=query"', html)
    for frag in ('居民查询', '新增居民', '店铺信息'):
        assert frag in html


def test_page_head_single_primary(tmp_path, monkeypatch):
    html = _page_html(tmp_path, monkeypatch)
    head = _block(html, '<header class="sc-page-head">', '</header>')
    assert '居民查询' in head
    assert head.count('sc-btn--primary') == 1, '页头区主按钮必须唯一'
    for frag in ('新增居民', '批量导入', '导出'):
        assert frag in head


def test_kpi_and_rail_bar(tmp_path, monkeypatch):
    html = _page_html(tmp_path, monkeypatch)
    assert html.count('class="rq-kpi-card') == 4, '应渲染 4 张人口 KPI 卡片'
    group = _block(html, 'data-mode-group', '</div>')
    assert 'id="modeToggle"' in group
    assert group.count('mode-btn') == 2
    assert re.search(r'mode-btn is-active"[^>]*data-mode="detail"', group)
    assert re.search(r'mode-btn"[^>]*data-mode="household"', group)


def test_search_toolbar_and_advanced_drawer(tmp_path, monkeypatch):
    html = _page_html(tmp_path, monkeypatch)
    adv = _block(html, 'id="advancedSearch"', 'id="activeChips"')
    assert 'style="display:none"' in adv.split('>')[0], '高级筛选默认收起'
    assert adv.count('class="rq-adv-field"') == 8, '高级筛选 4 列 × 2 行共 8 组控件'
    for dom_id in ('searchGender', 'searchAgeMin', 'searchAgeMax', 'searchPoliticsStatus',
                   'searchHouseholdType', 'searchVillageGroup', 'searchAddress',
                   'searchHouseholdCode', 'searchPhone'):
        assert f'id="{dom_id}"' in adv, f'高级筛选缺 #{dom_id}'


def test_dual_head_columns(tmp_path, monkeypatch):
    html = _page_html(tmp_path, monkeypatch)
    assert '<table class="sc-table" id="residentTable">' in html
    detail = re.search(r'<tr id="detailHead">(.*?)</tr>', html, re.S).group(1)
    cols = re.findall(r'<th class="sc-table__th[^"]*"[^>]*>([^<]+)</th>', detail)
    # 188B：明细表 23 列（186B 16 列 + 户号/户主姓名/是否本地/户属性/身份细节/死亡时间/备注）
    assert cols == ['#', '姓名', '性别', '年龄', '民族', '身份证号（脱敏）', '联系电话',
                    '所在组', '户号', '户主姓名', '家庭住址', '政治面貌', '户口类型',
                    '是否本地', '与户主关系', '户属性', '身份细节', '标签',
                    '状态', '死亡时间', '流动', '备注', '操作'], f'明细 23 列，实得 {cols}'
    household = re.search(r'<tr id="householdHead"[^>]*>(.*?)</tr>', html, re.S).group(1)
    cols = re.findall(r'<th class="sc-table__th[^"]*"[^>]*>([^<]+)</th>', household)
    assert cols == ['#', '户主姓名 / 户号', '所在组 / 家庭住址', '户主身份证号',
                    '户主联系电话', '家庭人数', '户属性 / 异常提示', '操作'], f'按户 8 列，实得 {cols}'


def test_pagination_and_contract_ids(tmp_path, monkeypatch):
    html = _page_html(tmp_path, monkeypatch)
    assert 'sc-pagination__pager' in html
    for dom_id in HTML_IDS:
        assert f'id="{dom_id}"' in html, f'契约缺 #{dom_id}'


def test_modals_structure_and_add_member_form(tmp_path, monkeypatch):
    html = _page_html(tmp_path, monkeypatch)
    assert html.count('sc-modal') >= 4, '3 个档案弹窗 + 1 个页内批量导入弹窗'
    form = _block(html, 'id="addMemberForm"', '</form>')
    for name in ADD_MEMBER_FIELDS:
        assert f'name="{name}"' in form, f'新增成员表单缺字段 {name}'
    assert form.count('data-dict="') == 9, '字典下拉 9 项（data-dict 契约）'
    assert form.count('sc-field__required') == 9, '必填 9 项（红星口径）'


def test_name_seam_injected_and_auto_load(tmp_path, monkeypatch):
    html = _page_html(tmp_path, monkeypatch, query='?name=测试甲')
    m = re.search(r'window\.__RESIDENT_INIT__ = \{ name: ("[^"]*") \};', html)
    assert m, '模板缺 __RESIDENT_INIT__ 注入'
    assert json.loads(m.group(1)) == '测试甲', '?name= 未注入模板'

    js = _js('resident_list.js')
    assert 'window.__RESIDENT_INIT__' in js
    assert 'loadStats();' in js and 'loadData();' in js, '首屏必须自动加载 KPI 与第 1 页'
    assert "on('input'" not in js and 'oninput' not in js.lower(), '性能守卫：严禁对关键词框绑定 oninput 实时检索'

    route = open(os.path.join(BASE, 'routes', 'resident.py'), encoding='utf-8').read()
    assert "request.args.get('name')" in route
    assert 'initial_name=initial_name' in route


def test_js_render_adr022_and_exports():
    js = _js('resident_list.js')
    assert 'adr-badge' in js and 'badge-status' not in js
    assert '#1877C9' not in js and '#4285f4' not in js.lower()
    assert 'window.openDetailModal = openDetailModal;' in js
    assert 'window.loadResidentList = function' in js
    assert '/resident/api/stats' in js
    assert '/resident/api/household-summary' in js
    assert '/resident/api/export?mode=household&' in js
    assert '/resident/api/import' in js


def test_detail_js_contract_ids():
    js = _js('resident_detail_modal.js')
    for dom_id in JS_IDS:
        assert dom_id in js, f'详情 JS 渲染层缺冻结 id #{dom_id}'
    assert "var dicts = ['民族','与户主关系','所在组','政治面貌','学历','健康状态','婚姻状况','兵役状况','开户行']" in js
    for export in ('window.renderDetailModal', 'window.showChangeHeadForm', 'window.deleteMember',
                   'window.editHousehold', 'window.refreshSubsidyOverview'):
        assert export in js, f'详情 JS 全局导出缺失 {export}'


def test_adr022_page_css_present():
    css_path = os.path.join(BASE, 'static', 'css', 'pages', 'resident_list.css')
    assert os.path.exists(css_path), 'resident_list.css 应存在以承载 ADR-022 布局样式'
    css = open(css_path, encoding='utf-8').read()
    assert '#171717' in css and '#1877C9' not in css and '#4285f4' not in css.lower()
