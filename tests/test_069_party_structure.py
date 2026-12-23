# -*- coding: utf-8 -*-
"""tests/test_069_party_structure.py — 党员列表页 ADR-022 结构守卫（176 同步升级）。

守护：
  1) 065 胶囊：module_tabs('org', 'party') 渲染且「党员管理」唯一激活（#tab=party）
  2) 页头：sc-page-head（标题/副标题/操作钮）+ 页头区唯一主按钮（新增党员）
  3) 6 卡联动 KPI + 支部快筛与流动快筛轨道 + 统一关键词框（零 oninput 密文风暴）
  4) 9 列高密度紧凑表格 + 分页契约 id（tb/fi/pg）
  5) 弹窗：详情 dtModal（3 页签）+ 新增/编辑 fmModal（含流动 4 要素专区）+ 页内导入 impModal（File Drop Zone）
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
        sess['user_id'] = 1
    resp = client.get('/party/')
    assert resp.status_code == 200
    return resp.get_data(as_text=True)


def _slice(html, start, end):
    i = html.index(start)
    j = html.index(end, i)
    return html[i:j]


def test_chips_party_active(tmp_path, monkeypatch):
    html = _page_html(tmp_path, monkeypatch)
    assert '组织架构' in html and '党员管理' in html and '党费缴纳' in html
    assert html.count('sc-chip is-active') == 1
    assert re.search(r'class="sc-chip is-active"[^>]*href="[^"]*#tab=party"', html)


def test_page_head_title_meta_single_primary(tmp_path, monkeypatch):
    html = _page_html(tmp_path, monkeypatch)
    head = _slice(html, '<header class="sc-page-head">', '</header>')
    assert '党员管理' in head
    assert 'sc-page-head__meta' in head
    assert head.count('sc-btn--primary') == 1, '页头区主按钮必须唯一'
    assert 'id="btnAdd"' in head and '新增党员' in head
    for frag in ('btnSyncResidents', 'btnImportOpen', 'btnExport'):
        assert frag in head


def test_six_kpis_and_rails(tmp_path, monkeypatch):
    html = _page_html(tmp_path, monkeypatch)
    assert html.count('class="pm-kpi-card') == 6
    for dom_id in ('kpiAll', 'kpiHome', 'kpiFloating', 'kpiUnmanaged', 'kpiRetired', 'kpiTransferred',
                   'branchRail', 'quickRail', 'activeChips', 'pwPrivacySwitch'):
        assert f'id="{dom_id}"' in html, f'缺布局节点 #{dom_id}'


def test_table_16_columns_with_contract_ids(tmp_path, monkeypatch):
    """179（主理人 P1 一.2.2）：党员列表 9 合并列拆为 16 单字段列（完整保留四维状态列）。"""
    html = _page_html(tmp_path, monkeypatch)
    for dom_id in ('tb', 'fi', 'pg', 'searchKeyword', 'sType', 'sPartyStatus',
                   'sInflowMgmt', 'btnSearch', 'btnReset'):
        assert f'id="{dom_id}"' in html, f'缺 JS 契约节点 #{dom_id}'
    thead = re.search(r'<thead class="sc-table__head">.*?</thead>', html, re.S)
    assert thead, '缺 sc-table__head'
    cols = re.findall(r'<th class="sc-table__th[^"]*"[^>]*>([^<]+)</th>', thead.group(0))
    assert cols == ['#', '姓名', '性别', '年龄', '身份证号', '联系电话',
                    '入党时间', '转正时间', '党龄', '所在支部', '党员状态（四维）',
                    '流动去向', '家庭住址', '党费情况', '备注', '操作']
    assert 'sc-table-wrap' in html
    assert 'class="sc-table sc-table--dense"' in html


def test_modals_sc_structure_and_extended_fields(tmp_path, monkeypatch):
    html = _page_html(tmp_path, monkeypatch)
    form_slice = _slice(html, 'id="fmModal"', 'id="impModal"')
    assert 'class="modal-content sc-modal sc-modal--lg"' in form_slice
    for dom_id in ('fm', 'fid', 'fmTitle', 'fmName', 'fmIdCard', 'fmGender', 'fmBirth',
                   'fmNation', 'fmMemberIdentity', 'fmMemberMobility',
                   'fmEmploymentStatus', 'fmPartyStatus',
                   'fmOutflowDest', 'fmMobilityReason', 'fmOutflowDate',
                   'fmManagedInflow', 'fmFeeNote', 'fmRemark', 'mobilityBox'):
        assert f'id="{dom_id}"' in form_slice, f'编辑弹窗缺字段 #{dom_id}'
    imp_slice = html[html.index('id="impModal"'):]
    for dom_id in ('impMode', 'impFile', 'impRes', 'impDrop', 'impStaged', 'impSubmit'):
        assert f'id="{dom_id}"' in imp_slice, f'导入弹窗缺契约节点 #{dom_id}'
    assert '/party/api/template' in imp_slice


def test_components_sc_modal_pointer_events_auto():
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    css_path = os.path.join(base, 'static', 'css', 'components.css')
    with open(css_path, encoding='utf-8') as f:
        css = f.read()
    block = re.search(r'\.sc-modal \{([^}]*)\}', css)
    assert block and 'pointer-events: auto' in block.group(1)


def test_js_contract_intact_and_no_oninput():
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    js_path = os.path.join(base, 'static', 'js', 'pages', 'party_list.js')
    with open(js_path, encoding='utf-8') as f:
        js = f.read()
    for frag in ("$('#tb')", "$('#fi')", "$('#pg')", 'col-index', 'col-name',
                 '/party/api/summary', '/party/api/list', '/party/api/save', '/party/api/import'):
        assert frag in js, f'party_list.js 契约缺失：{frag}'
    assert "on('input'" not in js and 'oninput' not in js.lower(), '性能守卫：严禁实时键入检索'
