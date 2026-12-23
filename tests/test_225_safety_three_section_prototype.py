# -*- coding: utf-8 -*-
"""Patch 225 回归测试：安全工作（/safety/）ADR-022 单屏三段式原型对齐与多 Sheet 归组预览。"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding='utf-8')


def test_225_safety_three_section_html_structure(isolated_app_factory):
    """页头仅两主按钮、取消三页签、左栏目录树 + 右栏三段式同屏 + 极简更多菜单。"""
    app = isolated_app_factory()
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = 'admin'
        sess['role_id'] = 1
        sess['role_name'] = '超级管理员'
        sess['perms'] = {'schema_version': 3, 'safety.view': True}

    resp = client.get('/safety/')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    # 页头仅两个主按钮，取消顶部三页签与冗余统计胶囊
    assert '21 类安全档案目录与数据台账' in html
    assert 'id="btnSfQuickV2"' in html
    assert '+ 导入 Excel 建台账' in html
    assert 'id="btnSfQuickWord"' in html
    assert '+ 上传安全 .docx 表单' in html
    assert 'id="safetyMainTabs"' not in html
    assert 'id="archivePill"' not in html
    assert 'id="safetyEmergencyPane"' not in html

    # 三段顺序：卡1目录内容 -> 卡2 V2数据预览(默认收起) -> 卡3 Word表单
    idx_list = html.index('id="listCard"')
    idx_prev = html.index('id="sfInlinePreviewCard"')
    idx_word = html.index('id="safetyWordPane"')
    assert idx_list < idx_prev < idx_word
    assert 'id="sfInlinePreviewCard" style="display:none"' in html

    # 极简 ··· 运维菜单收录新建子目录与打包下载
    assert 'id="btnSfMoreOps"' in html
    assert 'id="btnNewFolder"' in html
    assert 'id="btnZipDir"' in html

    # 卡 2 胶囊与底栏、卡 3 精简配置
    assert 'id="sfPreviewSheets"' in html
    assert 'id="sfPreviewFootInfo"' in html
    assert 'id="btnSfClosePreview"' in html
    assert 'compact: true' in html
    assert '可在线填报与居民信息自动回填' in html


def test_225_safety_css_and_js_invariants():
    """校验 220px 左栏、3 列节点网格、2 列 Word 网格、多 Sheet 自动归组与 R12 标注逻辑。"""
    css = _read('static/css/pages/safety_archive.css')
    assert 'grid-template-columns: 220px minmax(0, 1fr);' in css
    assert 'minmax(255px, 1fr)' in css
    assert 'repeat(2, minmax(0, 1fr))' in css

    js = _read('static/js/pages/safety_archive.js')
    assert 'function groupNodesForCards(' in js
    assert 'function isR12Field(' in js
    assert '>数据预览</button>' in js
    assert 'selectDefaultDir' in js
    assert 'list.length <= 1' in js

    wjs = _read('static/js/pages/module_word_docs.js')
    assert 'var compact = !!opts.compact;' in wjs
    assert '居民回填预览' in wjs
    assert '自动识别可回填字段' in wjs


def test_225_adr016_routes_and_api_list_per_page(isolated_app_factory):
    """ADR-016 门禁：/safety/、/safety/api/* 与 BLUEPRINT_MODULES['safety'] 不动；api_list 支持 per_page。"""
    from utils.permissions import BLUEPRINT_MODULES
    assert 'safety' in BLUEPRINT_MODULES

    app = isolated_app_factory()
    rules = {r.rule for r in app.url_map.iter_rules()}
    for required in (
        '/safety/',
        '/safety/api/children',
        '/safety/api/list',
        '/safety/api/path',
        '/safety/api/table/create-multi',
        '/safety/emergency',
    ):
        assert required in rules

    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = 'admin'
        sess['role_id'] = 1
        sess['role_name'] = '超级管理员'
        sess['perms'] = {'schema_version': 3, 'safety.view': True}

    r_default = client.get('/safety/api/list?node_id=0')
    assert r_default.status_code == 200
    assert r_default.get_json()['success'] is True

    r_wide = client.get('/safety/api/list?node_id=0&per_page=200')
    assert r_wide.status_code == 200
    data = r_wide.get_json()['data']
    assert data['page'] == 1
    assert data['pages'] == 1
    assert len(data['items']) >= 20
