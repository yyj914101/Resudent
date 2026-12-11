# -*- coding: utf-8 -*-
"""utils.softtable_v2_parser — 软表引擎 V2 结构感知解析器（零新增第三方依赖）。

通吃四类基层生产 Excel 形态：
  1. standard          — 规整二维表
  2. standard_titled   — 带顶部合并大标题/副标题的多 Sheet 花名册
  3. vertical_sections — 单页纵向多区块异构小表（如 1.1 人员与分工名单）
  4. side_by_side      — 双层表头 + 左右并排独立双表（如 高龄津贴增减变动表）

并内建六项生产短板兜底：
  - 幽灵空列/空行裁剪（防止 ws.max_column=16384 超限）
  - 数据区纵向合并格自动向下填充（ffill）并记录可还原合并列
  - 表尾汇总行/公式（SUM/COUNT/AVERAGE）转声明式 summary_rules + 复杂公式静态值提示
  - 2–3 层复合表头扁平拼接 + 人工指定表头起止行（header_overrides）+ 前 10 行原始预览
  - 单元格批注（comment）与删除线（strike）自动提取并入「备注」列
  - 空表样（0 数据行）按列名关键词自动推断数据类型与敏感分级
"""
import io
import os
import re
from datetime import date, datetime

import openpyxl
from openpyxl.utils import get_column_letter


SENSITIVE_KEYWORDS = ('身份证', '证件号', '电话', '手机', '联系方式', '银行', '卡号', '账号', '社保卡')
DATE_KEYWORDS = ('日期', '时间', '出生', '入党', '死亡', '年月')
NUMBER_KEYWORDS = ('序号', '年龄', '金额', '人数', '标准', '收入', '补贴', '人口')
SUMMARY_ROW_HINTS = ('合计', '总计', '小计', '汇总', '共计')
FORMULA_SUMMARY_RE = re.compile(r'^=\s*(SUM|COUNTA?|AVERAGE)\s*\(', re.I)

_MAX_SCAN_COLS = 200
_MAX_SCAN_ROWS = 200000
_WIDE_TABLE_COL_THRESHOLD = 14

_FORM_KV_LABELS = (
    '姓名', '出生日期', '身份证号', '公民身份号码', '户籍状况', '户籍地址', '户籍所在地',
    '现住址', '现居住地', '家庭住址', '儿童类别', '儿童身体状况', '儿童工学情况',
    '被访人', '与儿童关系', '访问人', '记录人', '家访时间', '近期免冠照片', '监护情况',
)
_FORM_SIDE_NOTE_HINTS = ('一人一表', '一年填一次', '每季度填一次', '每半年填一次', '填表说明')
_FORM_SLOT_BIND_MAP = [
    ('subject_id_card', ('公民身份号码', '身份证号码', '身份证号', '证件号')),
    ('subject_name', ('姓名', '儿童姓名')),
    ('gender', ('性别',)),
    ('birth_date', ('出生日期',)),
    ('nation', ('民族',)),
    ('hukou', ('户籍状况',)),
    ('hukou_addr', ('户籍所在地', '户籍地址')),
    ('address', ('儿童现住址', '现居住地', '现住址', '家庭住址', '居住地址')),
    ('phone', ('联系电话', '手机号', '电话')),
    ('guardian', ('被访人', '监护人')),
    ('form_code', ('编号',)),
    ('form_date', ('填表日期', '家访时间', '走访时间', '日期')),
]


def _clean_str(val):
    if val is None:
        return ''
    if isinstance(val, datetime):
        return val.strftime('%Y-%m-%d')
    if isinstance(val, date):
        return val.strftime('%Y-%m-%d')
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    return str(val).strip()


def _norm_key(text):
    return re.sub(r'[\s\u3000*＊:：（）()]', '', str(text or ''))


_STRICT_DATE_FORMATS = ('%Y-%m-%d', '%Y/%m/%d', '%Y.%m.%d', '%Y%m%d', '%Y年%m月%d日')
_TEXT_OVERRIDE_KEYWORDS = ('月份', '期号', '类型', '类别', '名称', '原因', '备注', '说明', '标准', '级别', '等级', '状态', '编号', '编码', '证号', '代码', '邮编')


def _is_strict_number(v: str) -> bool:
    s = v.replace(',', '').strip()
    if not s:
        return False
    # 前导零编号（如 0012）保真为文本，避免丢前导零
    if re.match(r'^0\d+$', s):
        return False
    try:
        float(s)
        return True
    except ValueError:
        return False


def _is_strict_date(v: str) -> bool:
    s = v.strip()
    for fmt in _STRICT_DATE_FORMATS:
        try:
            datetime.strptime(s, fmt)
            return True
        except ValueError:
            continue
    return False


def _infer_field_from_header(header_name, sample_vals=None):
    """样本实测优先 + fail-safe to text：有数据时必须全量非空样本 100% 通过强转才判 number/date。"""
    raw = str(header_name or '').strip()
    clean = _norm_key(raw)
    sensitivity = 'identity' if any(k in clean for k in SENSITIVE_KEYWORDS) else 'none'
    data_type = 'text'
    if sensitivity == 'none':
        non_empty = [str(v).strip() for v in (sample_vals or []) if str(v or '').strip()]
        is_text_named = any(k in clean for k in _TEXT_OVERRIDE_KEYWORDS)
        is_date_named = any(k in clean for k in DATE_KEYWORDS)
        if non_empty:
            # 有真实样本：全量样本 100% 校验，任意 1 行不匹配即保真降级为 text；
            # 日期/时间类列名绝不允许被误判为 number（防止 1978.07 被 float() 当成小数）。
            if not is_text_named and not is_date_named and all(_is_strict_number(v) for v in non_empty):
                data_type = 'number'
            elif not is_text_named and all(_is_strict_date(v) for v in non_empty):
                data_type = 'date'
            else:
                data_type = 'text'
        else:
            # 0 行空表样：按列名关键词兜底，显式排除文本后缀列
            if is_text_named:
                data_type = 'text'
            elif any(k in clean for k in DATE_KEYWORDS):
                data_type = 'date'
            elif any(k in clean for k in NUMBER_KEYWORDS):
                data_type = 'number'
    return {
        'display_name': raw or '未命名列',
        'clean_name': clean,
        'data_type': data_type,
        'sensitivity': sensitivity,
        'is_required': False,
    }


