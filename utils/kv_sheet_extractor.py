# -*- coding: utf-8 -*-
"""utils/kv_sheet_extractor.py — 全站可复用的 Excel 单页 KV 表单批量抽取引擎。

适用场景：基层业务中常见的「一事一表 / 一人一表」2 列竖向登记表（如文明实践活动记录
单页表：左侧为「活动时间 / 活动地点 / 参加人员 / 活动主题 / 活动内容」标签列，右侧为
对应填报内容，常含纵向合并单元格、标签换行与 Excel 序列日期号）。

特性：
1. 支持直接传入多个 `.xlsx` 文件，或包含多个 `.xlsx` 的 `.zip` 压缩包（自动兼容
   Windows GBK / UTF-8 中文文件名，自动过滤 `~$` 临时锁文件与全空空白模板表）；
2. 自动展开合并单元格、清洗多行标签（如 `活\\n\\n动\\n\\n内\\n\\n容` → `活动内容`）；
3. 标签含「时间 / 日期」且单元格为 Excel 序列号（30000~60000）时自动转为 `YYYY-MM-DD`，
   同时完整保留自然语言区间（如 `2026年1月至2月`、`2026年春节期间`）；
4. 可选 `domain` 别名映射（如 `domain='civilization'` 将 `活动时间` 归一为 `活动日期`），
   同时保留所有未映射的扩展标签列，零信息丢失。
"""
import datetime
import io
import os
import re
import zipfile
from typing import Any, Dict, List, Optional, Sequence, Tuple

_WS_AND_COLON_RE = re.compile(r'[\s\u3000:：]+')
_DATE_LABEL_HINTS = ('时间', '日期')

# 领域级规范列名映射（仅对命中标签做温和归一，未命中标签原样保留）
_DOMAIN_LABEL_ALIASES: Dict[str, Dict[str, str]] = {
    'civilization': {
        '活动时间': '活动日期',
        '开展时间': '活动日期',
        '时间': '活动日期',
        '活动名称': '活动主题',
        '主题': '活动主题',
        '地点': '活动地点',
        '开展地点': '活动地点',
        '参加人员': '参与人员',
        '参与对象': '参与人员',
        '活动简要内容': '活动内容',
        '内容': '活动内容',
    },
}

_DOMAIN_PREFERRED_ORDER: Dict[str, Tuple[str, ...]] = {
    'civilization': (
        '活动日期', '活动主题', '活动类型', '参与人数',
        '活动地点', '参与人员', '活动内容', '来源文件',
    ),
}


def _normalize_label(raw: Any) -> str:
    if raw is None:
        return ''
    return _WS_AND_COLON_RE.sub('', str(raw)).strip()


def _format_cell_value(label: str, val: Any) -> Tuple[str, bool]:
    """格式化单元格值，返回 (规范字符串, 是否发生 Excel 序列日期换算)。"""
    if val is None:
        return '', False
    if isinstance(val, datetime.datetime):
        return val.strftime('%Y-%m-%d'), False
    if isinstance(val, datetime.date):
        return val.isoformat(), False
    is_date_label = any(h in label for h in _DATE_LABEL_HINTS)
    if is_date_label and isinstance(val, (int, float)) and 30000 <= val <= 60000:
        dt = datetime.date(1899, 12, 30) + datetime.timedelta(days=int(val))
        return dt.isoformat(), True
    if isinstance(val, float) and val.is_integer():
        return str(int(val)), False
    text = str(val).strip()
    if is_date_label and re.fullmatch(r'\d{5}(?:\.0+)?', text):
        num = int(float(text))
        if 30000 <= num <= 60000:
            dt = datetime.date(1899, 12, 30) + datetime.timedelta(days=num)
            return dt.isoformat(), True
    # 剥离首尾多余对称双引号，保持文本整洁
    if len(text) >= 2 and text[0] in ('"', '“') and text[-1] in ('"', '”'):
        text = text[1:-1].strip()
    return text, False


