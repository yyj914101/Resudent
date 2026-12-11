#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""186 全站 UI 视觉与规范走查脚本（复用 ui_walk_104.py 框架 + 4 条硬规则门禁）。

支持两种运行模式：
  1. 静态模板/CSS/JS 体检（零依赖、无需起服务）：
     python3 scripts/checks/ui_walk_186.py --static [--report path/to/report.md]
  2. Playwright 实测双视口走查（需在已导入数据且密钥解锁的本地服务上运行）：
     .venv/bin/python scripts/checks/ui_walk_186.py [port] [tag] [viewport WxH]
     例：.venv/bin/python scripts/checks/ui_walk_186.py 5012 1440 1440x900
         .venv/bin/python scripts/checks/ui_walk_186.py 5012 1024 1024x768

4 条新增硬规则（Skeptic × Visionary 唯一口径）：
  1. 台账字号统一：常规台账 td=14px（±0.5px）、th=13px（±0.5px）；.sc-table--dense 豁免下限 12px
  2. 单字段单列式渲染：禁止 <td> 内 <br> / 多块子元素 / 多字段拼接（豁免操作列、同行单徽章、多标签、备注列、/notice/）
  3. 行高与数据堆叠：常规 td 高度 <=52px（备注列 <=64px）；按钮/筛选栏/软表条交叠面积 <=4px²；软表条高 <=120px
  4. 数据详情页空值与报错：详情弹窗/页面非空字段占比 >=40%、零 undefined/null/NaN、零 >=400 XHR
"""
import argparse
import glob
import json
import os
import re
import sys

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
sys.path.insert(0, BASE_DIR)

MODAL_BTN_WHITELIST = [
    '详情', '查看', '编辑', '新增', '新建', '添加', '上传', '筛选',
    '列选择', '成员', '明细', '批次', '预览', '走访记录', '记录', '说明',
    '批量导入', '高级', '导入',
]

P0_PREFIXES = (
    '/resident', '/dibao', '/disabled', '/care', '/veteran',
    '/shop', '/notice', '/safety/emergency', '/organization',
)
P1_PREFIXES = (
    '/party', '/medical_insurance', '/pension', '/elder_subsidy', '/youshu',
    '/welfare_job', '/visit', '/mediation', '/governance', '/demand',
    '/civilization', '/sanitation', '/election', '/death_report',
)


def classify_priority(url_path: str) -> str:
    path = re.sub(r'^https?://[^/]+', '', url_path or '')
    for p in P0_PREFIXES:
        if path.startswith(p):
            return 'P0'
    for p in P1_PREFIXES:
        if path.startswith(p):
            return 'P1'
    return 'P2'


def extract_page_routes():
    """从 routes/*.py + app.py 提取 GET 页面路由（无参数、非 /api/、非 POST-only）。"""
    routes_dir = os.path.join(BASE_DIR, 'routes')
    prefix_of = {}
    app_src = open(os.path.join(BASE_DIR, 'app.py'), encoding='utf-8').read()
    for m in re.finditer(r"register_blueprint\((\w+),\s*url_prefix='([^']+)'\)", app_src):
        prefix_of[m.group(1)] = m.group(2)
    seeds = {'/dashboard/', '/settings/center'}
    for path in glob.glob(os.path.join(routes_dir, '*.py')):
        src = open(path, encoding='utf-8').read()
        for m in re.finditer(r"@(\w+)\.route\('([^']*)'\s*(?:,\s*methods=\[([^\]]*)\])?\)", src):
            bp, sub, methods = m.group(1), m.group(2), (m.group(3) or '')
            if bp not in prefix_of or '<' in sub or '/api/' in sub:
                continue
            if methods and 'GET' not in methods:
                continue
            url = prefix_of[bp].rstrip('/') + '/' + sub.lstrip('/')
            url = '/' + url.lstrip('/')
            if sub in ('', '/'):
                url = prefix_of[bp] + '/'
            seeds.add(url)
    # 只走查渲染页面的路由：数据/导出/大屏等非 HTML 页面不计入（实测 5099：/api/online-count、
    # /import/batches/data、/shop/annual-fee/export、/api/stats/query 混入；/screen/ 403 须大屏授权）
    return sorted(u for u in seeds
                  if not u.startswith('/api/')
                  and not re.search(r'/(data|export|detail|print|download)$', u)
                  and not u.startswith('/screen'))


# ============================================================================
# 一、静态模板 / CSS / JS 体检（--static）
# ============================================================================
def _strip_css_comments(text: str) -> str:
    return re.sub(r'/\*.*?\*/', '', text, flags=re.S)


def _px_val(raw: str):
    raw = raw.strip().lower()
    if raw.endswith('px'):
        try:
            return float(raw[:-2])
        except ValueError:
            return None
    if raw.endswith('rem'):
        try:
            return float(raw[:-3]) * 16.0
        except ValueError:
            return None
    return None