def _normalize_col_pcts(raw_widths):
    if not raw_widths:
        return []
    vals = [max(4.0, float(w or 12.0)) for w in raw_widths]
    total = sum(vals) or 1.0
    pcts = [max(3.0, round(v / total * 100.0, 2)) for v in vals]
    diff = round(100.0 - sum(pcts), 2)
    pcts[-1] = max(3.0, round(pcts[-1] + diff, 2))
    return pcts


def _is_summary_row(row_vals, formula_row=None):
    non_empty = [v for v in row_vals if v != '']
    if not non_empty:
        return False
    first_txt = _norm_key(non_empty[0])
    if any(first_txt.startswith(h) for h in SUMMARY_ROW_HINTS):
        return True
    if formula_row:
        if any(isinstance(f, str) and FORMULA_SUMMARY_RE.match(f) for f in formula_row):
            return True
    return False


def _extract_summary_rules(row_vals, formula_row, col_offset=0):
    rules = []
    if not formula_row:
        return rules
    for ci, fval in enumerate(formula_row):
        if isinstance(fval, str):
            m = FORMULA_SUMMARY_RE.match(fval)
            if m:
                op_raw = m.group(1).upper()
                op = 'count' if op_raw.startswith('COUNT') else ('avg' if op_raw == 'AVERAGE' else 'sum')
                rules.append({
                    'col_idx': ci,
                    'field_code': f'f{ci:02d}',
                    'op': op,
                    'label': '合计' if op == 'sum' else ('计数' if op == 'count' else '均值'),
                })
    return rules


def _inject_semantic_notes(fields, rows, row_notes):
    """将批注与删除线语义并入「备注」列（无备注列则自动追加「原表批注备注」列）。"""
    if not any(row_notes):
        return fields, rows
    remark_idx = None
    for idx, f in enumerate(fields):
        if '备注' in f['clean_name'] or '说明' in f['clean_name']:
            remark_idx = idx
            break
    if remark_idx is None:
        fields = list(fields) + [{
            'display_name': '原表批注备注',
            'clean_name': '原表批注备注',
            'data_type': 'text',
            'sensitivity': 'none',
            'is_required': False,
        }]
        remark_idx = len(fields) - 1
        rows = [list(r) + [''] for r in rows]

    out_rows = []
    for r, notes in zip(rows, row_notes):
        r2 = list(r)
        if notes:
            joined = '；'.join(notes)
            r2[remark_idx] = (r2[remark_idx] + '；' + joined) if r2[remark_idx] else joined
        out_rows.append(r2)
    return fields, out_rows


def _compute_col_px(fields):
    """为超宽二维表计算可读最小像素列宽（避免在 A4 横向画布中被压成竖排叠字）。"""
    out = []
    for f in fields or []:
        dn = str((f.get('display_name') if isinstance(f, dict) else f) or '').strip()
        clean = _norm_key(dn)
        if clean == '序号':
            out.append(56)
        elif any(k in clean for k in ('身份证', '证件号', '银行', '卡号')):
            out.append(156)
        elif any(k in clean for k in ('住址', '地址', '所在地', '单位', '备注', '比对结果')):
            out.append(max(132, min(190, len(dn) * 14 + 28)))
        elif any(k in clean for k in ('电话', '手机', '日期', '时间')):
            out.append(116)
        else:
            out.append(max(78, min(168, len(dn) * 14 + 24)))
    return out


def _detect_form_sheet(grid, valid_merges, max_r, max_c):
    """结构感知判定是否为「一人一表」登记卡 / 走访记录表 / 照片留白页（form_sheet）。
    返回 (is_form, is_photo, reason, metrics)。
    """
    total_cells = max(1, max_r * max_c)
    merge_count = len(valid_merges)
    v_merges = sum(1 for m in valid_merges if m[2] > m[0])
    h_merges = sum(1 for m in valid_merges if m[3] > m[1])
    merged_area = sum((m[2] - m[0] + 1) * (m[3] - m[1] + 1) for m in valid_merges)
    merge_ratio = round(merged_area / total_cells, 3)
    non_empty = sum(1 for r in grid for v in r if v != '')
    density = round(non_empty / total_cells, 3)
    has_checkbox = any(('□' in v or '¨' in v or '☑' in v) for r in grid for v in r if v)

    kv_hits = set()
    for r_idx, row in enumerate(grid):
        for v in row:
            nv = _norm_key(v)
            if not nv or len(nv) > 16:
                continue
            for lbl in _FORM_KV_LABELS:
                if nv == lbl or (len(lbl) >= 4 and lbl in nv):
                    kv_hits.add(lbl)

    metrics = {
        'rows': max_r,
        'cols': max_c,
        'merge_count': merge_count,
        'v_merges': v_merges,
        'h_merges': h_merges,
        'merge_ratio': merge_ratio,
        'density': density,
        'has_checkbox': has_checkbox,
        'kv_label_hits': len(kv_hits),
    }

    # 情况 A：整页大合并留白区（如走访照片 A1:I38）
    if merge_count == 1 and non_empty <= 2:
        m0 = valid_merges[0]
        area0 = (m0[2] - m0[0] + 1) * (m0[3] - m0[1] + 1)
        if area0 >= max(16, int(total_cells * 0.6)):
            return True, True, '识别为整页合并留白/照片附件区，转为原样照片画布模式，不再生成 1 列空二维表。', metrics

    # 情况 B：高密度交叉合并的一人一表登记卡（如困境儿童 57 合并格 / 留守儿童 82 合并格）
    if merge_count >= 10 and v_merges >= 3 and h_merges >= 5 and merge_ratio >= 0.45 and density < 0.45:
        return True, False, (
            f'检测到 {merge_count} 个交叉合并单元格（纵向 {v_merges} / 横向 {h_merges}）与低非空密度（{int(density * 100)}%），'
            '判定为「一人一表」登记卡，已切换为原样表单画布 + 4 锚点轻索引。'
        ), metrics

    # 情况 C：含复选框 □/¨ 且合并较多的表单页
    if has_checkbox and merge_count >= 5 and density < 0.35 and max_r <= 60:
        return True, False, (
            f'检测到复选框符号（□/¨）与 {merge_count} 个合并单元格，判定为原样登记表单，'
            '已切换为原样表单画布 + 4 锚点轻索引。'
        ), metrics

    # 情况 D：紧凑 KV 走访记录表（如 7 行×12 列，含被访人/与儿童关系/访问人/家访时间等）
    if merge_count >= 4 and max_r <= 45 and len(kv_hits) >= 4 and density < 0.35:
        return True, False, (
            f'检测到 {len(kv_hits)} 项单人表单键值标签与 {merge_count} 个合并单元格，'
            '判定为原样记录表，已保留全部列与右侧说明栏。'
        ), metrics

    return False, False, '', metrics


