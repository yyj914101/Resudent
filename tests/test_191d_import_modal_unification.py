# -*- coding: utf-8 -*-
"""tests/test_191d_import_modal_unification.py — Patch 191D 全站导入弹窗补齐统一 + 遮挡堆叠清零测试。

验证：
  1) 原先漏网的 6 个模块全部接入 .pw-modal / SimpleImportModal；
  2) 组织架构、民兵、应急三处新弹窗结构与入口契约；
  3) 191A 已验证的稳健逻辑（提交按钮白名单 / 三种已选文件识别 / 不自锁按钮 /
     多工作表自动展开 / 页脚模板条代理 / 必填字段不折叠）未被 191D 重写回退；
  4) 党员发展、党员管理、医保三处布局与折叠修复；
  5) 全部改动 JS 通过 node --check。
"""
import glob
import os
import shutil
import subprocess

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

NEWLY_UNIFIED_TEMPLATES = [
    'templates/organization/list.html',
    'templates/organization/militia.html',
    'templates/party/development.html',
    'templates/resident/list.html',
    'templates/pension/retired.html',
    'templates/safety/emergency.html',
]

# 191A 15 个 + 191D 6 个 = 21 个业务台账导入弹窗
ALL_PW_MODAL_TEMPLATES = [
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
] + NEWLY_UNIFIED_TEMPLATES

MODIFIED_JS = [
    'static/js/components/simple_import_modal.js',
    'static/js/pages/organization_list.js',
    'static/js/pages/militia_list.js',
    'static/js/pages/safety_emergency.js',
]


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


@pytest.mark.parametrize('tpl_path', NEWLY_UNIFIED_TEMPLATES)
def test_newly_unified_modals_have_pw_modal_and_file_input(tpl_path):
    html = _read(tpl_path)
    assert 'pw-modal' in html, f'{tpl_path} 未接入 .pw-modal'
    assert 'type="file"' in html, f'{tpl_path} 缺少文件输入控件'


def test_all_21_business_modals_are_unified():
    assert len(ALL_PW_MODAL_TEMPLATES) == 21
    for tpl_path in ALL_PW_MODAL_TEMPLATES:
        assert 'pw-modal' in _read(tpl_path), f'{tpl_path} 未接入统一导入弹窗'


def test_component_keeps_191a_hardening():
    js = _read('static/js/components/simple_import_modal.js')
    for token in (
        'SUBMIT_IDS',
        'btnRunRosterImport',
        'btnMilitiaImportSubmit',
        'btnEmImportSubmit',
        'devImportSubmit',
        'KEEP_VISIBLE_FIELD_IDS',
        'hasPickedFile',
        'lockedByUs',
        'footTplBar',
        'data-sim-manual-submit',
        '.rp-modal__body',
        '.rp-drop-zone',
        '.rq-drop-zone',
        '[data-sim-keep="1"]',
        'MutationObserver',
    ):
        assert token in js, f'191D 组件丢失 191A 关键逻辑: {token}'
    # 三种已选文件识别（input / staged / 已选择标题）与安全解锁
    assert 'fileInput.files' in js
    assert "'已选择'" in js or '已选择' in js
    assert 'submitBtn.disabled = !hasPickedFile' in js


def test_css_prevents_vertical_stacking_and_label_overlap():
    css = _read('static/css/components/simple_import_modal.css')
    assert 'flex-direction: column;' in css
    assert '.pw-modal.sim-enhanced .sc-field' in css
    assert '.pw-modal.sim-enhanced .sc-field__label' in css
    assert 'width: auto;' in css
    assert '.pw-modal.sim-enhanced .sc-modal__body' in css
    assert '.pw-modal.sim-enhanced .rp-modal__body' in css
    assert 'gap: 14px;' in css
    assert '.pw-modal.sim-enhanced .pw-drop' in css


def test_specific_module_fixes():
    # 医保保留参保险种在主区可见，同时 191A 的导入批次也不能被折叠
    mi = _read('templates/medical_insurance/list.html')
    assert 'data-sim-keep="1"><label class="sc-field__label">参保险种</label>' in mi
    assert 'id="importBatchInput"' in mi

    # 党员发展不再将「默认所属党支部（选填）」挤在 2 列栅格中导致文字遮挡
    pd = _read('templates/party/development.html')
    assert 'grid-template-columns:1fr 1fr' not in pd
    assert 'pw-tplbar' in pd
    assert 'id="devImportDropZone" class="pw-drop"' in pd
    assert 'id="devImportSubmit"' in pd

    # 民兵管理由直接拉起本地文件夹升级为统一弹窗（选文件 → 确认 → 开始导入）
    mil = _read('templates/organization/militia.html')
    assert 'id="btnMilitiaImportOpen"' in mil
    assert 'id="militiaImportModal"' in mil
    assert 'id="btnMilitiaImportSubmit"' in mil
    assert 'type="button"' in mil

    # 组织架构去掉 R12 / A/B 组 / 物理表术语并升级为拖拽投放区，保留多工作表勾选区
    org = _read('templates/organization/list.html')
    org_js = _read('static/js/pages/organization_list.js')
    assert 'R12' not in org and 'R12' not in org_js
    assert 'A/B' not in org and 'A/B' not in org_js
    assert '物理表' not in org and '物理表' not in org_js
    assert 'id="rosterDropZone" class="pw-drop"' in org
    assert 'id="rosterSheetWrap"' in org and 'data-sim-keep="1"' in org

    # 应急管理 3 个入口共用一个统一弹窗，标题按入口切换
    em = _read('templates/safety/emergency.html')
    em_js = _read('static/js/pages/safety_emergency.js')
    assert 'id="emImportModal"' in em
    assert 'id="emImportDropZone" class="pw-drop"' in em
    assert 'id="btnEmImportSubmit"' in em
    assert em.count('id="emImportModal"') == 1
    for target in ('teams', 'supplies', 'duty'):
        assert "data-em-import=\"%s\"" % target in em
    assert 'emImportModalTitle' in em_js
    assert 'pendingEmImportFile' in em_js

    # 居民主档覆盖模式进入统一防误删护栏
    resident = _read('templates/resident/list.html')
    assert 'name="importMode" value="overwrite"' in resident
    assert 'pw-modal' in resident

    # 退休人员使用 rp-modal 体系，也纳入统一增强
    retired = _read('templates/pension/retired.html')
    assert 'rp-modal__body' in retired
    assert 'rp-modal__footer' in retired
    assert 'rp-drop-zone' in retired


@pytest.mark.parametrize('js_path', MODIFIED_JS)
def test_modified_js_syntax_ok(js_path):
    node = _find_node()
    if not node:
        pytest.skip('本机未找到 node，跳过语法校验（不伪造通过）')
    res = subprocess.run([node, '--check', os.path.join(BASE, js_path)], capture_output=True, text=True)
    assert res.returncode == 0, f'{js_path} 语法错误: {res.stderr}'
