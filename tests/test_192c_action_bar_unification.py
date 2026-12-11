# -*- coding: utf-8 -*-
"""Patch 192C 回归与全站防回潮巡检测试：
1. 全局 CSS 将筛选工具栏 (.sc-toolbar / #searchForm / #rpSearchForm) 内的主按钮自动降级为次级描边；
2. 统一 .sc-page-head 与 .sc-page-head__actions 对齐与换行秩序；
3. 文明实践站、应急安全、安全档案、选举管理、关爱对象、退休人员等重点页面消除同屏重复黑底主按钮。
"""
import os
import re
import subprocess
import sys
import importlib.util

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel_path: str) -> str:
    with open(os.path.join(ROOT, rel_path), encoding="utf-8") as f:
        return f.read()


def _main_body_primary_count(rel_path: str) -> int:
    html = _read(rel_path)
    body = re.split(r'<div[^>]*class="[^"]*\bmodal\b[^"]*"', html)[0]
    return len(re.findall(r'<(?:button|a)[^>]*class="[^"]*sc-btn--primary[^"]*"', body))


def test_global_toolbar_primary_button_demotion_and_header_order():
    css = _read("static/css/components.css")
    assert "Patch 192C" in css
    assert ".sc-toolbar .sc-btn--primary" in css
    assert "#searchForm .sc-btn--primary" in css
    assert "#rpSearchForm .sc-btn--primary" in css
    assert "flex-wrap: wrap;\n  justify-content: flex-end;" in css


def test_key_pages_single_primary_button_in_main_body():
    assert _main_body_primary_count("templates/civilization/index.html") == 1
    assert _main_body_primary_count("templates/safety/emergency.html") == 1
    assert _main_body_primary_count("templates/safety/archive.html") == 1


def test_secondary_demotions_preserve_functional_ids():
    civ = _read("templates/civilization/index.html")
    assert 'class="sc-btn sc-btn--secondary cv-btn" id="openKvModalBtn2"' in civ
    assert 'class="sc-btn sc-btn--secondary cv-btn" id="newAlbumFolderBtn"' in civ

    care = _read("templates/care/target_list.html")
    assert 'class="sc-btn sc-btn--secondary" id="btnPullSpecialEldersBar"' in care

    ret = _read("templates/pension/retired.html")
    assert 'class="sc-btn sc-btn--secondary rp-btn-sm" id="btnRpBannerRelink"' in ret


def _load_scanner():
    path = os.path.join(ROOT, "scripts", "checks", "scan_action_bars.py")
    spec = importlib.util.spec_from_file_location("scan_action_bars_t", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_sitewide_action_bar_gate_is_clean():
    script = os.path.join(ROOT, "scripts", "checks", "scan_action_bars.py")
    proc = subprocess.run([sys.executable, script], cwd=ROOT,
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "OK" in proc.stdout


def test_scanner_semantics_duplicate_toolbar_tab():
    mod = _load_scanner()

    dup = ('<div><button class="sc-btn sc-btn--primary">A</button>'
           '<button class="sc-btn sc-btn--primary">B</button></div>')
    s = mod.ActionBarScanner()
    s.feed(dup)
    assert len(s.hits) == 2

    toolbar = ('<div class="sc-toolbar">'
               '<button class="sc-btn sc-btn--primary">查询</button></div>'
               '<button class="sc-btn sc-btn--primary">新增</button>')
    s = mod.ActionBarScanner()
    s.feed(toolbar)
    assert len(s.hits) == 1

    tab = ('<div role="tablist">'
           '<button role="tab" data-db-tab="ledger" class="sc-btn sc-btn--primary">台账</button>'
           '</div>')
    s = mod.ActionBarScanner()
    s.feed(tab)
    assert len(s.hits) == 0

    label = ('<label class="sc-btn sc-btn--primary"><input type="file"></label>'
             '<button class="sc-btn sc-btn--primary">动作</button>')
    s = mod.ActionBarScanner()
    s.feed(label)
    assert len(s.hits) == 2