def _guess_slot_bind(label_text):
    clean = _norm_key(label_text)
    if not clean or len(clean) > 14:
        return ''
    for bind_key, keywords in _FORM_SLOT_BIND_MAP:
        for kw in keywords:
            if clean == kw or (len(kw) >= 3 and kw in clean):
                return bind_key
    return ''


def _build_form_sheet_table(sname, workbook_group, sheet_order, grid, valid_merges, col_widths, max_r, max_c, is_photo, metrics, reason, ghost_trimmed, preview_rows, warnings):
    """构建第 5 形态 form_sheet（原样合并画布 + 固定 4 锚点轻索引 + 隐藏画布负载）。"""
    # 合并格映射（1-based）
    master_map = {}
    covered = set()
    for (r1, c1, r2, c2) in valid_merges:
        master_map[(r1, c1)] = (r2 - r1 + 1, c2 - c1 + 1)
        for rr in range(r1, r2 + 1):
            for cc in range(c1, c2 + 1):
                if (rr, cc) != (r1, c1):
                    covered.add((rr, cc))

    # 识别顶部标题行（首行合并且跨度 >= 50%）
    title_rows = []
    title_row_set = set()
    if not is_photo and max_r >= 2:
        for m in valid_merges:
            if m[0] == 1 and m[2] == 1 and m[1] == 1 and (m[3] - m[1] + 1) >= max(3, int(max_c * 0.5)):
                outside = [grid[0][cc] for cc in range(m[3], max_c) if grid[0][cc] != '']
                if not outside and grid[0][0]:
                    title_rows.append({'row': 1, 'text': grid[0][0], 'is_meta': False, 'font_px': 20, 'bold': True})
                    title_row_set.add(1)
                break
    elif is_photo:
        txt0 = grid[0][0] if grid and grid[0] else sname
        title_rows.append({'row': 1, 'text': txt0 or sname, 'is_meta': False, 'font_px': 18, 'bold': True})

    # 扫描每个可见格：识别右侧说明栏、空白可填格与 4 锚点语义绑定
    slots = []
    side_notes = []
    bound_once = set()
    for r in range(1, max_r + 1):
        if r in title_row_set:
            continue
        for c in range(1, max_c + 1):
            if (r, c) in covered:
                continue
            val = grid[r - 1][c - 1]
            rs, cs = master_map.get((r, c), (1, 1))
            clean_v = _norm_key(val)
            if val and any(h in clean_v for h in _FORM_SIDE_NOTE_HINTS):
                side_notes.append(f'{r}:{c}')
                continue
            # 编号：/ 填表日期： 等内联前缀格
            if val and (val.rstrip().endswith('：') or val.rstrip().endswith(':')) and len(clean_v) <= 10:
                bk = _guess_slot_bind(val)
                if bk and bk not in bound_once:
                    slots.append({'key': f'{r}:{c}', 'r': r, 'c': c, 'bind': bk, 'inline_prefix': val.rstrip(), 'label': clean_v})
                    bound_once.add(bk)
                continue
            # 空白单元格：找左侧紧邻可见标签单元格推断语义
            if val == '' and not is_photo:
                left_label = ''
                lc = c - 1
                while lc >= 1:
                    # 定位覆盖 (r, lc) 的主格
                    src_r, src_c = r, lc
                    if (r, lc) in covered:
                        for (mr1, mc1, mr2, mc2) in valid_merges:
                            if mr1 <= r <= mr2 and mc1 <= lc <= mc2:
                                src_r, src_c = mr1, mc1
                                break
                    lv = grid[src_r - 1][src_c - 1]
                    if lv:
                        left_label = lv
                        break
                    lc -= 1
                bk = _guess_slot_bind(left_label)
                # 同一表单中同一顶层锚点仅首处自动绑定，避免父母子表里的「姓名/身份证」覆盖儿童主锚点
                if bk and bk in bound_once:
                    bk = ''
                if bk:
                    bound_once.add(bk)
                slots.append({'key': f'{r}:{c}', 'r': r, 'c': c, 'bind': bk, 'label': _norm_key(left_label)[:12]})

    # 固定 4 锚点 + 1 隐藏画布负载字段（零 DB 迁移）
    fields = [
        {'code': 'form_code', 'display_name': '表头编号', 'clean_name': '表头编号', 'data_type': 'text', 'sensitivity': 'none', 'is_required': False},
        {'code': 'subject_name', 'display_name': '对象姓名', 'clean_name': '对象姓名', 'data_type': 'text', 'sensitivity': 'none', 'is_required': False},
        {'code': 'subject_id_card', 'display_name': '身份证号', 'clean_name': '身份证号', 'data_type': 'text', 'sensitivity': 'identity', 'is_required': False},
        {'code': 'form_date', 'display_name': '填表/走访日期', 'clean_name': '填表走访日期', 'data_type': 'date', 'sensitivity': 'none', 'is_required': False},
        {'code': 'canvas_data', 'display_name': '画布数据', 'clean_name': '画布数据', 'data_type': 'text', 'sensitivity': 'none', 'is_required': False},
    ]
    col_pcts = _normalize_col_pcts(col_widths[:max_c])
    layout = _make_base_layout(
        'form_sheet', workbook_group, sheet_order, title_rows, col_pcts,
        paper_orient='portrait' if max_c <= 14 else 'landscape',
    )
    layout['form_template'] = {
        'is_photo': bool(is_photo),
        'nrows': max(max_r, max((m[2] for m in valid_merges), default=max_r)),
        'ncols': max(max_c, max((m[3] for m in valid_merges), default=max_c)),
        'title_row_indices': sorted(title_row_set),
        'col_pcts': col_pcts,
        'col_widths': [round(float(w or 12.0), 2) for w in col_widths[:max_c]],
        'merges': [[m[0], m[1], m[2], m[3]] for m in valid_merges],
        'grid': grid,
        'slots': slots,
        'side_notes': side_notes,
        'metrics': metrics,
        'reason': reason,
    }
    # 默认预置 1 份空白登记卡记录，建表打开即进入可填画布
    init_rows = [['', '', '', '', '{}']]
    mode_label = '照片附件画布' if is_photo else '原样表单画布（一人一表）'
    out_warnings = list(warnings or [])
    if reason:
        out_warnings.append(reason)
    return {
        'sheet_name': sname,
        'mode': 'form_sheet',
        'mode_label': mode_label,
        'is_photo': bool(is_photo),
        'detect_metrics': metrics,
        'detect_reason': reason,
        'ghost_cols_trimmed': ghost_trimmed,
        'preview_rows': preview_rows,
        'warnings': out_warnings,
        'tables': [{
            'suggested_name': sname,
            'fields': fields,
            'rows': init_rows,
            'sample_rows': init_rows,
            'row_count': len(init_rows),
            'layout': layout,
        }],
    }