def run_static_audit(report_path: str = ''):
    findings = {
        'css_table_font': [],        # 台账 CSS 字号偏离（th!=13px 或 td!=14px）
        'tpl_multi_field_cell': [],  # 模板/JS 疑似多字段单列堆叠（<td> 内含 <br> / 多块子元素）
        'tpl_table_no_wrap': [],     # <table> 缺少 .table-responsive / .sc-table-wrap 外包
        'js_blocking_alert': [],     # 同步 window.alert / alert( 残留
    }

    # 1) CSS 表格字号扫描
    css_files = sorted(glob.glob(os.path.join(BASE_DIR, 'static', 'css', '**', '*.css'), recursive=True))
    for path in css_files:
        rel = os.path.relpath(path, BASE_DIR)
        raw = open(path, encoding='utf-8', errors='ignore').read()
        clean = _strip_css_comments(raw)
        # 逐条规则块解析（忽略 @media print）
        for m in re.finditer(r'([^{}@]+)\{([^{}]+)\}', clean):
            sel = ' '.join(m.group(1).split())
            body = m.group(2)
            if not re.search(r'(?:^|[\s,>])(table|\.table|\.sc-table|th|td|\.sc-table__th|\.sc-table__td)\b', sel):
                continue
            # 豁免高密度矩阵/打印/月历/徽章/特定注释列
            if any(ex in sel for ex in (
                '--dense', 'sc-month-cell', 'badge', 'pub-note', 'print',
                'registry-definition', 'empty', 'muted', 'hint', 'sub',
            )):
                continue
            fm = re.search(r'font-size\s*:\s*([^;]+)', body)
            if not fm:
                continue
            fs_raw = fm.group(1).strip()
            px = _px_val(fs_raw)
            if px is None:
                continue
            is_th = bool(re.search(r'\bth\b|__th\b', sel))
            is_td = bool(re.search(r'\btd\b|__td\b', sel))
            is_tbl = (not is_th and not is_td)
            line_no = raw[:m.start()].count('\n') + 1
            if is_th and not is_td and abs(px - 13.0) > 0.5:
                findings['css_table_font'].append({
                    'file': rel, 'line': line_no, 'selector': sel[:90],
                    'actual': f'{fs_raw} ({px:.1f}px)', 'expected': '13px',
                })
            elif (is_td or is_tbl) and abs(px - 14.0) > 0.5:
                findings['css_table_font'].append({
                    'file': rel, 'line': line_no, 'selector': sel[:90],
                    'actual': f'{fs_raw} ({px:.1f}px)', 'expected': '14px',
                })

    # 2) JS 动态渲染 & HTML 模板：检测 <td> 内多字段堆叠（<br> / <div> / <small>）
    # 排除 /notice/ 三栏打印编辑器与测试文件
    scan_targets = (
        sorted(glob.glob(os.path.join(BASE_DIR, 'static', 'js', 'pages', '*.js')))
        + sorted(glob.glob(os.path.join(BASE_DIR, 'templates', '**', '*.html'), recursive=True))
    )
    td_stack_re = re.compile(
        r'<td\b[^>]*>(?:(?!</td).){0,260}(?:<br\s*/?>|<div\b[^>]*>|<small\b[^>]*>|<p\b[^>]*>)(?:(?!</td).){0,260}</td>',
        re.I | re.S,
    )
    for path in scan_targets:
        rel = os.path.relpath(path, BASE_DIR)
        if 'notice' in rel or 'print' in rel or 'errors/' in rel:
            continue
        src = open(path, encoding='utf-8', errors='ignore').read()
        for m in td_stack_re.finditer(src):
            snippet = m.group(0)
            # 豁免操作列、复选框列、空态 colspan、纯徽章列
            if re.search(r'colspan=|sc-row-actions|btn-group|<button\b|data-act=|checkbox|empty|暂无', snippet, re.I):
                continue
            line_no = src[:m.start()].count('\n') + 1
            compact = ' '.join(snippet.split())[:130]
            findings['tpl_multi_field_cell'].append({
                'file': rel, 'line': line_no, 'snippet': compact,
            })

    # 3) HTML 模板 <table> 响应外包检测
    for path in sorted(glob.glob(os.path.join(BASE_DIR, 'templates', '**', '*.html'), recursive=True)):
        rel = os.path.relpath(path, BASE_DIR)
        if 'print' in rel or 'notice' in rel or 'errors/' in rel:
            continue
        src = open(path, encoding='utf-8', errors='ignore').read()
        for m in re.finditer(r'<table\b[^>]*>', src, re.I):
            tag = m.group(0)
            if 'sc-table--dense' in tag:
                continue
            before = src[max(0, m.start() - 320):m.start()]
            if not re.search(r'table-responsive|sc-table-wrap|overflow-x\s*:\s*auto', before, re.I):
                line_no = src[:m.start()].count('\n') + 1
                findings['tpl_table_no_wrap'].append({
                    'file': rel, 'line': line_no, 'tag': ' '.join(tag.split())[:100],
                })

    # 4) JS 同步阻塞弹窗残留扫描（裸 alert( 与 window.alert( 同算；showAlert( 之类自定义函数名不计）
    for path in sorted(glob.glob(os.path.join(BASE_DIR, 'static', 'js', '**', '*.js'), recursive=True)):
        rel = os.path.relpath(path, BASE_DIR)
        if 'vendor' in rel or 'lib/' in rel:
            continue
        src = open(path, encoding='utf-8', errors='ignore').read()
        for m in re.finditer(r'(?<![\w$.])(?:window\.)?alert\s*\(', src):
            line_no = src[:m.start()].count('\n') + 1
            line_txt = src.splitlines()[line_no - 1].strip()[:110]
            findings['js_blocking_alert'].append({
                'file': rel, 'line': line_no, 'code': line_txt,
            })

    out_dir = os.path.join(BASE_DIR, 'gui-test-screenshots', '186')
    os.makedirs(out_dir, exist_ok=True)
    json_out = os.path.join(out_dir, 'static-audit.json')
    with open(json_out, 'w', encoding='utf-8') as f:
        json.dump(findings, f, ensure_ascii=False, indent=2)

    print('=== [ui_walk_186 --static] 全站静态 UI 体检汇总 ===')
    print(f"  1. 台账 CSS 字号偏离（th!=13px / td!=14px）: {len(findings['css_table_font'])} 处")
    print(f"  2. 疑似多字段单列堆叠（<td> 内含 br/div/small）: {len(findings['tpl_multi_field_cell'])} 处")
    print(f"  3. <table> 缺少横向滚动外包容器: {len(findings['tpl_table_no_wrap'])} 处")
    print(f"  4. 同步 alert / window.alert 阻塞调用残留: {len(findings['js_blocking_alert'])} 处")
    print(f'  详细 JSON 已输出: {json_out}')

    if report_path:
        _write_static_md(findings, report_path)
        print(f'  Markdown 报告已输出: {report_path}')
    return findings


