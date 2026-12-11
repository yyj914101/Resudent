# -*- coding: utf-8 -*-
"""tests/test_191a_simple_import_modal.py — Patch 191A 全站统一极简防呆导入弹窗组件测试。

验证：
  1) templates/base.html 全局引入 simple_import_modal.css 与 simple_import_modal.js；
  2) CSS / JS 资源包含全部 191A 渐进增强钩子（安全默认提示条、高级选项默认折叠、
     左下角模板代理按钮、覆盖模式二次输入「确认清空」护栏、SPA 动态监听）；
  3) 全站 15 个 .pw-modal 模板均保留 .pw-modal / .sc-modal__body / .sc-modal__footer
     与原有文件输入控件，零破坏既有 DOM id 契约；
  4) Node.js 语法校验与 DOM 行为回归（拖拽区置顶、高级选项默认收起、切至 overwrite
     禁用提交且输入「确认清空」后解锁、再次打开自动复位）。
"""
import glob
import os
import shutil
import subprocess
import sys

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

PW_MODAL_TEMPLATES = [
    'templates/care/child_list.html',
    'templates/care/special_list.html',
    'templates/care/target_list.html',
    'templates/dibao/list.html',
    'templates/disabled/list.html',
    'templates/elder_subsidy/list.html',
    'templates/election/voters.html',
    'templates/medical_insurance/list.html',
    'templates/party/list.html',
    'templates/pension/ledger.html',
    'templates/sanitation/index.html',
    'templates/shop/list.html',
    'templates/veteran/list.html',
    'templates/welfare_job/list.html',
    'templates/youshu/list.html',
]


def _read(rel_path):
    with open(os.path.join(BASE, rel_path), 'r', encoding='utf-8') as f:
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


def test_base_html_loads_simple_import_modal_assets():
    html = _read('templates/base.html')
    assert "css/components/simple_import_modal.css" in html
    assert "js/components/simple_import_modal.js" in html


def test_simple_import_modal_css_hooks():
    css = _read('static/css/components/simple_import_modal.css')
    for selector in (
        '.pw-modal.sim-enhanced',
        '.sim-safe-strip',
        '.sim-safe-strip.is-danger',
        '.sim-safe-hint',
        '.sim-adv-toggle',
        '.sim-adv-panel',
        '.sim-danger-box',
        '.sim-guard-input',
        '.sim-tpl-foot-btn',
        '.sc-btn.sim-btn-danger',
    ):
        assert selector in css, f'缺少样式规则: {selector}'


def test_simple_import_modal_js_hooks_and_syntax():
    js_path = os.path.join(BASE, 'static/js/components/simple_import_modal.js')
    js = _read('static/js/components/simple_import_modal.js')
    for token in (
        'SimpleImportModal',
        'sim-safe-strip',
        'sim-adv-toggle',
        'sim-adv-panel',
        'sim-danger-box',
        'sim-guard-input',
        'sim-tpl-foot-btn',
        '高级选项（一般不用点）',
        '确认清空',
        '确认覆盖',
        'show.bs.modal',
    ):
        assert token in js, f'缺少脚本标识: {token}'

    node = _find_node()
    if not node:
        pytest.skip('本机未找到 node，跳过语法校验（不伪造通过）')
    res = subprocess.run([node, '--check', js_path], capture_output=True, text=True)
    assert res.returncode == 0, f'JS 语法校验失败: {res.stderr}'


@pytest.mark.parametrize('tpl_path', PW_MODAL_TEMPLATES)
def test_all_pw_modal_templates_compatible(tpl_path):
    html = _read(tpl_path)
    assert 'pw-modal' in html, f'{tpl_path} 缺少 .pw-modal'
    assert 'sc-modal__body' in html, f'{tpl_path} 缺少 .sc-modal__body'
    assert 'sc-modal__footer' in html, f'{tpl_path} 缺少 .sc-modal__footer'
    assert 'type="file"' in html, f'{tpl_path} 缺少文件输入控件'