def _make_base_layout(mode, workbook_group, sheet_order, title_rows, col_pcts,
                      paper_orient='landscape', panel_role=None, panel_title=None,
                      summary_rules=None, merge_export_cols=None, footer_rows=None,
                      combine_on_single_page=False):
    return {
        'layout_mode': mode,
        'workbook_group': workbook_group,
        'sheet_order': sheet_order,
        'panel_role': panel_role,
        'panel_title': panel_title,
        'combine_on_single_page': combine_on_single_page,
        'period_tag': '',
        'paper_orient': paper_orient,
        'paper_margin': 'normal',
        'print_repeat_header': True,
        'title_rows': title_rows or [],
        'footer_rows': footer_rows or [],
        'col_pcts': col_pcts or [],
        'row_heights': {},
        'cell_styles': {},
        'summary_rules': summary_rules or [],
        'merge_export_cols': merge_export_cols or [],
    }


def _parse_openpyxl_sheet(ws_val, ws_f, sname, workbook_group, sheet_order, override=None, mode_override=None):
    """结构感知解析单个 openpyxl Worksheet（双视图：值 + 公式/批注/删除线/合并格）。"""
    warnings = []
    merges = [
        (rng.min_row, rng.min_col, rng.max_row, rng.max_col)
        for rng in ws_val.merged_cells.ranges
    ]

    scan_c = min(ws_val.max_column or 1, _MAX_SCAN_COLS)
    scan_r = min(ws_val.max_row or 1, _MAX_SCAN_ROWS)

    max_r, max_c = 0, 0
    grid = []
    f_grid = []
    notes_grid = []

    for r in range(1, scan_r + 1):
        row_v, row_f, row_n = [], [], []
        last_c = 0
        for c in range(1, scan_c + 1):
            cell_v = ws_val.cell(r, c)
            cell_f = ws_f.cell(r, c)
            txt = _clean_str(cell_v.value)
            fval = cell_f.value
            if isinstance(fval, str) and fval.startswith('='):
                if not txt:
                    txt = fval
            if txt != '':
                last_c = c
            # 收集批注与删除线语义
            c_notes = []
            if cell_f.comment and cell_f.comment.text:
                ct = cell_f.comment.text.strip().replace('\n', ' ')
                if ct:
                    c_notes.append(f'批注:{ct}')
            if cell_f.font and cell_f.font.strike and txt:
                c_notes.append(f'原表删除线({txt})')
            row_v.append(txt)
            row_f.append(fval)
            row_n.append(c_notes)
        if last_c > 0:
            max_r = max(max_r, r)
            max_c = max(max_c, last_c)
        grid.append(row_v)
        f_grid.append(row_f)
        notes_grid.append(row_n)

    if max_r == 0 or max_c == 0:
        return {
            'sheet_name': sname,
            'mode': 'empty',
            'mode_label': '空白工作表',
            'ghost_cols_trimmed': max(0, (ws_val.max_column or 0) - max_c),
            'preview_rows': [],
            'warnings': ['该工作表为空'],
            'tables': [],
        }

    valid_merges = [m for m in merges if m[1] <= max_c and m[0] <= max_r]
    for m in valid_merges:
        if m[3] <= scan_c:
            max_c = max(max_c, m[3])
        if m[2] <= scan_r and m[2] <= max_r + 4:
            max_r = max(max_r, m[2])

    grid = [r[:max_c] for r in grid[:max_r]]
    f_grid = [r[:max_c] for r in f_grid[:max_r]]
    notes_grid = [r[:max_c] for r in notes_grid[:max_r]]
    ghost_trimmed = max(0, (ws_val.max_column or max_c) - max_c)
    if ghost_trimmed > 0:
        warnings.append(f'已自动裁剪 {ghost_trimmed} 个尾部幽灵空列')

    preview_rows = [list(r) for r in grid[:10]]

    # 提取列宽
    col_widths = []
    for c in range(1, max_c + 1):
        dim = ws_val.column_dimensions.get(get_column_letter(c))
        col_widths.append(dim.width if (dim and dim.width) else 12.0)

    def full_row_merge(r1):
        for m in valid_merges:
            if m[0] == r1 and m[2] == r1 and m[1] == 1:
                if m[3] >= max_c - 1:
                    return True
                span = m[3] - m[1] + 1
                if span >= 4 and span >= (max_c * 0.5):
                    outside = [grid[r1 - 1][cc] for cc in range(m[3], max_c) if grid[r1 - 1][cc] != '']
                    if not outside:
                        return True
        return False

    def row_h_merges(r1):
        ms = [m for m in valid_merges if m[0] == r1 and m[2] == r1 and (m[3] - m[1]) >= 1]
        ms.sort(key=lambda x: x[1])
        return ms

    # 数据区纵向合并格向下填充（ffill），并记录合并列
    def apply_vertical_ffill(start_r1, end_r1, c_start1, c_end1):
        merged_cols = set()
        for (mr1, mc1, mr2, mc2) in valid_merges:
            if mr2 > mr1 and mr1 >= start_r1 and mr1 <= end_r1 and mc1 >= c_start1 and mc1 <= c_end1:
                top_val = grid[mr1 - 1][mc1 - 1]
                if top_val != '':
                    merged_cols.add(mc1 - c_start1)
                    for rr in range(mr1 + 1, min(mr2, end_r1) + 1):
                        if grid[rr - 1][mc1 - 1] == '':
                            grid[rr - 1][mc1 - 1] = top_val
        return sorted(merged_cols)

    # 形态 5：原样表单画布 / 一人一表登记卡 / 照片留白页（支持人工 mode_override 强制切换）
    force_mode = str(mode_override or (override.get('force_mode') if isinstance(override, dict) else '') or '').strip().lower()
    is_form, is_photo, form_reason, form_metrics = _detect_form_sheet(grid, valid_merges, max_r, max_c)
    if force_mode == 'form_sheet' or (is_form and force_mode != 'standard' and not (override and override.get('header_start'))):
        if force_mode == 'form_sheet' and not form_reason:
            form_reason = '已由人工切换为原样表单画布模式（保留原始合并格结构 + 4 锚点轻索引）。'
        return _build_form_sheet_table(
            sname, workbook_group, sheet_order, grid, valid_merges, col_widths,
            max_r, max_c, is_photo, form_metrics, form_reason, ghost_trimmed, preview_rows, warnings,
        )

    # 人工指定表头起止行兜底（解决 3 层表头 / 斜线表头）
    if override and override.get('header_start'):
        h_start = max(1, min(max_r, int(override['header_start'])))
        h_end = max(h_start, min(max_r, int(override.get('header_end') or h_start)))
        title_rows = [
            {'row': r, 'text': ' '.join(v for v in grid[r - 1] if v), 'is_meta': ('：' in grid[r - 1][0] or ':' in grid[r - 1][0])}
            for r in range(1, h_start) if any(grid[r - 1])
        ]
        # 扁平拼接多行表头
        flat_hdrs = []
        for c in range(max_c):
            parts = []
            for hr in range(h_start, h_end + 1):
                val = grid[hr - 1][c]
                if not val:
                    # 向左找横向合并父级表头
                    for (mr1, mc1, mr2, mc2) in valid_merges:
                        if mr1 <= hr <= mr2 and mc1 <= (c + 1) <= mc2:
                            val = grid[mr1 - 1][mc1 - 1]
                            break
                if val and (not parts or parts[-1] != val):
                    parts.append(val)
            flat_hdrs.append('-'.join(parts) if parts else f'列{c + 1}')

        m_cols = apply_vertical_ffill(h_end + 1, max_r, 1, max_c)
        data_rows, row_notes, summary_rules = [], [], []
        for dr in range(h_end, max_r):
            rv = grid[dr][:max_c]
            fv = f_grid[dr][:max_c]
            if not any(rv):
                continue
            if _is_summary_row(rv, fv):
                summary_rules.extend(_extract_summary_rules(rv, fv))
                continue
            data_rows.append(rv)
            rn = [n for cell_ns in notes_grid[dr][:max_c] for n in cell_ns]
            row_notes.append(rn)
        fields = [
            _infer_field_from_header(h, [r[i] for r in data_rows])
            for i, h in enumerate(flat_hdrs)
        ]
        fields, data_rows = _inject_semantic_notes(fields, data_rows, row_notes)
        col_pcts = _normalize_col_pcts(col_widths[:len(fields)])
        orient = 'landscape' if len(fields) >= 8 else 'portrait'
        layout = _make_base_layout(
            'standard_titled' if title_rows else 'standard',
            workbook_group, sheet_order, title_rows, col_pcts,
            paper_orient=orient, summary_rules=summary_rules,
            merge_export_cols=[f'f{c:02d}' for c in m_cols],
        )
        return {
            'sheet_name': sname,
            'mode': 'manual_header',
            'mode_label': f'人工指定表头（R{h_start}–R{h_end}）',
            'ghost_cols_trimmed': ghost_trimmed,
            'preview_rows': preview_rows,
            'warnings': warnings,
            'tables': [{
                'suggested_name': sname,
                'fields': fields,
                'rows': data_rows,
                'row_count': len(data_rows),
                'layout': layout,
            }],
        }

    # 收集顶部全行合并标题/公文元信息行
    title_rows = []
    r_ptr = 1
    while r_ptr <= max_r and full_row_merge(r_ptr):
        txt = grid[r_ptr - 1][0]
        title_rows.append({
            'row': r_ptr,
            'text': txt,
            'is_meta': ('：' in txt or ':' in txt or '报送时间' in txt),
            'font_px': 12 if ('：' in txt or ':' in txt) else 20,
            'bold': not ('：' in txt or ':' in txt),
        })
        r_ptr += 1

    # 标题与表头之间常夹有空行（最常见的排版）：跳过之，否则下方 4 个形态分支会把空行
    # 当表头 —— 标准表 eff_cols 缩到 1（整表只剩 1 列、真表头被当成首条数据），
    # 并排双表/多区块判定同样错位，且静默无警告。
    while r_ptr <= max_r and not any(grid[r_ptr - 1][:max_c]):
        r_ptr += 1

    # 形态 4：横向并排双表 + 双层表头（如高龄津贴增减变动表）
    h_ms = row_h_merges(r_ptr) if r_ptr <= max_r else []
    if len(h_ms) >= 2 and (r_ptr + 1) <= max_r:
        hdr_row = grid[r_ptr]  # 1-based r_ptr + 1
        tables = []
        for pi, (mr1, mc1, mr2, mc2) in enumerate(h_ms):
            raw_pname = grid[mr1 - 1][mc1 - 1]
            clean_pname = _norm_key(raw_pname) or f'分栏{pi + 1}'
            m_cols = apply_vertical_ffill(r_ptr + 2, max_r, mc1, mc2)
            p_rows, p_notes, p_sum = [], [], []
            for dr in range(r_ptr + 1, max_r):
                rv = [grid[dr][c - 1] for c in range(mc1, mc2 + 1)]
                fv = [f_grid[dr][c - 1] for c in range(mc1, mc2 + 1)]
                if not any(rv):
                    continue
                if _is_summary_row(rv, fv):
                    p_sum.extend(_extract_summary_rules(rv, fv))
                    continue
                p_rows.append(rv)
                rn = [n for c in range(mc1, mc2 + 1) for n in notes_grid[dr][c - 1]]
                p_notes.append(rn)
            p_fields = [
                _infer_field_from_header(hdr_row[c - 1], [r[idx] for r in p_rows])
                for idx, c in enumerate(range(mc1, mc2 + 1))
            ]
            p_fields, p_rows = _inject_semantic_notes(p_fields, p_rows, p_notes)
            p_pcts = _normalize_col_pcts(col_widths[mc1 - 1:mc1 - 1 + len(p_fields)])
            layout = _make_base_layout(
                'side_by_side', workbook_group, sheet_order * 10 + pi,
                title_rows if pi == 0 else [], p_pcts,
                paper_orient='landscape',
                panel_role='left' if pi == 0 else 'right',
                panel_title=raw_pname,
                summary_rules=p_sum,
                merge_export_cols=[f'f{c:02d}' for c in m_cols],
                combine_on_single_page=True,
            )
            tables.append({
                'suggested_name': f'{sname}-{clean_pname}',
                'fields': p_fields,
                'rows': p_rows,
                'sample_rows': p_rows[:3],
                'row_count': len(p_rows),
                'layout': layout,
            })
        return {
            'sheet_name': sname,
            'mode': 'side_by_side',
            'mode_label': f'横向并排双表 + 双层表头（{len(tables)} 栏）',
            'ghost_cols_trimmed': ghost_trimmed,
            'preview_rows': preview_rows,
            'warnings': warnings,
            'tables': tables,
        }

    # 形态 3：单页纵向多区块异构小表（如 1.1 人员名单）
    sec_starts = []
    if title_rows:
        sec_starts.append((title_rows[-1]['row'], title_rows[-1]['text']))
    for rr in range(r_ptr, max_r + 1):
        if full_row_merge(rr):
            sec_starts.append((rr, grid[rr - 1][0]))

    if len(sec_starts) >= 2:
        tables = []
        for si, (sr, stitle) in enumerate(sec_starts):
            end_r = sec_starts[si + 1][0] - 1 if si + 1 < len(sec_starts) else max_r
            if sr + 1 > end_r:
                continue
            # 区块标题与表头之间也可能夹空行：表头 = 标题之后第一个非空行，数据自表头下一行起
            hdr_r = sr + 1
            while hdr_r <= end_r and not any(grid[hdr_r - 1][:max_c]):
                hdr_r += 1
            if hdr_r > end_r:
                continue
            raw_hdr = grid[hdr_r - 1]
            eff_cols = len(raw_hdr)
            while eff_cols > 1 and raw_hdr[eff_cols - 1] == '':
                eff_cols -= 1
            m_cols = apply_vertical_ffill(hdr_r + 1, end_r, 1, eff_cols)
            s_rows, s_notes, s_sum = [], [], []
            for dr in range(hdr_r, end_r):
                rv = grid[dr][:eff_cols]
                fv = f_grid[dr][:eff_cols]
                if not any(rv):
                    continue
                if _is_summary_row(rv, fv):
                    s_sum.extend(_extract_summary_rules(rv, fv))
                    continue
                s_rows.append(rv)
                rn = [n for cell_ns in notes_grid[dr][:eff_cols] for n in cell_ns]
                s_notes.append(rn)
            s_fields = [
                _infer_field_from_header(raw_hdr[i], [r[i] for r in s_rows])
                for i in range(eff_cols)
            ]
            s_fields, s_rows = _inject_semantic_notes(s_fields, s_rows, s_notes)
            s_pcts = _normalize_col_pcts(col_widths[:len(s_fields)])
            layout = _make_base_layout(
                'vertical_sections', workbook_group, sheet_order * 10 + si,
                [{'row': sr, 'text': stitle, 'is_meta': False, 'font_px': 16, 'bold': True}],
                s_pcts, paper_orient='portrait',
                summary_rules=s_sum,
                merge_export_cols=[f'f{c:02d}' for c in m_cols],
                combine_on_single_page=True,
            )
            tables.append({
                'suggested_name': stitle[:40] or f'{sname}-区块{si + 1}',
                'fields': s_fields,
                'rows': s_rows,
                'sample_rows': s_rows[:3],
                'row_count': len(s_rows),
                'layout': layout,
            })
        return {
            'sheet_name': sname,
            'mode': 'vertical_sections',
            'mode_label': f'单页纵向多区块（{len(tables)} 段异构小表）',
            'ghost_cols_trimmed': ghost_trimmed,
            'preview_rows': preview_rows,
            'warnings': warnings,
            'tables': tables,
        }

    # 形态 1 / 2：标准二维表或带合并大标题单表
    hdr_r = min(r_ptr, max_r)
    raw_hdr = grid[hdr_r - 1]
    eff_cols = len(raw_hdr)
    while eff_cols > 1 and raw_hdr[eff_cols - 1] == '':
        eff_cols -= 1
    m_cols = apply_vertical_ffill(hdr_r + 1, max_r, 1, eff_cols)
    if m_cols:
        warnings.append(f'检测到 {len(m_cols)} 列存在纵向合并单元格，已自动向下填充补齐每行数据')

    data_rows, row_notes, summary_rules, inline_formula_cnt = [], [], [], 0
    for dr in range(hdr_r, max_r):
        rv = grid[dr][:eff_cols]
        fv = f_grid[dr][:eff_cols]
        if not any(rv):
            continue
        if _is_summary_row(rv, fv):
            summary_rules.extend(_extract_summary_rules(rv, fv))
            continue
        if any(isinstance(f, str) and f.startswith('=') for f in fv):
            inline_formula_cnt += 1
        data_rows.append(rv)
        rn = [n for cell_ns in notes_grid[dr][:eff_cols] for n in cell_ns]
        row_notes.append(rn)

    if inline_formula_cnt:
        warnings.append(f'有 {inline_formula_cnt} 行包含行内 Excel 公式，已保留计算快照值')
    if any(row_notes):
        warnings.append('检测到原表批注或删除线，已自动提取并入备注列')

    fields = [
        _infer_field_from_header(raw_hdr[i], [r[i] for r in data_rows])
        for i in range(eff_cols)
    ]
    fields, data_rows = _inject_semantic_notes(fields, data_rows, row_notes)
    col_pcts = _normalize_col_pcts(col_widths[:len(fields)])
    orient = 'landscape' if len(fields) >= 8 else 'portrait'
    mode = 'standard_titled' if title_rows else 'standard'
    is_wide = len(fields) > _WIDE_TABLE_COL_THRESHOLD
    layout = _make_base_layout(
        mode, workbook_group, sheet_order, title_rows, col_pcts,
        paper_orient=orient, summary_rules=summary_rules,
        merge_export_cols=[f'f{c:02d}' for c in m_cols],
    )
    if is_wide:
        layout['is_wide_table'] = True
        layout['col_px'] = _compute_col_px(fields)
    std_mode_label = (f'超宽二维表（{len(fields)} 列）' if is_wide else ('带合并大标题标准表' if title_rows else '标准二维表'))
    return {
        'sheet_name': sname,
        'mode': mode,
        'mode_label': std_mode_label,
        'is_wide_table': is_wide,
        'detect_metrics': form_metrics,
        'detect_reason': (f'识别为 {len(fields)} 列超宽二维表，A4 视图将自动启用最小可读列宽横向展开保护。' if is_wide else ''),
        'ghost_cols_trimmed': ghost_trimmed,
        'preview_rows': preview_rows,
        'warnings': warnings,
        'tables': [{
            'suggested_name': sname,
            'fields': fields,
            'rows': data_rows,
            'sample_rows': data_rows[:3],
            'row_count': len(data_rows),
            'layout': layout,
        }],
    }