def _build_merged_lookup(ws) -> Dict[Tuple[int, int], Any]:
    """把合并区域内每个单元格映射到左上角主格的值，避免读到 None。"""
    lookup: Dict[Tuple[int, int], Any] = {}
    for rng in ws.merged_cells.ranges:
        top_val = ws.cell(rng.min_row, rng.min_col).value
        if top_val is None:
            continue
        for r in range(rng.min_row, rng.max_row + 1):
            for c in range(rng.min_col, rng.max_col + 1):
                lookup[(r, c)] = top_val
    return lookup


def _load_kv_workbook(xlsx_bytes: bytes):
    """185：KV 表单一律经安全加载器（WPS 文本筛选器的 customFilter 会让 openpyxl 直接拒收整本工作簿）。"""
    from utils.spreadsheet_reader import _load_openpyxl_safe
    return _load_openpyxl_safe(xlsx_bytes, read_only=False, data_only=True)


def extract_kv_sheet(xlsx_bytes: bytes, filename: str = '',
                     domain: Optional[str] = None) -> Dict[str, Any]:
    """解析单个竖向 KV 表单 .xlsx，返回字段字典与规范化元信息。"""
    wb = _load_kv_workbook(xlsx_bytes)   # 185：经安全加载器（兼容 WPS 文本筛选器）
    try:
        ws = wb.active
        max_row = min(ws.max_row or 0, 200)
        max_col = min(ws.max_column or 0, 12)
        merged = _build_merged_lookup(ws)
        aliases = _DOMAIN_LABEL_ALIASES.get(domain or '', {})

        fields: Dict[str, str] = {}
        date_normalized: List[Dict[str, str]] = []
        seen_pairs = set()

        def _cell(r: int, c: int) -> Any:
            v = ws.cell(r, c).value
            if v is None and (r, c) in merged:
                v = merged[(r, c)]
            return v

        for r in range(1, max_row + 1):
            # 跳过首行单格大标题（如跨全表合并的「日兴镇石垭社区新时代文明实践活动记录」）
            c1 = _cell(r, 1)
            c2 = _cell(r, 2) if max_col >= 2 else None
            if r == 1 and c1 is not None and c2 == c1:
                continue
            # 支持 2 列 KV（A=标签, B=值）或 4 列双栏 KV（A/B + C/D）
            col_pairs = [(1, 2)]
            if max_col >= 4:
                col_pairs.append((3, 4))
            for lc, vc in col_pairs:
                raw_label = _cell(r, lc)
                raw_val = _cell(r, vc)
                label = _normalize_label(raw_label)
                if not label or len(label) > 20:
                    continue
                if raw_val == raw_label and (r, lc) in merged and (r, vc) in merged:
                    # 整行横向合并标题行
                    continue
                canon = aliases.get(label, label)
                val_str, was_serial = _format_cell_value(canon, raw_val)
                pair_key = (canon, val_str)
                if pair_key in seen_pairs:
                    continue
                seen_pairs.add(pair_key)
                if canon not in fields or (not fields[canon] and val_str):
                    fields[canon] = val_str
                if was_serial:
                    date_normalized.append({
                        'field': canon,
                        'raw': str(raw_val),
                        'normalized': val_str,
                    })

        non_empty = [v for v in fields.values() if v]
        return {
            'source_file': os.path.basename(filename or ''),
            'fields': fields,
            'non_empty_count': len(non_empty),
            'date_normalized': date_normalized,
        }
    finally:
        wb.close()


def _decode_zip_filename(info: zipfile.ZipInfo) -> str:
    if info.flag_bits & 0x800:
        return info.filename
    try:
        return info.filename.encode('cp437').decode('gb18030')
    except Exception:
        return info.filename


