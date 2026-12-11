# -*- coding: utf-8 -*-
"""tests/test_191c_word_form_and_dedup.py — Patch 191C Word 工作台极简对齐 + 文明/选举去重测试。"""
import glob
import os
import shutil
import subprocess

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    with open(os.path.join(BASE, rel), 'r', encoding='utf-8') as f:
        return f.read()


def _find_node():
    """node 可能不在 PATH（Windows 开发机常见）：先查 PATH，再查随包运行时。"""
    exe = shutil.which('node')
    if exe:
        return exe
    for pat in (
        os.path.expandvars(r'%USERPROFILE%\.cache\codex-runtimes\*\dependencies\node\bin\node.exe'),
        os.path.expandvars(r'%LOCALAPPDATA%\Programs\nodejs\node.exe'),
        r'C:\Program Files\nodejs\node.exe',
    ):
        hits = glob.glob(pat)
        if hits:
            return hits[0]
    return None


def _check_syntax(rel):
    node = _find_node()
    if not node:
        pytest.skip('本机未找到 node，跳过语法校验（不伪造通过）')
    res = subprocess.run([node, '--check', os.path.join(BASE, rel)],
                         capture_output=True, text=True)
    assert res.returncode == 0, res.stderr


def test_word_form_foolproof_alignment():
    html = _read('templates/word_form/index.html')
    for token in (
        'wf-safe-strip',
        '操作 3 步走',
        '① 填表与打印（常用）',
        '② 调字号行高',
        '③ 高级：设自动填表字段',
        '一键自动填表',
        '＋ 上传 Word 表格 (.docx)',
        'A4 竖版（常见）',
        'A4 横版（宽表）',
        '自动缩放到一页宽',
    ):
        assert token in html, f'word_form/index.html 缺少: {token}'
    for raw in ('#ECFDF5', '#BBF7D0', '#166534'):
        assert raw not in html, f'word_form/index.html 仍有裸色值: {raw}'

    for req_id in (
        'wfBtnUploadDocx', 'wfDocxInput', 'wfTplList', 'wfRecList',
        'wfModeChips', 'wfFillToolbar', 'wfBtnAutoFill', 'wfBtnExportDocx',
        'wfBtnPrintPreview', 'wfFormatBar', 'wfBindBar', 'wfPaperBar', 'wfCanvas',
    ):
        assert f'id="{req_id}"' in html, f'word_form/index.html 丢失 id: {req_id}'

    js = _read('static/js/pages/word_form.js')
    assert '已自动适配一页宽（打印不会超页）' in js
    assert '已自动缩放到一页宽' in js
    assert '严格适配单页宽' not in js
    _check_syntax('static/js/pages/word_form.js')


def test_civilization_dedup_and_election_plain_language():
    civ = _read('templates/civilization/index.html')
    assert 'civWordDocInputTop' not in civ, '文明实践页头重复 Word 上传按钮应已去重'
    assert 'id="civWordDocInput"' in civ
    assert 'id="conventionDocxInput"' in civ
    assert 'utils/docx_form_engine.py' not in civ
    for jargon in ('Word 通用引擎', 'Word 引擎', 'Excel 通用引擎', 'module_key=civilization'):
        assert jargon not in civ, f'文明实践页仍残留技术术语: {jargon}'

    civ_js = _read('static/js/pages/civilization.js')
    assert 'civWordDocInputTop' not in civ_js
    assert 'civWordDocInput' in civ_js
    for jargon in ('Word 通用引擎', 'Word 引擎', 'Excel 通用引擎', 'docx_form_engine'):
        assert jargon not in civ_js, f'文明实践脚本仍残留可见术语: {jargon}'
    _check_syntax('static/js/pages/civilization.js')

    el = _read('templates/election/index.html')
    assert 'id="elWordUploadInput"' in el
    assert '按 module_key=election 挂载' not in el
    for jargon in ('Word 通用引擎', 'module_key=election', 'docx_form_engine'):
        assert jargon not in el, f'选举页仍残留技术术语: {jargon}'

    el_js = _read('static/js/pages/election_ext.js')
    assert 'Word 通用引擎' not in el_js
    assert '暂无换届 Word 公文，点击右上角「上传换届 .docx」即可添加。' in el_js
    _check_syntax('static/js/pages/election_ext.js')
