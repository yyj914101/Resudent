# -*- coding: utf-8 -*-
"""tests/test_certificate_structure.py — Patch 190B 证明开具 1:1 交互原型结构契约断言。

校验：
  1) HTML 深度账平衡；
  2) 190B 双模工作台核心 DOM 钩子齐全（拖入 Word 区、常用证明列表、三步速填条、
     可折叠富文本工具条、官方 GB/T 9704 页面设置面板、A4 画布、开具台账、作废/定稿弹窗）；
  3) 富文本工具条命令数 ≥ 11（撤销/重做/加粗/斜体/下划线/四对齐/缩进/列表/清除格式）；
  4) 接入 v4.0 页头 + workflow_shared.css + certificate_v2.css + certificate_v2.js，无旧胶囊残留。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers.structure_assert import analyze, assert_balanced

REQUIRED_IDS = [
    # 顶栏分段切换
    'certAppRoot', 'tabIssueBtn', 'tabLedgerBtn', 'ledgerCount',
    # 左侧栏：拖入 Word + 常用证明 + 新建模板
    'viewIssue', 'wordDropzone', 'docxFileInput', 'btnPickDocx',
    'tplTotalLabel', 'btnNewTemplate', 'tplSearchInput', 'tplList',
    # 右侧栏：三步速填条 + 可折叠富文本工具条 + 变量条 + 临时提示条
    'residentSearchInput', 'residentDropdown', 'purposeInput', 'copiesSelect',
    'btnToggleFormat', 'btnTogglePageSet', 'formatBar',
    'rtBlockSel', 'rtFontSel', 'rtSizeSel', 'rtColorInput',
    'varBar', 'designTplName', 'designCertType',
    'adhocBanner', 'adhocBannerText', 'btnExitAdhoc',
    # A4 画布 + 官方页面设置面板
    'a4Sheet', 'docBody',  # Patch 198 移除 previewSerial（证明编号）
    'pageSettingsPanel', 'btnOfficialDefault',
    'psOrientation', 'psFontFamily', 'psFontSize', 'psLineHeight',
    'psMarginTop', 'psMarginBottom', 'psMarginLeft', 'psMarginRight',
    # 底部操作栏
    'saveTplWrap', 'chkSaveAsTpl', 'newTplNameInput',
    'btnResetCanvas', 'btnSaveDesignedTpl', 'btnIssueAndDownload',
    # 开具台账视图
    'viewLedger', 'ledgerSearch', 'ledgerStatusFilter',
    'ledgerTbody', 'ledgerSummary', 'ledgerPagination',
    # 轻弹窗（作废 / 历史定稿）
    'voidModal', 'voidSerialLabel', 'voidReasonInput', 'btnConfirmVoid',
    'snapshotModal', 'snapshotModalTitle', 'snapshotPaper', 'btnDownloadSnapshot',
]


def _make_app(tmp_path, monkeypatch):
    import config
    db_path = str(tmp_path / "shucun.db")
    monkeypatch.setenv("SHUCUN_DB_PATH", db_path)
    monkeypatch.setenv("SHUCUN_TEMP_DIR", str(tmp_path / "temp"))
    monkeypatch.setenv("SHUCUN_UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setenv("SHUCUN_BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setenv("SHUCUN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SHUCUN_LAN_AUTHORIZED", "1")
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(config, "TEMP_DIR", str(tmp_path / "temp"))
    monkeypatch.setattr(config.Config, "SQLALCHEMY_DATABASE_URI",
                        f"sqlite:///{db_path}?check_same_thread=False")
    monkeypatch.setattr(config.Config, "IMPORTS_DIR", str(tmp_path / "temp" / "imports"))
    from app import create_app
    application = create_app()
    application.config["TESTING"] = True
    return application


def _get_report(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch)
    client = app.test_client()
    with client.session_transaction() as s:
        s['user_id'] = 1
    html = client.get('/certificate/').get_data(as_text=True)
    return html, analyze(html)


class TestCertificateStructure:

    def test_balance_and_js_hooks(self, tmp_path, monkeypatch):
        """HTML 深度账平衡 + 190B 核心 DOM 钩子齐全。"""
        html, r = _get_report(tmp_path, monkeypatch)
        assert_balanced(r)
        missing = [nid for nid in REQUIRED_IDS if nid not in r.elements]
        assert not missing, f'190B 核心 DOM id 缺失：{missing}'

    def test_wysiwyg_canvas_toolbar_and_page_settings(self, tmp_path, monkeypatch):
        """所见即所得 A4 画布 + 完整富文本工具栏 + GB/T 9704 页面设置默认折叠就位。"""
        html, r = _get_report(tmp_path, monkeypatch)
        assert 'cert-paper' in r.elements['a4Sheet'].classes
        assert 'cert-paper' in r.elements['snapshotPaper'].classes
        assert 'contenteditable="true"' in html
        assert html.count('data-command=') >= 11, '富文本工具栏命令按钮数量不足'
        assert 'hidden' in r.elements['formatBar'].classes, '开具页默认应折叠排版工具条'
        assert 'hidden' in r.elements['pageSettingsPanel'].classes, '开具页默认应折叠页面设置面板'

    def test_shell_assets_and_dual_mode_hooks(self, tmp_path, monkeypatch):
        """v4.0 页头 + 共享壳与 190B 静态资源接入 + 无旧胶囊残留。"""
        html, _r = _get_report(tmp_path, monkeypatch)
        assert 'sc-page-head' in html
        assert 'css/pages/workflow_shared.css' in html
        assert 'css/pages/certificate_v2.css' in html
        assert 'js/certificate_v2.js' in html
        assert '#tab=death' not in html and '#tab=import-batch' not in html