def expand_uploaded_files(files: Sequence[Tuple[str, bytes]]) -> List[Tuple[str, bytes]]:
    """展开上传列表：遇到 .zip 自动解压其中的 .xlsx，过滤 macOS/__MACOSX 与 ~$ 临时锁文件。"""
    expanded: List[Tuple[str, bytes]] = []
    for fname, raw in files:
        base = os.path.basename(fname or '')
        low = base.lower()
        if low.endswith('.zip'):
            with zipfile.ZipFile(io.BytesIO(raw), 'r') as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    inner = _decode_zip_filename(info)
                    inner_base = os.path.basename(inner)
                    if (not inner_base or inner_base.startswith('~$')
                            or inner_base.startswith('.')
                            or '__MACOSX' in inner):
                        continue
                    if inner_base.lower().endswith('.xlsx'):
                        expanded.append((inner_base, zf.read(info)))
        elif low.endswith('.xlsx') and not base.startswith('~$'):
            expanded.append((base, raw))
    return expanded


def extract_kv_batch(files: Sequence[Tuple[str, bytes]],
                     domain: Optional[str] = None,
                     include_source_col: bool = True) -> Dict[str, Any]:
    """批量抽取多个单页 KV Excel（或 ZIP），返回统一 headers + rows + skipped 明细。"""
    expanded = expand_uploaded_files(files)
    items: List[Dict[str, Any]] = []
    skipped: List[Dict[str, str]] = []
    discovered_keys: List[str] = []

    for fname, raw in expanded:
        try:
            rec = extract_kv_sheet(raw, filename=fname, domain=domain)
        except Exception as exc:
            skipped.append({'source_file': fname, 'reason': f'解析失败：{exc}'})
            continue
        if rec['non_empty_count'] == 0:
            skipped.append({'source_file': fname, 'reason': '空白模板表（无填报内容），已自动跳过'})
            continue
        if include_source_col:
            rec['fields']['来源文件'] = fname
        items.append(rec)
        for k in rec['fields']:
            if k not in discovered_keys:
                discovered_keys.append(k)

    # 按领域推荐列序排序，其余未列出的扩展列保持首次出现顺序追加在末尾
    preferred = _DOMAIN_PREFERRED_ORDER.get(domain or '', ())
    headers = [h for h in preferred if h in discovered_keys]
    for k in discovered_keys:
        if k not in headers:
            headers.append(k)

    rows = [[item['fields'].get(h, '') for h in headers] for item in items]
    return {
        'headers': headers,
        'rows': rows,
        'items': items,
        'skipped': skipped,
        'total_files': len(expanded),
    }


# ================================================================== 文明实践站专属直导解析（计划清单 / 多 Sheet 队伍花名册）

_ROSTER_HEADER_FIX = {
    '文化程度': '文化程度',
    '文化 程度': '文化程度',
    '学历': '文化程度',
    '政治面貌': '政治面貌',
    '整治面貌': '政治面貌',
    '身份证号码': '身份证号',
    '身份证号': '身份证号',
    '联系电话': '联系电话',
    '手机号码': '联系电话',
    '居住地': '居住地',
    '家庭地址': '居住地',
    '现居住址': '居住地',
    '从事行业': '从事行业',
    '个人特长': '个人特长',
    '姓名': '姓名',
    '性别': '性别',
    '年龄': '年龄',
}

ROSTER_CANONICAL_HEADERS = [
    '所属队伍', '姓名', '性别', '年龄', '文化程度',
    '身份证号', '联系电话', '居住地', '政治面貌', '从事行业', '个人特长',
]

PLAN_CANONICAL_HEADERS = ['月度主题', '计划时间', '地点', '活动主题及内容', '活动类型']


def _clean_scalar(val: Any) -> str:
    if val is None:
        return ''
    if isinstance(val, datetime.datetime):
        return val.strftime('%Y-%m-%d')
    if isinstance(val, datetime.date):
        return val.isoformat()
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    return str(val).strip()


