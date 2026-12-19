# -*- coding: utf-8 -*-
"""tests/test_191b_dynatable_and_wizard_ux.py — Patch 191B 万能软表一步直传 + 居民增强向导极简化测试。"""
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


def test_dynatable_upload_foolproof_copy_and_safe_strip():
    html = _read('templates/dynatable/upload.html')
    assert '懒人' not in html
    assert '自动识别表头结构' in html
    assert 'id="v2SafeStrip"' in html
    assert '一键建表并打开' in html
    assert '高级选项（一般不用点' in html
    for dom_id in ('v2DropZone', 'v2FileInput', 'v2PickBtn', 'v2QuickConfirm',
                   'v2GroupInput', 'v2ModuleSelect', 'v2CreateBatchBtn', 'v2AdvancedBox'):
        assert 'id="%s"' % dom_id in html, dom_id
    assert '<details id="v2AdvancedBox"' in html and '<details id="v2AdvancedBox" open' not in html

    js = _read('static/js/pages/dynatable_v2_upload.js')
    for jargon in ('引擎', '工作簿'):
        assert jargon not in html and jargon not in js

    css = _read('static/css/pages/dynatable_v2.css')
    assert '.dtv2-safe-strip' in css
    assert '--c-ok-bg' not in css and '#ECFDF5' not in css

    _check_syntax('static/js/pages/dynatable_v2_upload.js')


def test_resident_import_wizard_foolproof_simplification():
    body = _read('templates/resident_enhance/_import_wizard_body.html')
    for text in ('1 选表格', '2 核对列名', '3 检查结果', '4 完成导入'):
        assert text in body
    assert 'id="mapping-auto-summary"' in body
    assert 'rw-adv-details' in body
    assert '下一步：检查数据' in body
    assert '确认无误，开始导入' in body
    for dom_id in ('file', 'customDrop', 'customStaged', 'customStagedName',
                   'profile-select', 'btn-apply-profile', 'mapping-list',
                   'btn-save-mapping', 'btn-back-mapping', 'btn-execute'):
        assert 'id="%s"' % dom_id in body, dom_id

    add_html = _read('templates/resident/add.html')
    assert '任意表直接导：' in add_html
    assert '下一步：读取表格' in add_html

    css = _read('static/css/pages/resident_add.css')
    assert '.rw-safe-strip' in css
    assert '.rw-adv-details' in css
    assert '--c-ok-bg' not in css and '#ECFDF5' not in css

    js = _read('static/js/import_wizard.js')
    assert 'mapping-auto-summary' in js
    assert '保留为附加信息（不丢数据）' in js
    assert 'ext_data' not in body and 'ext_data' not in js
    _check_syntax('static/js/import_wizard.js')