def _xls_to_openpyxl_wb(raw_bytes):
    """将 .xls 二进制工作簿转为内存 openpyxl Workbook（保留全部 Sheet 与合并单元格）。"""
    import xlrd
    try:
        xwb = xlrd.open_workbook(file_contents=raw_bytes, formatting_info=True)
    except Exception:
        xwb = xlrd.open_workbook(file_contents=raw_bytes)
    owb = openpyxl.Workbook()
    owb.remove(owb.active)
    for xsh in xwb.sheets():
        ows = owb.create_sheet(title=(xsh.name or 'Sheet')[:31])
        nrows = min(xsh.nrows, _MAX_SCAN_ROWS)
        ncols = min(xsh.ncols, _MAX_SCAN_COLS)
        for r in range(nrows):
            for c in range(ncols):
                cell = xsh.cell(r, c)
                val = cell.value
                if cell.ctype == xlrd.XL_CELL_DATE:
                    try:
                        dt = xlrd.xldate_as_datetime(val, xwb.datemode)
                        val = dt.strftime('%Y-%m-%d')
                    except Exception:
                        pass
                if val not in (None, ''):
                    ows.cell(r + 1, c + 1, val)
        for (rlo, rhi, clo, chi) in getattr(xsh, 'merged_cells', []) or []:
            if rlo < rhi and clo < chi and rhi <= nrows and chi <= ncols:
                try:
                    ows.merge_cells(start_row=rlo + 1, start_column=clo + 1, end_row=rhi, end_column=chi)
                except Exception:
                    pass
    return owb