def extract_civilization_plan(xlsx_bytes: bytes) -> Dict[str, Any]:
    """解析《文明实践活动计划清单.xlsx》（自动优先取「公示版」或首 Sheet，提取月度分节与计划行）。"""
    wb = _load_kv_workbook(xlsx_bytes)   # 185：经安全加载器（兼容 WPS 文本筛选器）
    try:
        sheet_name = '公示版' if '公示版' in wb.sheetnames else wb.sheetnames[0]
        ws = wb[sheet_name]
        max_row = min(ws.max_row or 0, 2000)
        max_col = min(ws.max_column or 0, 12)

        # 查找表头行（含「时间」和「地点」/「活动」）
        header_row = 1
        col_idx = {'date': 1, 'place': 2, 'content': 3, 'type': 4}
        for r in range(1, min(max_row + 1, 10)):
            cells = [_normalize_label(ws.cell(r, c).value) for c in range(1, max_col + 1)]
            if any('时间' in x for x in cells) and any('地点' in x or '内容' in x or '主题' in x for x in cells):
                header_row = r
                for ci, txt in enumerate(cells, 1):
                    if '时间' in txt or '日期' in txt:
                        col_idx['date'] = ci
                    elif '地点' in txt:
                        col_idx['place'] = ci
                    elif '内容' in txt or '主题' in txt:
                        col_idx['content'] = ci
                    elif '类型' in txt or '分类' in txt:
                        col_idx['type'] = ci
                break

        rows: List[List[str]] = []
        cur_month = ''
        for r in range(header_row + 1, max_row + 1):
            c_date = _clean_scalar(ws.cell(r, col_idx['date']).value)
            c_place = _clean_scalar(ws.cell(r, col_idx['place']).value)
            c_content = _clean_scalar(ws.cell(r, col_idx['content']).value)
            c_type = _clean_scalar(ws.cell(r, col_idx['type']).value)
            if not any((c_date, c_place, c_content, c_type)):
                continue
            # 月度小节合并行：仅首列有文本（如「一月：爱心暖心月...」）
            if c_date and not c_place and not c_content:
                cur_month = c_date.splitlines()[0].strip()[:40]
                continue
            rows.append([cur_month, c_date, c_place, c_content, c_type])

        return {
            'sheet_name': sheet_name,
            'headers': list(PLAN_CANONICAL_HEADERS),
            'rows': rows,
        }
    finally:
        wb.close()


def extract_multi_sheet_roster(xlsx_bytes: bytes, default_team: str = '报名登记表') -> Dict[str, Any]:
    """解析多 Sheet 实践队伍花名册（7 支队伍自动合并并写入「所属队伍」）或单 Sheet 志愿者报名表。"""
    wb = _load_kv_workbook(xlsx_bytes)   # 185：经安全加载器（兼容 WPS 文本筛选器）
    try:
        rows: List[List[str]] = []
        sheets_summary: List[Dict[str, Any]] = []
        generic_names = {'sheet1', 'sheet2', 'sheet3', '工作表1'}

        for sn in wb.sheetnames:
            ws = wb[sn]
            max_row = min(ws.max_row or 0, 5000)
            max_col = min(ws.max_column or 0, 30)
            if max_row < 2:
                continue

            # 自动定位含「姓名」的表头行
            header_row = None
            col_map: Dict[str, int] = {}
            for r in range(1, min(max_row + 1, 10)):
                raw_cells = [str(ws.cell(r, c).value or '').strip() for c in range(1, max_col + 1)]
                norm_cells = [_WS_AND_COLON_RE.sub('', x) for x in raw_cells]
                if '姓名' in norm_cells:
                    header_row = r
                    for ci, (raw_h, norm_h) in enumerate(zip(raw_cells, norm_cells), 1):
                        canon = _ROSTER_HEADER_FIX.get(raw_h) or _ROSTER_HEADER_FIX.get(norm_h)
                        if canon and canon not in col_map:
                            col_map[canon] = ci
                    break
            if header_row is None or '姓名' not in col_map:
                continue

            team_label = default_team if sn.strip().lower() in generic_names else sn.strip()
            sheet_count = 0
            for r in range(header_row + 1, max_row + 1):
                name = _clean_scalar(ws.cell(r, col_map['姓名']).value)
                # 清洗姓名中的多余空白（如「刘 军」→「刘军」）
                name = re.sub(r'\s+', '', name)
                if not name or name in ('姓名', '合计', '总计'):
                    continue
                rec = [team_label]
                for h in ROSTER_CANONICAL_HEADERS[1:]:
                    ci = col_map.get(h)
                    val = _clean_scalar(ws.cell(r, ci).value) if ci else ''
                    if h in ('姓名', '身份证号', '联系电话'):
                        val = re.sub(r'\s+', '', val)
                    rec.append(val)
                rows.append(rec)
                sheet_count += 1
            if sheet_count > 0:
                sheets_summary.append({'sheet': team_label, 'count': sheet_count})

        return {
            'headers': list(ROSTER_CANONICAL_HEADERS),
            'rows': rows,
            'sheets': sheets_summary,
        }
    finally:
        wb.close()


