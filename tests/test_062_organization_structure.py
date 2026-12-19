# -*- coding: utf-8 -*-
"""tests/test_062_organization_structure.py — 组织架构页 v4.0 结构守卫（062 首页）。

真源：照单施工-6页字段清单 §一 + 组件-handoff v1.5 + 页面-handoff v1.0 §三。
守护：
  1) 065 胶囊：module_tabs('org') 渲染且「组织架构」唯一激活（#tab=structure）
  2) 页头：sc-page-head + 页头区唯一主按钮（§2.2 每屏最多 1 个 primary）
  3) 表格：sc-table 11 列 + JS 契约 id（dataTable/tableBody/pagination/pageStat）
  4) 搜索：#searchForm 三字段（name/org_type/is_current）
  5) 弹窗：sc-modal + 冻结 id（formModal/dataForm/modalTitle/editId）+ 10 字段 + 必填星
  6) JS 渲染层：徽章/行内操作已换 sc-（BS badge/btn 残留即红）
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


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


def _page_html(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch)
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = 1  # 首装种子 admin（organization.view 经 '*' 全权）
    resp = client.get('/organization/')
    assert resp.status_code == 200
    return resp.get_data(as_text=True)


def _head_section(html):
    m = re.search(r'<header class="sc-page-head">.*?</header>', html, re.S)
    assert m, '缺 sc-page-head 页头'
    return m.group(0)


def test_chips_org_group_active(tmp_path, monkeypatch):
    html = _page_html(tmp_path, monkeypatch)
    assert '组织架构' in html and '党员管理' in html and '党费缴纳' in html
    assert html.count('sc-chip is-active') == 1
    assert re.search(r'class="sc-chip is-active"[^>]*href="[^"]*#tab=structure"', html)


def test_page_head_single_primary(tmp_path, monkeypatch):
    html = _page_html(tmp_path, monkeypatch)
    head = _head_section(html)
    assert '组织架构' in head
    assert head.count('sc-btn--primary') == 1, '页头区主按钮必须唯一（§2.2）'
    assert '新增成员' in head and '导出' in head


def test_dynamic_columns_schema_with_contract_ids(tmp_path, monkeypatch):
    """180 物理表口径：表头改 JS 动态渲染（orgThead 空骨架+getColumnsForType 分组专属列
    +6 块机构分栏卡）；11 固定列 SSR 旧契约退役。"""
    html = _page_html(tmp_path, monkeypatch)
    for dom_id in ('dataTable', 'tableBody', 'pagination', 'pageStat', 'searchForm', 'orgThead', 'orgSubtabs'):
        assert f'id="{dom_id}"' in html, f'缺 JS 契约节点 #{dom_id}'
    # SSR 表头为空骨架（列由 JS 按机构组动态渲染）
    assert '<thead class="sc-table__head" id="orgThead"></thead>' in html
    assert 'sc-table-wrap' in html
    js = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           'static', 'js', 'pages', 'organization_list.js'), encoding='utf-8').read()
    # 6 分栏卡：全部机构+5 规范类（A 组党委/居委 + B 组监督/小组长/代表）
    for key in ("'ALL'", "'党委成员'", "'居委成员'", "'居务监督委员会'", "'居民小组长'", "'居民代表'"):
        assert key in js, f'缺分栏卡 {key}'
    # A 组专属列（入党时间）/B 组专属列（所在小组）在列 schema 中
    assert "'入党时间'" in js and "'所在小组'" in js
    assert 'getColumnsForType' in js


def test_search_form_three_fields(tmp_path, monkeypatch):
    html = _page_html(tmp_path, monkeypatch)
    form = re.search(r'<form class="org-toolbar"[^>]*>.*?</form>', html, re.S)
    assert form, '缺搜索工具条'
    body = form.group(0)
    for frag in ('name="name"', 'name="org_type"', 'id="search_org_type"',
                 'name="is_current"', '全部状态', '现任', '离任', '查询'):
        assert frag in body, f'搜索工具条缺 {frag}'


def test_modal_sc_structure_and_fields(tmp_path, monkeypatch):
    html = _page_html(tmp_path, monkeypatch)
    for dom_id in ('formModal', 'dataForm', 'modalTitle', 'editId'):
        assert f'id="{dom_id}"' in html
    # 151→180：编辑弹窗 ADR-022 居中卡片（180 去掉 modal-lg，org-modal-dialog 保留）
    assert 'modal-dialog modal-dialog-centered org-modal-dialog' in html
    assert 'org-d2-dialog' in html and 'id="orgDetailBody"' in html, '180 详情弹窗 org-d2-dialog 契约'
    # 渲染输出无 Jinja 标记：从弹窗起点截到文档尾（其后仅 extra_js 脚本）
    body = html[html.index('id="formModal"'):]
    fields = re.findall(r'class="sc-field(?: sc-field--[-\w]+)?"', body)
    # 180 物理表口径：弹窗扩为 13 可见 sc-field（机构分类/姓名/序号/性别/年龄/文化/职位/
    # 入党时间/所在小组/政治面貌/身份证/电话/分工 + remark/is_current 行），必填 2 处不变
    assert len(fields) == 13, f'弹窗应 13 个可见 sc-field（180 物理列扩展），实得 {len(fields)}'
    for fname in ('f_serial_no', 'f_gender', 'f_age', 'f_education', 'f_join_party_date',
                  'f_village_group', 'f_division', 'f_remark'):
        assert ('id="' + fname + '"') in body, '180 弹窗缺 ' + fname
    assert re.search(r'<input type="hidden" name="id" id="editId">', body)
    # 必填：机构分类 / 姓名（前端 required + 红星）
    assert body.count('sc-field__required') == 2
    # 180：机构分类改 5 规范类固定 select（物理表口径分类封闭，datalist 手填退役）
    assert '<select class="sc-select" name="org_type" id="f_org_type" required>' in body
    assert '党委成员（A组）' in body and '居民代表（B组）' in body
    assert 'id="orgTypeDatalist"' not in body
    assert 'name="name" id="f_name" placeholder="请输入姓名" required' in body
    # 151：职务/政治面貌改 datalist 组合框（已同步值不再被旧下拉失配）
    assert 'id="f_position" list="orgPositionDatalist"' in body
    assert 'id="f_politics_status" list="orgPoliticsDatalist"' in body
    # 现任 checkbox 默认勾选（js:33 新增态置 True）
    assert re.search(r'name="is_current" id="f_is_current"[^>]*checked', body)
    # 180 主按钮 4 处：页头新增 + 弹窗保存 + 详情转编辑 d2BtnEdit + 名册导入向导 btnRunRosterImport
    assert html.count('sc-btn--primary') == 4


def test_js_wellformed_and_parses():
    """151 回归守卫（180 改写）：organization_list.js 结构完整——180 重写为函数式
    （无对象字面量 onLoaded 键），守卫改为钉关键函数在位+括号配平（防截断/假死）。"""
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    js_path = os.path.join(base, 'static', 'js', 'pages', 'organization_list.js')
    with open(js_path, encoding='utf-8') as f:
        src = f.read()
    assert 'function renderTable' in src and 'function getColumnsForType' in src, '180 关键函数在位'
    # 括号配平粗检：IIFE 结构完整（防截断/防手改半行）
    for a, b in (('{', '}'), ('(', ')'), ('[', ']')):
        assert src.count(a) == src.count(b), f'{a}{b} 数量不配平'


def test_js_row_renders_use_sc_components():
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    js_path = os.path.join(base, 'static', 'js', 'pages', 'organization_list.js')
    with open(js_path, encoding='utf-8') as f:
        js = f.read()
    assert 'sc-badge sc-badge--success' in js and 'sc-badge--muted' in js
    assert 'sc-row-actions' in js and 'is-danger' in js
    assert 'class="badge' not in js, 'BS 徽章残留'
    assert 'class="btn ' not in js, 'BS 行内按钮残留'
    assert 'pageStat' in js, '缺分页统计回填（onLoaded → #pageStat）'
