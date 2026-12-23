# -*- coding: utf-8 -*-
"""tests/test_244_spa_script_cache.py - Patch 244 SPA script compile cache guards."""
import os


def test_spa_script_compile_cache_present():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    js = open(os.path.join(root, 'static', 'js', 'spa.js'), encoding='utf-8').read()
    assert 'var SPA_SCRIPT_FN_CACHE = {};' in js
    assert 'var SPA_INLINE_FN_CACHE = {};' in js
    assert 'function compileScriptText(code, url)' in js
    assert 'function replayScriptText(code, url)' in js
    assert 'function runInlineScript(code)' in js
    assert 'SPA_SCRIPT_FN_CACHE[url] = fn;' in js
    assert 'runInlineScript(s.code);' in js
    assert js.count('new Function(') == 1
    idx = js.index('var SPA_SCRIPT_FN_CACHE = {};')
    assert idx < js.index('function replayScriptText')