# ================================================================== 158 民兵花名册与妇联/残协换届专属解析

ELECTION_ROSTER_SCHEMAS: Dict[str, Dict[str, Any]] = {
    'fl_reps': {
        'code': 'election_fl_reps',
        'name': '妇联妇女代表明细表',
        'headers': ['姓名', '民族', '籍贯', '文化程度', '出生年月', '年龄', '党派', '现任职务', '所在组'],
    },
    'fl_candidates': {
        'code': 'election_fl_candidates',
        'name': '妇联执委候选人花名册',
        'headers': ['姓名', '民族', '籍贯', '文化程度', '出生年月', '党派', '现任职务', '备注'],
    },
    'fl_committee': {
        'code': 'election_fl_committee',
        'name': '妇联换届选举班子统计表',
        'headers': ['姓名', '年龄', '政治面貌', '学历', '联系电话', '从事职业', '在村妇联职务'],
    },
    'cx_review': {
        'code': 'election_cx_review',
        'name': '残协代表综合考察报告',
        'headers': ['姓名', '性别', '民族', '身份证号', '考察情况', '备注'],
    },
}


def extract_militia_roster(xlsx_bytes: bytes) -> List[Dict[str, Any]]:
    """解析《7.2、石垭社区普通民兵.xlsx》：拆出组织架构核心列 + 原表扩展列（extra_info）。"""
    wb = _load_kv_workbook(xlsx_bytes)   # 185：经安全加载器（兼容 WPS 文本筛选器）
    try:
        ws = wb.active
        max_row = min(ws.max_row or 0, 5000)
        max_col = min(ws.max_column or 0, 25)
        header_row = None
        headers: List[str] = []
        for r in range(1, min(max_row + 1, 10)):
            cells = [_normalize_label(ws.cell(r, c).value) for c in range(1, max_col + 1)]
            if '姓名' in cells:
                header_row = r
                headers = [str(ws.cell(r, c).value or '').strip().replace('\n', '') for c in range(1, max_col + 1)]
                break
        if header_row is None:
            return []

        core_map = {
            '姓名': 'name',
            '职务': 'position',
            '身份证号': 'id_card',
            '身份证号码': 'id_card',
            '联系电话': 'phone',
            '手机号码': 'phone',
            '政治面貌': 'politics_status',
            '整治面貌': 'politics_status',
        }
        skip_labels = {'序号', ''}
        records: List[Dict[str, Any]] = []
        for r in range(header_row + 1, max_row + 1):
            row_vals = [_clean_scalar(ws.cell(r, c).value) for c in range(1, max_col + 1)]
            item: Dict[str, Any] = {'extra': {}}
            for raw_h, val in zip(headers, row_vals):
                nh = _normalize_label(raw_h)
                if nh in skip_labels:
                    continue
                if nh in core_map:
                    key = core_map[nh]
                    if key in ('name', 'id_card', 'phone'):
                        val = re.sub(r'\s+', '', val)
                    item[key] = val
                elif val:
                    item['extra'][raw_h.strip()] = val
            name = (item.get('name') or '').strip()
            # 跳过分组小节行（如「日兴镇石垭社区普通民兵连」：仅首格有字、其余均空）
            if not name or name in ('姓名', '合计', '总计'):
                continue
            if not any((item.get('position'), item.get('id_card'), item.get('phone'), item.get('politics_status'), item['extra'])):
                continue
            records.append(item)
        return records
    finally:
        wb.close()


