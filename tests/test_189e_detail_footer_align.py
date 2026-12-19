# -*- coding: utf-8 -*-
"""189E 回归测试：d2 详情弹窗底部按钮组始终靠右。

背景：`detail_v2.js` 在无敏感项时给 `.d2-privacy` 置 `hidden`，但
`.d2-privacy { display:flex }` 会覆盖 `[hidden]` 的默认 `display:none`，
不可见的隐私开关仍占位，`.d2-footer` 的 `space-between` 于是把唯一可见的
按钮组推到最左（主理人截图复现）。

修复口径：`.d2-privacy[hidden] { display:none }` 消除隐藏占位，
`.d2-footer__btns { margin-left:auto }` 保证单子项边界下仍靠右。
本文件源码级钉住这两条规则，回退即红。
"""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as f:
        return f.read()


def _rule_body(css, selector):
    i = css.index(selector + ' {')
    j = css.index('{', i)
    depth = 0
    for k in range(j, len(css)):
        if css[k] == '{':
            depth += 1
        elif css[k] == '}':
            depth -= 1
            if depth == 0:
                return css[j:k + 1]
    raise AssertionError('%s 规则未闭合' % selector)


def test_privacy_hidden_is_really_hidden():
    css = _read('static/css/components.css')
    assert re.search(r'\.d2-privacy\[hidden\]\s*\{\s*display\s*:\s*none\s*;?\s*\}', css), (
        '.d2-privacy[hidden] 必须显式 display:none，否则隐藏的隐私开关仍占位，'
        '会把按钮组挤到左侧')


def test_footer_buttons_pinned_right():
    css = _read('static/css/components.css')
    body = _rule_body(css, '.d2-footer__btns')
    assert re.search(r'margin-left\s*:\s*auto\s*;', body), (
        '.d2-footer__btns 必须 margin-left:auto，单子项边界下按钮组才靠右')


def test_veteran_detail_buttons_live_in_footer_btns():
    html = _read('templates/veteran/list.html')
    assert 'id="vetDetailBtns"' in html
    footer = html[html.index('<footer class="d2-footer">'):]
    footer = footer[:footer.index('</footer>')]
    assert 'd2-footer__btns' in footer and 'vetDetailBtns' in footer, (
        '退役军人详情弹窗的按钮容器须同时带 d2-footer__btns 与 vetDetailBtns')