def _write_static_md(findings: dict, report_path: str):
    lines = ['# Resudent 全站静态 UI 体检报告（ui_walk_186 --static）', '']
    lines.append(f"- 台账 CSS 字号偏离：`{len(findings['css_table_font'])}` 处")
    lines.append(f"- 疑似多字段单列堆叠：`{len(findings['tpl_multi_field_cell'])}` 处")
    lines.append(f"- `<table>` 缺少响应滚动容器：`{len(findings['tpl_table_no_wrap'])}` 处")
    lines.append(f"- 同步 `alert` / `window.alert` 阻塞残留：`{len(findings['js_blocking_alert'])}` 处")
    lines.append('')

    lines.append('## 1. 台账 CSS 字号偏离（基准：th=13px，td=14px）')
    for it in findings['css_table_font']:
        lines.append(f"- `{it['file']}:{it['line']}` `{it['selector']}` -> 实测 `{it['actual']}`（期望 `{it['expected']}`）")
    lines.append('')

    lines.append('## 2. 疑似多字段单列堆叠（<td> 内含 br/div/small/p）')
    for it in findings['tpl_multi_field_cell']:
        lines.append(f"- `{it['file']}:{it['line']}` `{it['snippet']}`")
    lines.append('')

    lines.append('## 3. <table> 缺少响应滚动容器（窄屏横滚风险）')
    for it in findings['tpl_table_no_wrap']:
        lines.append(f"- `{it['file']}:{it['line']}` `{it['tag']}`")
    lines.append('')

    lines.append('## 4. 同步 alert / window.alert 阻塞残留')
    for it in findings['js_blocking_alert']:
        lines.append(f"- `{it['file']}:{it['line']}` `{it['code']}`")
    with open(report_path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')


# ============================================================================
# 二、Playwright 运行时双视口全站巡检（186 升级版 DOM 探针）
# ============================================================================
PAGE_METRICS_186 = r"""
() => {
  const issues = [];
  const de = document.documentElement;
  const vw = de.clientWidth, vh = de.clientHeight;
  const path = location.pathname || '';
  const isNotice = path.startsWith('/notice');
  const vis = (el) => !!(el.offsetParent || el.getClientRects().length) &&
                     getComputedStyle(el).visibility !== 'hidden' &&
                     getComputedStyle(el).display !== 'none';
  const rectOf = (el) => el.getBoundingClientRect();
  const textRectOf = (el) => {
    const r = document.createRange(); r.selectNodeContents(el);
    const rr = r.getBoundingClientRect();
    return (rr.width || rr.height) ? rr : null;
  };
  const desc = (el) => {
    let s = el.tagName.toLowerCase();
    if (el.id) s += '#' + el.id;
    const cls = (typeof el.className === 'string') ? el.className.trim().split(/\s+/).slice(0, 3).join('.') : '';
    if (cls) s += '.' + cls;
    const t = (el.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 14);
    if (t) s += ' [' + t + ']';
    return s;
  };
  const push = (o) => issues.push(o);

  // 1) 页面级横向溢出
  if (de.scrollWidth > vw + 2) push({ t: 'page-hscroll', scrollW: de.scrollWidth, clientW: vw });

  // 2) 顶部页签条溢出
  const ts = document.querySelector('.tab-scroll');
  if (ts) {
    if (ts.scrollWidth > ts.clientWidth + 4)
      push({ t: 'tabbar-overflow', scrollW: ts.scrollWidth, clientW: ts.clientWidth });
    const act = ts.querySelector('.tab-item.active');
    if (act) {
      const ra = act.getBoundingClientRect(), rt = ts.getBoundingClientRect();
      if (ra.right > rt.right + 2 || ra.left < rt.left - 2)
        push({ t: 'tab-active-offstrip', tabR: Math.round(ra.right), stripR: Math.round(rt.right) });
    }
  }

  // 3) Patch 184 页头软表条高度与重叠检查（真实 DOM：#stAnchorBar.st-anchor-bar，softtable_anchor_bar.js 注入）
  const anchorBar = document.querySelector('#stAnchorBar.st-anchor-bar, #stAnchorBar, .st-anchor-bar');
  if (anchorBar && vis(anchorBar)) {
    const ra = rectOf(anchorBar);
    if (ra.height > 120) {
      push({ t: 'anchor-bar-tall', h: Math.round(ra.height) });
    }
  }

  // 4) 按钮裁切与两两重叠（含 KPI/筛选栏控件）
  const btnSel = 'button, .btn, .sc-btn, [role="button"], a.nav-link, a.sc-btn--text';
  const btns = [...document.querySelectorAll(btnSel)].filter(el => vis(el) && rectOf(el).width > 0);
  for (const b of btns) {
    const r = rectOf(b), d = desc(b);
    // 容差校准（smoke 跑批实测）：带边框/内边距控件的 scrollWidth 恒比 clientWidth 大 4px（正常形态，
    // 2721 条里 2718 条是 4px），≥6px 才是字面裁切；btn-offscreen-r 只在页面无横滚时才有意义
    if (b.scrollWidth > b.clientWidth + 5)
      push({ t: 'btn-clip-x', el: d, scrollW: b.scrollWidth, clientW: b.clientWidth });
    if (b.scrollHeight > b.clientHeight + 5)
      push({ t: 'btn-clip-y', el: d, scrollH: b.scrollHeight, clientH: b.clientHeight });
    if (r.right > vw + 2 && de.scrollWidth <= vw + 2 && !b.closest('.sc-table-wrap, .table-responsive') &&
        !(function (el) {  // 祖先链上存在可横滚容器（常规台账横滚设计）则不算出框
          for (let p = el.parentElement; p; p = p.parentElement) {
            if (p.scrollWidth > p.clientWidth + 2 && ['auto', 'scroll'].includes(getComputedStyle(p).overflowX)) return true;
          }
          return false;
        })(b))
      push({ t: 'btn-offscreen-r', el: d, right: r.right | 0, vw });
  }
  // 186A 探针降噪：引导气泡（driver.js 上手指引）内的按钮不参与两两重叠
  const leaves = btns.filter(el => !el.querySelector('button, .btn, .sc-btn, a.sc-btn--text') && !el.closest('.driver-popover'));
  for (let i = 0; i < leaves.length; i++) {
    for (let j = i + 1; j < leaves.length; j++) {
      const a = leaves[i], b = leaves[j];
      if (a.contains(b) || b.contains(a)) continue;
      if (a.closest('.sc-sidebar__bottom') || b.closest('.sc-sidebar__bottom')) continue;
      const ra = rectOf(a), rb = rectOf(b);
      const ox = Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left);
      const oy = Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top);
      if (ox > 2 && oy > 2 && (ox * oy) > 4)
        push({ t: 'btn-overlap', a: desc(a), b: desc(b), ox: ox | 0, oy: oy | 0 });
    }
  }

  // 5) 台账表格深度体检：字号统一 + 表头居中 + 列漂移 + 单字段单列 + 行爆高堆叠
  const rowVis = (tr) => vis(tr) && rectOf(tr).height > 0;
  const remarkRe = /备注|说明|案情|原因|内容|摘要|情况|意见|整改|措施/;
  const actionRe = /操作|管理|动作/;
  const multiFieldRe = /(1[3-9]\d{9}|[1-9]\d{5}(?:19|20)\d{2}\d{4}[0-9Xx*]{4})/;
  const pageTdFonts = new Set();

  for (const tb of document.querySelectorAll('table')) {
    if (!vis(tb)) continue;
    const isDense = tb.classList.contains('sc-table--dense') || !!tb.closest('.sc-table--dense');
    // 186A 探针降噪：多行表头/合并单元格按「列位」取叶子表头——逐行占位（跳过上行 rowspan 占用的列位），
    // 首行大标题 colSpan=N（党费「2026年度党费」）、rowspan=2 的首末列（报表统计表）都不再按索引错配；
    // 叶子表头跨多列的列位留空，不参与列漂移比对
    const headGrid = [];
    [...tb.querySelectorAll('thead tr')].filter(vis).forEach(function (tr, ri) {
      let c = 0;
      [...tr.children].forEach(function (th) {
        while (headGrid[ri] && headGrid[ri][c]) c++;
        for (let dr = 0; dr < (th.rowSpan || 1); dr++) {
          headGrid[ri + dr] = headGrid[ri + dr] || [];
          for (let dc = 0; dc < (th.colSpan || 1); dc++) headGrid[ri + dr][c + dc] = th;
        }
        c += (th.colSpan || 1);
      });
    });
    const lastHeadRow = headGrid.length ? headGrid.length - 1 : -1;
    const ths = (lastHeadRow >= 0 ? headGrid[lastHeadRow] : []).map(
      c => (c && vis(c) && (c.colSpan || 1) === 1) ? c : null);
    const leafThs = [...new Set(ths.filter(Boolean))];
    const visRows = [...tb.querySelectorAll('tbody tr')].filter(rowVis);
    const row1 = visRows.find(r => !r.querySelector('td[colspan]'));
    const tag = desc(tb).slice(0, 60);

    // 5a. 表头字号与垂直居中
    const thFonts = new Set();
    for (const th of leafThs) {
      const cs = getComputedStyle(th);
      const fs = parseFloat(cs.fontSize);
      thFonts.add(Math.round(fs * 10) / 10);
      if (!isDense && !isNotice && Math.abs(fs - 13.0) > 0.6) {
        push({ t: 'table-th-font', table: tag, th: desc(th), fs, expected: 13 });
      } else if (isDense && fs < 11.5) {
        push({ t: 'table-th-font', table: tag, th: desc(th), fs, expected: '>=12' });
      }
      const cr = rectOf(th), tr = textRectOf(th);
      if (tr && tr.height > 0) {
        const off = Math.abs((cr.top + cr.height / 2) - (tr.top + tr.height / 2));
        if (off > 3 && cs.verticalAlign !== 'middle')
          push({ t: 'th-not-centered', table: tag, th: desc(th), va: cs.verticalAlign, off: Math.round(off * 10) / 10 });
      }
    }

    if (!row1) continue;
    const tds1 = [...row1.children].filter(c => c.tagName === 'TD' && c.colSpan === 1 && vis(c));

    // 5b. 列漂移（按原始 DOM cellIndex 精确配对，避免过滤隐藏/零宽单元格后下标左移误报）
    const thByCol = new Map();
    for (const th of ths) {
      if (typeof th.cellIndex === 'number' && th.cellIndex >= 0) thByCol.set(th.cellIndex, th);
    }
    for (const td of tds1) {
      const ci = td.cellIndex;
      const th = thByCol.get(ci);
      if (!th) continue;   // 该列位的叶子表头跨多列（分组表头），无法与单个 td 对位
      const rt = rectOf(th), rd = rectOf(td);
      if (rt.width <= 0 || rd.width <= 0) continue;
      if (Math.abs(rt.left - rd.left) > 2 || Math.abs(rt.right - rd.right) > 2)
        push({ t: 'col-drift', table: tag, col: ci, thL: Math.round(rt.left), tdL: Math.round(rd.left) });
    }

    // 5c. 正文 td 字号统一 + 单字段单列 + 行爆高堆叠（抽样前 5 行）
    const sampleRows = visRows.filter(r => !r.querySelector('td[colspan]')).slice(0, 5);
    let reportedFont = false;
    let stackCount = 0;
    let tallCount = 0;
    for (const r of sampleRows) {
      const cells = [...r.children].filter(c => c.tagName === 'TD' && c.colSpan === 1 && vis(c));
      cells.forEach((td, ci) => {
        const thText = (ths[ci] && ths[ci].textContent || '').trim();
        const isAction = actionRe.test(thText) || !!td.querySelector('button, .btn, .sc-btn, .sc-row-actions');
        const isRemark = remarkRe.test(thText);
        const cs = getComputedStyle(td);
        const fs = parseFloat(cs.fontSize);
        if (!isDense && !isNotice) {
          pageTdFonts.add(Math.round(fs * 10) / 10);
          if (!reportedFont && Math.abs(fs - 14.0) > 0.6) {
            reportedFont = true;
            push({ t: 'table-td-font', table: tag, col: thText || ci, fs, expected: 14 });
          }
        }
        // 行爆高堆叠检查
        const ch = rectOf(td).height;
        const limitH = isRemark ? 64 : 52;
        if (!isAction && !isNotice && ch > limitH && tallCount < 5) {
          tallCount++;
          push({ t: 'cell-row-tall', table: tag, col: thText || ci, h: Math.round(ch), limit: limitH,
                 sample: (td.textContent || '').trim().slice(0, 24) });
        }
        // 单字段单列式渲染检查
        if (!isAction && !isRemark && !isNotice && stackCount < 6) {
          const hasBr = !!td.querySelector('br');
          const blockKids = [...td.children].filter(k => {
            const d = getComputedStyle(k).display;
            return (d === 'block' || d === 'flex' || d === 'grid') && !k.matches('.badge, .sc-badge');
          });
          const rawTxt = (td.textContent || '').trim();
          const hasMultiLineText = rawTxt.includes('\n') && rawTxt.split('\n').filter(s => s.trim()).length >= 2;
          const looksConcat = blockKids.length >= 2 || hasBr || (hasMultiLineText && multiFieldRe.test(rawTxt));
          if (looksConcat) {
            stackCount++;
            push({ t: 'cell-multi-field', table: tag, col: thText || ci,
                   reason: hasBr ? '<br>' : (blockKids.length >= 2 ? 'block-children:' + blockKids.length : 'multiline'),
                   sample: rawTxt.replace(/\s+/g, ' ').slice(0, 32) });
          }
        }
      });
    }
  }

  if (pageTdFonts.size > 1) {
    push({ t: 'page-table-font-inconsistent', fonts: [...pageTdFonts] });
  }

  // 6) 无标签图标按钮
  for (const b of btns) {
    const txt = (b.textContent || '').trim();
    if (!txt && !b.getAttribute('aria-label') && !b.getAttribute('title'))
      push({ t: 'unlabeled-icon-btn', el: desc(b) });
  }
  return { vw, vh, issues };
}
"""

MODAL_METRICS_186 = r"""
(mroot, triggerText) => {
  const issues = [];
  const vis = (el) => !!(el.offsetParent || el.getClientRects().length) &&
                     getComputedStyle(el).visibility !== 'hidden' &&
                     getComputedStyle(el).display !== 'none';
  const rectOf = (el) => el.getBoundingClientRect();
  const desc = (el) => {
    let s = el.tagName.toLowerCase();
    const cls = (typeof el.className === 'string') ? el.className.trim().split(/\s+/).slice(0, 3).join('.') : '';
    if (cls) s += '.' + cls;
    const t = (el.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 14);
    if (t) s += ' [' + t + ']';
    return s;
  };
  const mr = rectOf(mroot);
  const all = [...mroot.querySelectorAll('*')].filter(vis);

  // 186A 探针降噪：与裁剪祖先（overflow 非 visible，含滚动容器）求交得到真实可见矩形——
  // 被滚动容器裁掉的部分不算与关闭钮重叠（角色弹窗「权限表遮挡取消钮」11 条即此类误报）
  const clipRect = (el) => {
    let r = rectOf(el);
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      const cs = getComputedStyle(p);
      if (cs.overflowX === 'visible' && cs.overflowY === 'visible') continue;
      const pr = rectOf(p);
      const l = Math.max(r.left, pr.left), t = Math.max(r.top, pr.top);
      const rr = Math.min(r.right, pr.right), b = Math.min(r.bottom, pr.bottom);
      if (rr - l <= 0 || b - t <= 0) return null;
      r = { left: l, top: t, right: rr, bottom: b };
    }
    return r;
  };

  // 关闭钮重叠 & 标题间距
  const closes = all.filter(el => el.matches('.btn-close, .sc-dheader__close, [data-bs-dismiss="modal"], .sc-icon-btn'));
  for (const c of closes) {
    const rc = clipRect(c);
    if (!rc) continue;
    for (const o of all) {
      if (o === c || c.contains(o) || o.contains(c)) continue;
      const ro = clipRect(o);
      if (!ro) continue;
      const ox = Math.min(rc.right, ro.right) - Math.max(rc.left, ro.left);
      const oy = Math.min(rc.bottom, ro.bottom) - Math.max(rc.top, ro.top);
      if (ox > 2 && oy > 2 && (ox * oy) > 4)
        issues.push({ t: 'modal-close-overlap', close: desc(c), other: desc(o), ox: ox | 0, oy: oy | 0 });
    }
  }
  for (const el of all) {
    if (el.matches('.modal-dialog, .modal-content, .sc-modal, .modal, .modal-body, .modal-footer, .modal-header, .sc-modal__body, .sc-modal__footer, .sc-modal__header, .sc-fmodal__meta')) continue;
    const r = rectOf(el);
    if (r.width === 0) continue;
    if (r.right > mr.right + 2) issues.push({ t: 'modal-el-outside-r', el: desc(el), over: Math.round(r.right - mr.right) });
    if (r.left < mr.left - 2) issues.push({ t: 'modal-el-outside-l', el: desc(el), over: Math.round(mr.left - r.left) });
  }
  for (const b of all.filter(el => el.matches('button, .btn, .sc-btn'))) {
    if (b.scrollWidth > b.clientWidth + 5)
      issues.push({ t: 'modal-btn-clip-x', el: desc(b), scrollW: b.scrollWidth, clientW: b.clientWidth });
  }
  for (const bd of all.filter(el => el.matches('.modal-body, .sc-modal__body, .sc-fgroups, .sc-fgroup')))
    if (bd.scrollWidth > bd.clientWidth + 2)
      issues.push({ t: 'modal-body-hscroll', el: desc(bd), scrollW: bd.scrollWidth, clientW: bd.clientWidth });

  // 186 新增：详情弹窗空数据与异常字面量检测
  const bodyEl = mroot.querySelector('.modal-body, .sc-modal__body') || mroot;
  const fullText = (bodyEl.textContent || '').trim();
  if (!fullText) {
    issues.push({ t: 'detail-empty-body' });
  } else {
    const badLit = fullText.match(/\b(undefined|null|NaN)\b|\[object Object\]/);
    if (badLit) issues.push({ t: 'detail-bad-literal', token: badLit[0] });
    // 值字段选择器按真实详情弹窗口径：resident_detail_modal.js 的 fieldHtml 是
    // 「label=sc-pagination__stat + 无类名值 div」；dibao/detail_modal 是 sc-input 输入框回显；其余走 sc-kv__value/dd/td
    // 186A 探针降噪：新增/新建/导入类空表单天然低填充（22 条「低填充率」全是空白新增表单），不做详情填充率判定
    const isCreateOrImport = !!(triggerText && triggerText !== '__ROW_CLICK__' && /新增|新建|创建|添加|导入|上传|批量/.test(triggerText));
    const valueSel = '.sc-pagination__stat ~ div, .sc-input, .sc-kv__value, dd, td';
    const valEls = isCreateOrImport ? [] : [...bodyEl.querySelectorAll(valueSel)].filter(vis);
    if (valEls.length >= 4) {
      const emptyRe = /^(-|—|--|无|暂无|未填写|未登记|)$/;
      let filled = 0;
      for (const v of valEls) {
        const txt = (v.tagName === 'INPUT') ? (v.value || '').trim() : (v.textContent || '').trim();
        if (!emptyRe.test(txt)) filled++;
      }
      const ratio = filled / valEls.length;
      if (ratio < 0.4) {
        issues.push({ t: 'detail-low-fill-ratio', filled, total: valEls.length, ratio: Math.round(ratio * 100) });
      }
    }
  }
  return issues;
}
"""

VISIBLE_ROOTS_JS = '''() => {
    const vis = (el) => !!(el.offsetParent || el.getClientRects().length) &&
        getComputedStyle(el).display !== 'none' && getComputedStyle(el).visibility !== 'hidden';
    const roots = [...document.querySelectorAll('.modal, .sc-modal')]
        .filter(el => vis(el) && (el.classList.contains('modal') || !el.closest('.modal')));
    return roots.length ? roots[roots.length - 1] : null;
}'''


def run_playwright(port: int, tag: str, viewport: str, username: str, password: str, channel: str = ''):
    from playwright.sync_api import sync_playwright

    w, h = (int(x) for x in viewport.split('x'))
    base = f'http://127.0.0.1:{port}'
    out_dir = os.path.join(BASE_DIR, 'gui-test-screenshots', '186')
    shot_dir = os.path.join(out_dir, f'shots-{tag}')
    json_path = os.path.join(out_dir, f'walk-metrics-{tag}.json')
    md_path = os.path.join(out_dir, f'walk-report-{tag}.md')
    os.makedirs(shot_dir, exist_ok=True)

    def slugify(url):
        path = re.sub(r'^https?://[^/]+', '', url) or '/dashboard'
        return re.sub(r'[^0-9A-Za-z]+', '_', path).strip('_')[:46] or 'root'

    seeds = extract_page_routes()
    print(f'[walk-186] 种子路由 {len(seeds)} 个, viewport={viewport}')

    with sync_playwright() as p:
        # channel：本机已装 Edge 时可 channel='msedge' 免下载 Chromium 内核
        browser = p.chromium.launch(headless=True, **({'channel': channel} if channel else {}))
        ctx = browser.new_context(viewport={'width': w, 'height': h}, locale='zh-CN')
        page = ctx.new_page()
        page.set_default_timeout(12000)
        page.on('dialog', lambda d: d.dismiss())

        failed_xhr = []
        page.on('response', lambda r: failed_xhr.append({'url': r.url, 'status': r.status})
                if r.status >= 400 and '/api/' in r.url else None)

        page.goto(base + '/auth/login', wait_until='networkidle')
        page.fill('input[name=username]', username)
        page.fill('input[name=password]', password)
        page.click('button[type=submit]')
        page.wait_for_load_state('networkidle')
        assert '/auth/login' not in page.url, '登录失败，请检查账号密码'

        urls = []
        for u in seeds:
            if u.startswith('/api/') or u.startswith('/auth/'):
                continue
            try:
                r = ctx.request.get(base + u, max_redirects=3)
                if r.status in (200, 304) and 'text/html' in (r.headers.get('content-type') or ''):
                    urls.append(base + u)
            except Exception:
                pass
        seen = set()
        urls = [u for u in urls if not (u in seen or seen.add(u))]
        print(f'[walk-186] 存活页面 {len(urls)} 个')

        results = []
        for idx, url in enumerate(urls):
            slug = f'p{idx:02d}_{slugify(url)}'
            rec = {'url': url, 'priority': classify_priority(url), 'slug': slug, 'viewport': viewport, 'modals': []}
            failed_xhr.clear()
            try:
                page.goto(url, wait_until='networkidle', timeout=25000)
                page.wait_for_timeout(450)
                for t in ('查询', '搜索'):
                    try:
                        b = page.locator(f'button:has-text("{t}")').first
                        if b.count() and b.is_visible():
                            b.click(timeout=2000)
                            page.wait_for_timeout(850)
                            break
                    except Exception:
                        pass
                rec['page'] = page.evaluate(PAGE_METRICS_186)
                if failed_xhr:
                    rec['page']['issues'].append({'t': 'api-http-error', 'errors': list(failed_xhr[:5])})
                page.screenshot(path=os.path.join(shot_dir, slug + '.png'), full_page=True)

                # 详情弹窗/抽屉走查（优先点击首行或「详情/查看」按钮）
                has_rows = page.evaluate(
                    '''() => !!(document.querySelector('table tbody tr[data-id]') ||
                               document.querySelector('table tbody tr td:not([colspan])'))''')
                candidates = ['__ROW_CLICK__'] if has_rows else []
                btns = page.eval_on_selector_all(
                    'button, a.btn, .sc-btn, .sc-row-actions a, .sc-row-actions button',
                    '''(els, wl) => {
                        const out = [];
                        for (const e of els) {
                            const cs = getComputedStyle(e), r = e.getBoundingClientRect();
                            if (!(r.width > 0) || cs.visibility === 'hidden' || cs.display === 'none') continue;
                            if (e.closest('.modal')) continue;
                            const txt = (e.textContent || '').trim();
                            if (!txt || txt.length > 8) continue;
                            if (wl.some(w => txt.includes(w))) out.push(txt);
                        }
                        return [...new Set(out)];
                    }''', MODAL_BTN_WHITELIST)
                candidates += btns[:2]

                for mi, txt in enumerate(candidates[:2]):
                    failed_xhr.clear()
                    try:
                        if txt == '__ROW_CLICK__':
                            page.locator('table tbody tr[data-id], table tbody tr:not(:has(td[colspan]))').first.click(timeout=3500)
                        else:
                            page.locator(
                                f'button:has-text("{txt}"), a.btn:has-text("{txt}"), .sc-btn:has-text("{txt}"), '
                                f'.sc-row-actions :has-text("{txt}")').first.click(timeout=3500)
                        page.wait_for_timeout(700)
                        mroot = page.evaluate_handle(VISIBLE_ROOTS_JS)
                        if not mroot.as_element():
                            continue
                        mslug = f'{slug}__m{mi}_{re.sub(r"[^0-9A-Za-z]+", "_", txt)[:12]}'
                        mroot.as_element().screenshot(path=os.path.join(shot_dir, mslug + '.png'))
                        missues = page.evaluate(
                            '(trig) => { const f = ' + MODAL_METRICS_186.strip() + ';'
                            ' const vis = (el) => (el.offsetParent || el.getClientRects().length) &&'
                            ' getComputedStyle(el).display !== "none" && getComputedStyle(el).visibility !== "hidden";'
                            ' const roots = [...document.querySelectorAll(".modal, .sc-modal")]'
                            '.filter(el => vis(el) && (el.classList.contains("modal") || !el.closest(".modal")));'
                            ' return f(roots[roots.length - 1], trig); }',
                            txt)
                        if failed_xhr:
                            missues.append({'t': 'detail-api-http-error', 'errors': list(failed_xhr[:5])})
                        rec['modals'].append({'trigger': txt, 'issues': missues})
                        page.keyboard.press('Escape')
                        page.wait_for_timeout(300)
                    except Exception as e:
                        rec['modals'].append({'trigger': txt, 'error': str(e)[:120]})
                        try:
                            page.keyboard.press('Escape')
                        except Exception:
                            pass
            except Exception as e:
                rec['error'] = str(e)[:200]
            results.append(rec)
            n = len(rec.get('page', {}).get('issues', []))
            msum = sum(len(m.get('issues', [])) for m in rec.get('modals', []))
            print(f"  [{rec['priority']}][{idx:02d}] {slug} page={n} modal={msum}")
        browser.close()

    # 走查结束退出登录态（生产服务上跑批不留会话）
    try:
        import urllib.request as _ur
        _ur.urlopen(base + '/auth/logout', timeout=10).read()
    except Exception:
        pass

    with open(json_path, 'w', encoding='utf-8') as f:
        json.dump(results, f, ensure_ascii=False, indent=1)
    _write_runtime_md(results, md_path, tag, viewport)
    print(f'[walk-186] 完成 -> {json_path} & {md_path}')


def _write_runtime_md(results: list, md_path: str, tag: str, viewport: str):
    lines = [f'# Resudent 全站 UI 实测巡检报告（{tag} / {viewport}）', '']
    for pri in ('P0', 'P1', 'P2'):
        group = [r for r in results if r.get('priority') == pri]
        lines.append(f'## {pri} 业务页面（共 {len(group)} 页）')
        for r in group:
            p_iss = r.get('page', {}).get('issues', [])
            m_iss = [i for m in r.get('modals', []) for i in m.get('issues', [])]
            if not p_iss and not m_iss and not r.get('error'):
                continue
            lines.append(f"- **{r['url']}**（页内 `{len(p_iss)}` 项 / 详情弹窗 `{len(m_iss)}` 项）")
            for it in p_iss[:8]:
                lines.append(f"  - `[page]` `{it}`")
            for it in m_iss[:5]:
                lines.append(f"  - `[modal]` `{it}`")
        lines.append('')
    with open(md_path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')


def _read_admin_credential():
    """管理员凭据从 delivery-staging 凭据文件读取（首行「账号 / 口令」）。

    仓规：口令不写进源码。形态不符直接中止（调用方尚未发任何请求）。
    """
    import io
    path = os.environ.get(
        'SHUCUN_ADMIN_CRED_FILE',
        r'D:\workbuddy\delivery-staging\admin_password.txt')
    try:
        first = [l.strip() for l in io.open(path, encoding='utf-8-sig').read().splitlines() if l.strip()][0]
        user, pwd = [x.strip() for x in first.split('/', 1)]
        if user and pwd:
            return user, pwd
    except (OSError, ValueError):
        pass
    raise SystemExit(f'ABORT: 管理员凭据文件不可用或形态不符（{path}，首行须为「账号 / 口令」），未发任何请求')


def main():
    parser = argparse.ArgumentParser(description='186 全站 UI 视觉与规范走查脚本')
    parser.add_argument('--static', action='store_true', help='仅执行静态模板/CSS/JS 体检（无需 Playwright）')
    parser.add_argument('--report', default='', help='静态体检 Markdown 报告输出路径')
    parser.add_argument('port', nargs='?', type=int, default=5012)
    parser.add_argument('tag', nargs='?', default='1440')
    parser.add_argument('viewport', nargs='?', default='')
    parser.add_argument('--username', default='', help='覆盖管理员账号（默认读凭据文件）')
    parser.add_argument('--password', default='', help='覆盖管理员口令（默认读凭据文件，避免写进命令行历史）')
    parser.add_argument('--channel', default='', help="浏览器通道（如 msedge，免下载 Chromium 内核）")
    args = parser.parse_args()

    if args.static:
        run_static_audit(args.report)
        return

    username, password = args.username, args.password
    if not username or not password:
        file_user, file_pwd = _read_admin_credential()
        username = username or file_user
        password = password or file_pwd

    vp = args.viewport or ('1440x900' if '1440' in args.tag else '1024x768')
    run_playwright(args.port, args.tag, vp, username, password, args.channel)


if __name__ == '__main__':
    main()