def extract_election_roster(xlsx_bytes: bytes, kind: str) -> Dict[str, Any]:
    """解析 4 类换届名册/统计表（自动兼容单层表头与 14 号双层合并表头）。"""
    if kind not in ELECTION_ROSTER_SCHEMAS:
        raise ValueError(f'不支持的换届名册类型：{kind}')
    schema = ELECTION_ROSTER_SCHEMAS[kind]
    canonical = list(schema['headers'])

    wb = _load_kv_workbook(xlsx_bytes)   # 185：经安全加载器（兼容 WPS 文本筛选器）
    try:
        ws = wb.active
        max_row = min(ws.max_row or 0, 3000)
        max_col = min(ws.max_column or 0, 25)
        header_row = None
        col_map: Dict[str, int] = {}

        alias_map = {
            '姓名': '姓名',
            '性别': '性别',
            '民族': '民族',
            '籍贯': '籍贯',
            '文化程度': '文化程度',
            '文化 程度': '文化程度',
            '学历': '学历' if '学历' in canonical else '文化程度',
            '出生年月': '出生年月',
            '出生日期': '出生年月',
            '年龄': '年龄',
            '党派': '党派',
            '政治面貌': '政治面貌' if '政治面貌' in canonical else '党派',
            '现任职务': '现任职务',
            '在村（社区）妇联职务': '在村妇联职务',
            '在村社区妇联职务': '在村妇联职务',
            '在村妇联职务': '在村妇联职务',
            '妇联职务': '在村妇联职务',
            '从事职业': '从事职业',
            '联系电话': '联系电话',
            '手机号码': '联系电话',
            '身份证号码': '身份证号',
            '身份证号': '身份证号',
            '考察情况': '考察情况',
            '综合考察情况': '考察情况',
            '所在组': '所在组',
            '组别': '所在组',
            '备注': '备注',
        }

        for r in range(1, min(max_row + 1, 10)):
            norm_cells = [_normalize_label(ws.cell(r, c).value) for c in range(1, max_col + 1)]
            if '姓名' in norm_cells:
                header_row = r
                for ci, nh in enumerate(norm_cells, 1):
                    target = alias_map.get(nh)
                    if not target:
                        if '妇联职务' in nh:
                            target = '在村妇联职务'
                        elif '身份证' in nh:
                            target = '身份证号'
                        elif '考察' in nh:
                            target = '考察情况'
                    if target and target in canonical and target not in col_map:
                        col_map[target] = ci
                # 7-3 妇女代表明细表第 10 列常见无表头「所在组」数字列
                if kind == 'fl_reps' and '所在组' not in col_map and max_col >= 10:
                    col_map['所在组'] = 10
                break

        if header_row is None or '姓名' not in col_map:
            return {'headers': canonical, 'rows': []}

        rows: List[List[str]] = []
        for r in range(header_row + 1, max_row + 1):
            name = re.sub(r'\s+', '', _clean_scalar(ws.cell(r, col_map['姓名']).value))
            if not name or name in ('姓名', '合计', '总计') or name.startswith('说明'):
                continue
            rec: List[str] = []
            for h in canonical:
                ci = col_map.get(h)
                val = _clean_scalar(ws.cell(r, ci).value) if ci else ''
                if h in ('姓名', '身份证号', '联系电话'):
                    val = re.sub(r'\s+', '', val)
                rec.append(val)
            rows.append(rec)
        return {'headers': canonical, 'rows': rows}
    finally:
        wb.close()