def parse_workbook_v2(filename, stream, header_overrides=None, mode_overrides=None):
    """统一入口：解析任意 .xlsx/.xlsm/.xls/.xlsb/.csv，返回完整 V2 工作簿结构树。"""
    ext = os.path.splitext(str(filename or '').strip())[1].lower()
    raw_bytes = stream.read() if hasattr(stream, 'read') else bytes(stream)
    raw_stem = os.path.splitext(os.path.basename(filename or '未命名台账'))[0].strip()
    # 清洗文件名中残留的扩展名与常见副本标记（如 （电子档）(1).xlsx最新）
    cleaned_stem = re.sub(r'\.(xlsx|xls|xlsm|xlsb|csv)', '', raw_stem, flags=re.I)
    cleaned_stem = re.sub(r'[（(]\s*(电子档|副本|复制|最新|\d+)\s*[）)]', '', cleaned_stem)
    cleaned_stem = re.sub(r'(最新|副本)+$', '', cleaned_stem).strip(' _-·')
    workbook_group = cleaned_stem or raw_stem or '未命名台账'
    overrides = header_overrides or {}
    m_overrides = mode_overrides or {}

    if ext in ('.xlsx', '.xlsm'):
        from utils.spreadsheet_reader import _load_openpyxl_safe   # 185：兼容 WPS 文本筛选器
        wb_val = _load_openpyxl_safe(raw_bytes, read_only=False, data_only=True)
        wb_f = _load_openpyxl_safe(raw_bytes, read_only=False, data_only=False)
        sheets = []
        for idx, sname in enumerate(wb_val.sheetnames):
            sh = _parse_openpyxl_sheet(
                wb_val[sname], wb_f[sname], sname,
                workbook_group=workbook_group,
                sheet_order=idx,
                override=overrides.get(sname),
                mode_override=m_overrides.get(sname),
            )
            if sh['tables']:
                sheets.append(sh)
        wb_val.close()
        wb_f.close()
        return {
            'filename': os.path.basename(filename or ''),
            'workbook_group': workbook_group,
            'sheet_count': len(sheets),
            'sheets': sheets,
        }

    # .xls 优先通过 xlrd(formatting_info=True) 转为内存工作簿走完整结构感知管线（保留合并格与多 Sheet）
    if ext == '.xls':
        try:
            owb = _xls_to_openpyxl_wb(raw_bytes)
            sheets = []
            single_sheet = len(owb.sheetnames) == 1
            for idx, sname in enumerate(owb.sheetnames):
                disp_sname = workbook_group if (single_sheet and sname.lower() in ('sheet0', 'sheet1', 'sheet')) else sname
                ov = overrides.get(disp_sname) or overrides.get(sname)
                mov = m_overrides.get(disp_sname) or m_overrides.get(sname)
                sh = _parse_openpyxl_sheet(
                    owb[sname], owb[sname], disp_sname,
                    workbook_group=workbook_group,
                    sheet_order=idx,
                    override=ov,
                    mode_override=mov,
                )
                if sh['tables']:
                    sheets.append(sh)
            owb.close()
            if sheets:
                return {
                    'filename': os.path.basename(filename or ''),
                    'workbook_group': workbook_group,
                    'sheet_count': len(sheets),
                    'sheets': sheets,
                }
        except Exception:
            pass

    # 回退：.xls / .xlsb / .csv 使用统一矩阵读取器（163：支持 header_overrides + 自动跳过合并大标题定位第2行表头）
    from utils.spreadsheet_reader import read_spreadsheet_matrix
    matrix = read_spreadsheet_matrix(filename, io.BytesIO(raw_bytes))
    non_empty = [[_clean_str(c) for c in row] for row in matrix if any(_clean_str(c) for c in row)]
    if not non_empty:
        return {'filename': os.path.basename(filename or ''), 'workbook_group': workbook_group, 'sheet_count': 0, 'sheets': []}

    ov = overrides.get(workbook_group) or overrides.get('Sheet0') or overrides.get('Sheet1') or (next(iter(overrides.values())) if overrides else None)
    hdr_idx = 0
    if isinstance(ov, dict) and ov.get('header_start'):
        h_s = max(1, min(len(non_empty), int(ov['header_start'])))
        hdr_idx = h_s - 1
    else:
        # 自动探测：若第 1 行仅 1~2 个非空单元格（典型合并大标题，如辅具审批表.xls），前 5 行中择首个 ≥3 非空单元格行作为表头
        first_cnt = sum(1 for c in non_empty[0] if c)
        if first_cnt <= 2 and len(non_empty) >= 2:
            for cand_i in range(1, min(5, len(non_empty))):
                if sum(1 for c in non_empty[cand_i] if c) >= 3:
                    hdr_idx = cand_i
                    break
    hdr = non_empty[hdr_idx]
    eff = len(hdr)
    while eff > 1 and hdr[eff - 1] == '':
        eff -= 1
    rows = [r[:eff] + [''] * max(0, eff - len(r)) for r in non_empty[hdr_idx + 1:]]
    fields = [_infer_field_from_header(hdr[i], [r[i] for r in rows]) for i in range(eff)]
    col_pcts = _normalize_col_pcts([12.0] * len(fields))
    is_wide_fb = len(fields) > _WIDE_TABLE_COL_THRESHOLD
    layout = _make_base_layout(
        'standard', workbook_group, 0,
        [{'row': 1, 'text': workbook_group, 'is_meta': False, 'font_px': 18, 'bold': True}],
        col_pcts, paper_orient='landscape' if len(fields) >= 8 else 'portrait',
    )
    if is_wide_fb:
        layout['is_wide_table'] = True
        layout['col_px'] = _compute_col_px(fields)
    return {
        'filename': os.path.basename(filename or ''),
        'workbook_group': workbook_group,
        'sheet_count': 1,
        'sheets': [{
            'sheet_name': workbook_group,
            'mode': 'standard',
            'mode_label': '标准二维表',
            'ghost_cols_trimmed': 0,
            'preview_rows': non_empty[:10],
            'warnings': [],
            'tables': [{
                'suggested_name': workbook_group,
                'fields': fields,
                'rows': rows,
                'sample_rows': rows[:3],
                'row_count': len(rows),
                'layout': layout,
            }],
        }],
    }
