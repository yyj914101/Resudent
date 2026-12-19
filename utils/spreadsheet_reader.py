# -*- coding: utf-8 -*-
"""utils/spreadsheet_reader.py — 全站统一表格上传解析器（单一真源）。

统一支持 5 种表格上传格式：
  .xlsx / .xlsm  → openpyxl（read_only=True, data_only=True）
  .xls           → xlrd（97-2003 二进制）+ SpreadsheetML 2003 XML 兜底
  .xlsb          → pyxlsb（Excel 二进制工作簿）
  .csv           → 标准库 csv（UTF-8-SIG / GB18030 / GBK 自动识别）

对外接口：
  SPREADSHEET_EXTS              ('.xlsx', '.xls', '.xlsb', '.csv', '.xlsm')
  SPREADSHEET_ACCEPT            '.xlsx,.xls,.xlsb,.csv,.xlsm'
  SPREADSHEET_EXT_LABEL         '.xlsx / .xls / .xlsb / .csv / .xlsm'
  is_allowed_spreadsheet(name)  -> bool
  preserve_spreadsheet_ext(orig, cleaned_base) -> str
  validate_spreadsheet_magic(filename, data) -> (ok, err_msg)
  read_spreadsheet_matrix(filename, source) -> list[list[Any]]
  read_spreadsheet_table(filename, source) -> (headers, rows)
  read_spreadsheet_dicts(filename, source) -> (headers, list[dict])
  count_spreadsheet_rows(path, limit) -> (count, over_limit)
  list_spreadsheet_sheets(filename, source) -> [{'name': 表名, 'approx_rows': 行数}, ...]
  spreadsheet_filter_notes(filename, source) -> {表名: 筛选/隐藏行提示文案, ...}

185 导入加固：.xlsx/.xlsm 一律经 _load_openpyxl_safe 加载——加载前预清洗 WPS/Excel 文本筛选器，
应用内不要再直接调 openpyxl.load_workbook（tests/test_185_import_hardening.py 有守卫）。
"""
from __future__ import annotations

import csv
import io
import os
import re
import zipfile
import xml.etree.ElementTree as ET
from typing import Any, List, Optional, Sequence, Tuple
from xml.sax.saxutils import unescape

SPREADSHEET_EXTS = ('.xlsx', '.xls', '.xlsb', '.csv', '.xlsm')
SPREADSHEET_ACCEPT = ','.join(SPREADSHEET_EXTS)
SPREADSHEET_EXT_LABEL = ' / '.join(SPREADSHEET_EXTS)
SPREADSHEET_ERR_MSG = f'仅支持 {SPREADSHEET_EXT_LABEL} 格式文件'

_ZIP_MAGICS = (b'PK\x03\x04', b'PK\x05\x06', b'PK\x07\x08')
_OLE2_MAGIC = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'


def get_ext(filename: str) -> str:
    return os.path.splitext(str(filename or '').strip())[1].lower()


def is_allowed_spreadsheet(filename: str) -> bool:
    return get_ext(filename) in SPREADSHEET_EXTS


def preserve_spreadsheet_ext(original_filename: str, cleaned_base: str) -> str:
    """secure_filename 清洗纯中文名后可能丢失扩展名，按原始允许扩展名强保后缀。"""
    ext = get_ext(original_filename)
    if ext not in SPREADSHEET_EXTS:
        ext = '.xlsx'
    base = (cleaned_base or '').strip() or 'upload'
    if not base.lower().endswith(ext):
        base = os.path.splitext(base)[0] + ext if get_ext(base) in SPREADSHEET_EXTS else (base + ext)
    return base


def validate_spreadsheet_magic(filename: str, data: bytes) -> Tuple[bool, str]:
    """按扩展名校验魔数/编码，防止改后缀伪造文件。"""
    ext = get_ext(filename)
    if ext not in SPREADSHEET_EXTS:
        return False, SPREADSHEET_ERR_MSG
    if not data:
        return False, '上传文件为空'
    if ext in ('.xlsx', '.xlsm', '.xlsb'):
        if len(data) < 4 or data[:4] not in _ZIP_MAGICS:
            return False, f'文件内容不是有效的 {ext}（zip 头校验失败）'
        return True, ''
    if ext == '.xls':
        head = data[:512].lstrip()
        if (len(data) >= 8 and data[:8] == _OLE2_MAGIC) or head.startswith(b'<?xml') or b'<Workbook' in head:
            return True, ''
        return False, '文件内容不是有效的 .xls 文件'
    # .csv
    sample = data[:65536]
    if b'\x00' in sample:
        return False, 'CSV 文件包含非法二进制字符'
    for enc in ('utf-8-sig', 'gb18030', 'gbk'):
        try:
            sample.decode(enc)
            return True, ''
        except UnicodeDecodeError:
            continue
    return False, 'CSV 编码无法识别（支持 UTF-8 / GB18030 / GBK）'


def _load_bytes_and_ext(filename: str, source) -> Tuple[bytes, str]:
    """支持传入路径 str/PathLike、bytes、或文件流（FileStorage / BytesIO / BufferedReader）。"""
    if isinstance(source, (str, os.PathLike)):
        path_str = str(source)
        ext = get_ext(filename) or get_ext(path_str)
        with open(path_str, 'rb') as fh:
            return fh.read(), ext
    if isinstance(source, (bytes, bytearray)):
        return bytes(source), get_ext(filename)
    # file-like object
    if hasattr(source, 'seek'):
        try:
            source.seek(0)
        except Exception:
            pass
    data = source.read()
    if isinstance(data, str):
        data = data.encode('utf-8')
    ext = get_ext(filename) or get_ext(getattr(source, 'filename', '') or getattr(source, 'name', ''))
    return data, ext


def _parse_spreadsheetml_xml(data: bytes) -> List[List[Any]]:
    ns = {'ss': 'urn:schemas-microsoft-com:office:spreadsheet'}
    root = ET.fromstring(data)
    out_rows = []
    for row_el in root.findall('.//ss:Worksheet[1]//ss:Table/ss:Row', ns):
        row_vals = []
        col_cursor = 1
        for cell_el in row_el.findall('ss:Cell', ns):
            idx_attr = cell_el.attrib.get('{urn:schemas-microsoft-com:office:spreadsheet}Index')
            if idx_attr:
                target_idx = int(idx_attr)
                while col_cursor < target_idx:
                    row_vals.append('')
                    col_cursor += 1
            data_el = cell_el.find('ss:Data', ns)
            row_vals.append('' if (data_el is None or data_el.text is None) else str(data_el.text))
            col_cursor += 1
        out_rows.append(row_vals)
    return out_rows


def _read_csv_matrix(data: bytes) -> List[List[Any]]:
    text = None
    for enc in ('utf-8-sig', 'gb18030', 'gbk'):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError('CSV 编码无法识别（支持 UTF-8 / GB18030 / GBK）')
    return [list(r) for r in csv.reader(io.StringIO(text))]


def _read_xls_matrix(data: bytes, sheet_name: Optional[str] = None) -> List[List[Any]]:
    stripped = data.lstrip()
    if stripped.startswith(b'<?xml') or b'<Workbook' in stripped[:512]:
        return _parse_spreadsheetml_xml(data)
    try:
        import xlrd
    except ImportError as exc:
        raise RuntimeError('服务器未安装 xlrd，无法解析 .xls；请执行 pip install xlrd 或另存为 .xlsx') from exc
    book = xlrd.open_workbook(file_contents=data)
    sheet = book.sheet_by_name(sheet_name) if (sheet_name and sheet_name in book.sheet_names()) else book.sheet_by_index(0)
    rows = []
    for rx in range(sheet.nrows):
        row_vals = []
        for cx in range(sheet.ncols):
            val = sheet.cell_value(rx, cx)
            if isinstance(val, float) and val.is_integer():
                row_vals.append(int(val))
            else:
                row_vals.append(val)
        rows.append(row_vals)
    return rows


def _read_xlsb_matrix(data: bytes) -> List[List[Any]]:
    try:
        import pyxlsb
    except ImportError as exc:
        raise RuntimeError('服务器未安装 pyxlsb，无法解析 .xlsb；请执行 pip install pyxlsb 或另存为 .xlsx') from exc
    rows = []
    with pyxlsb.open_workbook(io.BytesIO(data)) as wb:
        sheet_names = list(wb.sheets)
        if not sheet_names:
            return []
        with wb.get_sheet(sheet_names[0]) as sheet:
            for row in sheet.rows():
                rows.append([cell.v for cell in row])
    return rows


# ── 185：WPS/Excel 文本筛选器兼容 ──────────────────────────────────────────────
# WPS/Excel 的「文本筛选」落盘为 <customFilter operator="equal" val="石垭社区居委会"/>；openpyxl 3.1.2 的
# CustomFilterValueDescriptor 只放行数字或带通配符的值，纯文本一律 ValueError 拒收。autoFilter/sortState
# 纯属视图元数据（不含单元格数据），加载前整节点剥除对导入零损失。
# openpyxl 只读模式惰性解析：<autoFilter> 位于 <sheetData> 之后，异常在 iter_rows 末尾才抛出，调用点
# 兜不住 → 必须在加载前处理（185A 补丁原实现只包了 load_workbook，三份真实文件打上补丁后仍读不了）。
_FILTER_PART_DIRS = ('xl/worksheets/', 'xl/tables/', 'xl/pivotTables/')
_CUSTOM_FILTER_TAG = b'customFilter'
_AUTO_FILTER_RE = re.compile(rb'<autoFilter\b[^>]*?(?:/>|>.*?</autoFilter>)', re.DOTALL)
_FILTER_VAL_RE = re.compile(rb'<(?:customFilter|filter)\b[^>]*?\bval="([^"]*)"')
_HIDDEN_ROW_ATTRS = (b'hidden="1"', b'hidden="true"')
_FILTER_ERROR_HINTS = ('wildcard', 'autoFilter', 'customFilter', 'numerical')
_SCAN_CHUNK = 1 << 20
_SCAN_TAIL = 512       # 跨块接缝处留给下一块的重叠字节（保证一个筛选器标签整体落在同一块里）


def _strip_xlsx_autofilter(data: bytes) -> bytes:
    """185A：剥除工作簿部件里的 <autoFilter> 节点（连带其下 filterColumn/customFilters/sortState，零改动单元格数据与公式）。"""
    out_buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data), 'r') as zin:
        with zipfile.ZipFile(out_buf, 'w', compression=zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                raw = zin.read(item.filename)
                if item.filename.endswith('.xml') and item.filename.startswith(_FILTER_PART_DIRS):
                    raw = _AUTO_FILTER_RE.sub(b'', raw)
                zout.writestr(item, raw)
    return out_buf.getvalue()


def _next_row_start(buf: bytes, pos: int) -> int:
    """从 pos 起找下一个 <row…> 元素起点（跳过 <rowBreaks 之类同前缀元素）；没有返回 -1。"""
    while True:
        s = buf.find(b'<row', pos)
        if s < 0:
            return -1
        if buf[s + 4:s + 5] in (b' ', b'>', b'/', b'\t', b'\r', b'\n'):
            return s
        pos = s + 4


def _tag_in_span(buf: bytes, tag: bytes, start: int, end: int) -> bool:
    """buf[start:end] 里是否有 <tag> / <tag …> / <tag…/> 元素（标签名后必须紧跟定界符）。"""
    p = buf.find(tag, start)
    return p != -1 and p < end and buf[p + len(tag):p + len(tag) + 1] in (b'>', b' ', b'/', b'\t', b'\r', b'\n')


def _count_valued_rows(zf: zipfile.ZipFile, name: str) -> Tuple[int, int]:
    """逐行清点工作表里有内容的行数，以及其中隐藏的行数（流式读，行元素没跨完块就留到下一块续读）。

    「有内容」= 行内至少一个 <v>（数值/共享字符串下标）或 <is>（内联字符串）；只有格式没有值的空行不计。
    """
    rows = hidden = 0
    carry = b''
    base = 0        # buf 在部件内的绝对偏移
    row_upto = 0    # 已清点到哪（尾部与上一块重叠 512 字节，靠绝对位置去重）
    with zf.open(name) as fh:
        while True:
            chunk = fh.read(_SCAN_CHUNK)
            if not chunk:
                break
            buf = carry + chunk
            pos = max(0, row_upto - base)
            cut = len(buf)
            while True:
                s = _next_row_start(buf, pos)
                if s < 0:
                    break
                gt = buf.find(b'>', s + 4)
                if gt < 0:
                    cut = s
                    break
                if buf[gt - 1:gt] == b'/':       # <row …/> 自闭合，没有单元格
                    pos = gt + 1
                    row_upto = base + pos
                    continue
                end = buf.find(b'</row>', gt)
                if end < 0:                      # 行元素没读完，留到下一块
                    cut = s
                    break
                if _tag_in_span(buf, b'<v', gt, end) or _tag_in_span(buf, b'<is', gt, end):
                    rows += 1
                    tag = buf[s:gt]
                    if any(a in tag for a in _HIDDEN_ROW_ATTRS):
                        hidden += 1
                pos = end + len(b'</row>')
                row_upto = base + pos
            carry = buf[min(cut, max(0, len(buf) - _SCAN_TAIL)):]
            base += len(buf) - len(carry)
    return rows, hidden


def _scan_xlsx_filters(data: bytes) -> dict:
    """185：流式预扫工作簿里的筛选器与隐藏行，返回 {部件路径: {'custom', 'values', 'rows', 'hidden'}}。

    只记真正带文本筛选器/筛选值/隐藏行的部件。rows / hidden 只数有内容的行（表头 + 数据行）：带格式没有值的
    空行不计，否则提示里的「表内共 N 行」会把几千个格式空行算进去（真实优抚花名册 9541 个 <row> 里只有 531 行有值）。
    第一遍全程 C 级子串探测；只有部件里出现过 hidden=" 才对该工作表再读一遍逐行清点。
    非 zip / 加密条目返回 {}，交由 openpyxl 抛它自己的异常，不抢占原有报错口径。
    """
    scan: dict = {}
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for item in zf.infolist():
                name = item.filename
                if not (name.endswith('.xml') and name.startswith(_FILTER_PART_DIRS)):
                    continue
                info = {'custom': False, 'values': [], 'rows': 0, 'hidden': 0}
                is_sheet = name.startswith('xl/worksheets/')
                has_hidden = False
                carry = b''
                base = 0            # buf 在部件内的绝对偏移
                val_upto = 0        # 筛选值已清点到的绝对位置（去跨块重复）
                with zf.open(name) as fh:
                    while True:
                        chunk = fh.read(_SCAN_CHUNK)
                        if not chunk:
                            break
                        buf = carry + chunk
                        if not info['custom'] and _CUSTOM_FILTER_TAG in buf:
                            info['custom'] = True
                        if is_sheet and not has_hidden and b'hidden="' in buf:
                            has_hidden = True
                        for m in _FILTER_VAL_RE.finditer(buf):
                            if base + m.start() >= val_upto:
                                val_upto = base + m.end()
                                if len(info['values']) < 3:
                                    info['values'].append(unescape(m.group(1).decode('utf-8', 'replace')))
                        carry = buf[-_SCAN_TAIL:]
                        base += len(buf) - len(carry)
                if has_hidden:
                    info['rows'], info['hidden'] = _count_valued_rows(zf, name)
                if info['custom'] or info['values'] or info['hidden']:
                    scan[name] = info
    except Exception:
        return {}
    return scan


def _is_filter_error(exc: BaseException) -> bool:
    """异常链（自身 → __cause__ → __context__）里任一条消息带筛选器特征，即判为筛选器不兼容。"""
    seen = set()
    cur = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        msg = str(cur)
        if any(k in msg for k in _FILTER_ERROR_HINTS):
            return True
        cur = getattr(cur, '__cause__', None) or getattr(cur, '__context__', None)
    return False


def _load_openpyxl_safe_ex(source, read_only: bool = True, data_only: bool = True):
    """185：安全加载 .xlsx/.xlsm，返回 (workbook, 预扫结果 dict)。

    加载前先预扫：含文本筛选器即剥除 autoFilter 后再交给 openpyxl；预扫未覆盖而 openpyxl 仍因筛选器
    报错时（如未知部件）整体剥除重试一次；其余解析异常转译为可读文案（仍是 ValueError，调用方口径不变）。
    source 可为 bytes / 路径 / 文件流。
    """
    import openpyxl
    data, _ext = _load_bytes_and_ext('', source)
    scan = _scan_xlsx_filters(data)
    payload = _strip_xlsx_autofilter(data) if any(v['custom'] for v in scan.values()) else data
    try:
        wb = openpyxl.load_workbook(io.BytesIO(payload), read_only=read_only, data_only=data_only)
    except ValueError as exc:
        if not _is_filter_error(exc):
            raise ValueError(f'表格文件解析失败，请确认文件未损坏或另存为标准 .xlsx（{str(exc)[:80]}）') from exc
        try:
            wb = openpyxl.load_workbook(io.BytesIO(_strip_xlsx_autofilter(data)),
                                        read_only=read_only, data_only=data_only)
        except Exception as retry_exc:
            raise ValueError('表格包含不兼容的筛选器或格式，请在 Excel/WPS 中清除筛选后另存为 .xlsx 重试') from retry_exc
    return wb, scan


def _load_openpyxl_safe(source, read_only: bool = True, data_only: bool = True):
    """185A：安全加载 .xlsx/.xlsm（只取工作簿；要预扫结果用 _load_openpyxl_safe_ex）。"""
    return _load_openpyxl_safe_ex(source, read_only=read_only, data_only=data_only)[0]


def _sheet_part_path(ws) -> str:
    """工作表在工作簿包内的部件路径（只读工作表为 _worksheet_path，普通工作表为 path）。"""
    return str(getattr(ws, '_worksheet_path', '') or getattr(ws, 'path', '') or '').lstrip('/')


_ROW_R_ATTR_RE = re.compile(rb'\br="(\d+)"')


def _scan_xlsx_hidden_row_nums(data: bytes) -> dict:
    """212：提取 .xlsx/.xlsm 各工作表内所有标记 hidden="1"/"true" 的 1-based 行号集合。

    返回 {部件路径: set[int]}；无隐藏行的工作表不出现。仅在工作表 XML 出现 b'hidden="' 时触发扫描，
    对普通干净文件零开销。
    """
    out: dict = {}
    if not data:
        return out
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for item in zf.infolist():
                name = item.filename
                if not (name.endswith('.xml') and name.startswith('xl/worksheets/')):
                    continue
                raw = zf.read(name)
                if b'hidden="' not in raw:
                    continue
                hidden_set = set()
                pos = 0
                seq = 0
                while True:
                    s = _next_row_start(raw, pos)
                    if s < 0:
                        break
                    gt = raw.find(b'>', s + 4)
                    if gt < 0:
                        break
                    seq += 1
                    tag = raw[s:gt]
                    if any(a in tag for a in _HIDDEN_ROW_ATTRS):
                        m = _ROW_R_ATTR_RE.search(tag)
                        rnum = int(m.group(1)) if m else seq
                        hidden_set.add(rnum)
                    pos = gt + 1
                if hidden_set:
                    out[name] = hidden_set
    except Exception:
        return {}
    return out


def iter_xlsx_visible_rows(ws, hidden_rows: Optional[set] = None, skip_hidden: bool = True):
    """212：统一迭代工作表行；当 skip_hidden=True 且存在隐藏行时自动跳过筛选/手工隐藏行。"""
    if not skip_hidden or not hidden_rows:
        for row in ws.iter_rows(values_only=True):
            yield list(row or ())
        return
    for seq, row in enumerate(ws.iter_rows(values_only=False), start=1):
        rnum = None
        for cell in row:
            r = getattr(cell, 'row', None)
            if r is not None:
                rnum = int(r)
                break
        if rnum is None:
            rnum = seq
        if rnum in hidden_rows:
            continue
        yield [getattr(cell, 'value', None) for cell in row]


def _filter_note(info: Optional[dict], skip_hidden: bool = True) -> str:
    """把一张工作表的预扫结果写成给经办人看的一句提示；没有隐藏行返回 ''。

    不回显筛选值：真实台账的筛选值有门牌地址、商铺字号（含人名），而回执会经 log_operation 明文入库（R12 口径）。
    212：全站默认仅导入可见行（skip_hidden=True），防止镇级筛选总表的隐藏行误导入本社区台账。
    """
    if not info or not info.get('hidden'):
        return ''
    hidden, rows = int(info['hidden']), int(info['rows'])
    vis = max(rows - hidden, 0)
    if info.get('custom') or info.get('values'):
        head = '源表带筛选条件'
        state = f'其中 {hidden} 行被筛掉隐藏'
    else:
        head = '源表存在隐藏行'
        state = f'其中 {hidden} 行处于隐藏状态'
    if skip_hidden:
        return (f'⚠ {head}：表内共 {rows} 行，{state}（可见仅 {vis} 行）；'
                f'已自动跳过 {hidden} 行隐藏数据，仅导入可见的 {vis} 行')
    return (f'⚠ {head}：表内共 {rows} 行，{state}（可见仅 {vis} 行）；'
            '本次按全量模式导入（含隐藏行）')


def _sheet_filter_note(scan: dict, ws, skip_hidden: bool = True) -> str:
    return _filter_note((scan or {}).get(_sheet_part_path(ws)), skip_hidden=skip_hidden)


def _read_xlsx_matrix(data: bytes, sheet_name: Optional[str] = None,
                      notes: Optional[List[str]] = None,
                      skip_hidden: bool = True) -> List[List[Any]]:
    wb, scan = _load_openpyxl_safe_ex(data, read_only=True, data_only=True)
    hidden_map = _scan_xlsx_hidden_row_nums(data) if skip_hidden else {}
    try:
        if sheet_name and sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
        else:
            ws = wb.active
        part = _sheet_part_path(ws)
        if notes is not None:
            note = _sheet_filter_note(scan, ws, skip_hidden=skip_hidden)
            if note:
                notes.append(note)
        return list(iter_xlsx_visible_rows(ws, hidden_map.get(part), skip_hidden=skip_hidden))
    finally:
        wb.close()


def spreadsheet_filter_notes(filename: str, source) -> dict:
    """185：探测工作簿各工作表的筛选/隐藏行情况，返回 {表名: 提示文案}（无隐藏行的表不出现）。

    WPS/Excel 里「筛选出石垭社区」后保存的文件，被筛掉的行仍在文件中、只是标了隐藏；导入按表内全部行
    处理（不丢数据），由调用方把提示拼进回执提醒经办人。自带逐 Sheet 遍历的导入端点（如低保多 Sheet）用它取提示。
    """
    data, ext = _load_bytes_and_ext(filename, source)
    if ext not in ('.xlsx', '.xlsm') or not data:
        return {}
    wb, scan = _load_openpyxl_safe_ex(data, read_only=True, data_only=True)
    try:
        out = {}
        for sn in wb.sheetnames:
            note = _sheet_filter_note(scan, wb[sn])
            if note:
                out[sn] = note
        return out
    finally:
        wb.close()


def list_spreadsheet_sheets(filename: str, source, max_sheets: int = 30) -> List[dict]:
    """185A：通用多 Sheet 探测接口，供残疾/低保等导入弹窗统一渲染工作表选择区。"""
    data, ext = _load_bytes_and_ext(filename, source)
    if not data:
        raise ValueError('上传文件为空')
    if ext not in SPREADSHEET_EXTS:
        if len(data) >= 8 and data[:8] == _OLE2_MAGIC:
            ext = '.xls'
        elif len(data) >= 4 and data[:4] in _ZIP_MAGICS:
            ext = '.xlsx'
        else:
            raise ValueError(SPREADSHEET_ERR_MSG)
    if ext in ('.xlsx', '.xlsm'):
        wb = _load_openpyxl_safe(data, read_only=True, data_only=True)
        try:
            out = []
            for sn in wb.sheetnames[:max_sheets]:
                ws = wb[sn]
                out.append({'name': sn, 'approx_rows': int(ws.max_row or 0)})
            return out
        finally:
            wb.close()
    if ext == '.xls':
        stripped = data.lstrip()
        if not (stripped.startswith(b'<?xml') or b'<Workbook' in stripped[:512]):
            import xlrd
            book = xlrd.open_workbook(file_contents=data)
            return [{'name': sn, 'approx_rows': int(book.sheet_by_name(sn).nrows)}
                    for sn in book.sheet_names()[:max_sheets]]
    base = os.path.splitext(os.path.basename(filename or 'Sheet1'))[0] or 'Sheet1'
    return [{'name': base, 'approx_rows': 0}]


def read_spreadsheet_matrix(filename: str, source, sheet_name: Optional[str] = None,
                            notes: Optional[List[str]] = None,
                            skip_hidden: bool = True) -> List[List[Any]]:
    """统一读取任意支持的表格文件为二维列表（保留原始行顺序与空行，支持可选 sheet_name）。

    notes: 传入 list 时回收源表提示（185：筛选隐藏行提醒），不传不探测不影响返回值。
    """
    data, ext = _load_bytes_and_ext(filename, source)
    if not data:
        raise ValueError('上传文件为空')
    if ext not in SPREADSHEET_EXTS:
        # 按魔数兜底识别无后缀路径
        if len(data) >= 8 and data[:8] == _OLE2_MAGIC:
            ext = '.xls'
        elif len(data) >= 4 and data[:4] in _ZIP_MAGICS:
            ext = '.xlsx'
        else:
            raise ValueError(SPREADSHEET_ERR_MSG)

    if ext == '.csv':
        return _read_csv_matrix(data)
    if ext == '.xls':
        return _read_xls_matrix(data, sheet_name=sheet_name)
    if ext == '.xlsb':
        return _read_xlsb_matrix(data)
    # .xlsx / .xlsm
    return _read_xlsx_matrix(data, sheet_name=sheet_name, notes=notes, skip_hidden=skip_hidden)


def _non_empty_count(row: Sequence[Any]) -> int:
    return sum(1 for c in (row or ()) if c is not None and str(c).strip() != '')


_LEAF_HEADER_HINTS = ('姓名', '身份证', '性别', '序号', '联系电话', '手机号', '户号', '户编号')


_META_ROW_PREFIXES = (
    '报送单位', '填报单位', '制表单位', '填报人', '填报时间', '填报日期',
    '审核人', '负责人', '联系电话', '单位', '日期', '时间',
)


def _is_meta_info_row(row: Sequence[Any]) -> bool:
    """212：识别顶部签章/填报说明行（如「报送单位（盖章）：… | 填报人：林蛟 | 联系电话：187…」）。"""
    cells = [str(c).strip() for c in (row or ()) if c is not None and str(c).strip() != '']
    if not cells or len(cells) > 4:
        return False
    kv_hits = 0
    for s in cells:
        if ('：' in s or ':' in s) and any(p in s.split('：')[0].split(':')[0] for p in _META_ROW_PREFIXES):
            kv_hits += 1
    return kv_hits >= max(1, (len(cells) + 1) // 2)


def _leaf_hint_count(row: Sequence[Any]) -> int:
    """一行里命中的叶子表头特征词个数（去重）。"""
    text = ' '.join(str(c) for c in (row or ()) if c is not None)
    return sum(1 for k in _LEAF_HEADER_HINTS if k in text)


def _detect_header_row_index(non_empty_rows: List[List[Any]]) -> int:
    """自动跳过顶部大标题行 / 填报说明元数据行 / 多级合并表头的分组行（Patch C-3 + 185）。

    保守规则（零误伤普通 1 列 / 2 列极简表）：
    - 仅在前 6 行非空行内探测；
    - 若当前行非空单元格数 == 1，且后续 4 行内存在非空单元格数 >= 2 的行 → 判为大标题行跳过；
    - 若当前行非空单元格数 == 2，且后续 4 行内存在非空单元格数 >= 4 的行 → 判为顶部副标题/填报说明行跳过；
    - 185A：当前行 3~4 格、下一行即 ≥8 列真表头且当前行不含叶子表头特征词 → 判为分组标题行跳过；
    - 185：宽分组行——大标题与合并区逐格重复的组名同行（如「日兴镇退役军人/军属基本信息 | 一、基本信息 ×N」，
      13 格/10 非空）。这类行自身不含任何叶子表头特征词，而紧随其后的一行含 ≥2 个特征词、不比它窄，
      且它的每个非空格在下一行同列都有值 → 跳过；
    - 否则当前行即为真实表头行。
    """
    limit = min(len(non_empty_rows), 12)
    for idx in range(limit):
        cur_row = non_empty_rows[idx]
        cur_cnt = _non_empty_count(cur_row)
        lookahead = non_empty_rows[idx + 1:min(len(non_empty_rows), idx + 8)]
        max_next = max((_non_empty_count(r) for r in lookahead), default=0)
        if cur_cnt == 1 and max_next >= 2:
            continue
        if cur_cnt == 2 and max_next >= 4:
            continue
        if 2 <= cur_cnt <= 4 and idx + 1 < len(non_empty_rows) and _is_meta_info_row(cur_row):
            next_cnt = _non_empty_count(non_empty_rows[idx + 1])
            if next_cnt >= max(cur_cnt * 2, 5):
                continue
        if 3 <= cur_cnt <= 4 and idx + 1 < len(non_empty_rows):
            next_row = non_empty_rows[idx + 1]
            next_cnt = _non_empty_count(next_row)
            cur_text = ' '.join(str(c) for c in cur_row if c is not None)
            if next_cnt >= max(cur_cnt * 2, 8) and not any(k in cur_text for k in _LEAF_HEADER_HINTS):
                continue
        if cur_cnt >= 3 and idx + 1 < len(non_empty_rows):
            next_row = non_empty_rows[idx + 1]
            if (_leaf_hint_count(cur_row) == 0 and _leaf_hint_count(next_row) >= 2
                    and _non_empty_count(next_row) >= cur_cnt and _covered_by_next(cur_row, next_row)):
                continue
        return idx
    return 0


def _covered_by_next(cur_row: Sequence[Any], next_row: Sequence[Any]) -> bool:
    """当前行每个非空格，下一行同列都有值。

    纯分组行（「一、基本信息」横跨若干列）满足；「纵向合并的叶子列名 + 分组名」混合行不满足
    （妇联换届统计表 R1 的乡镇/村/主任是否为女在 R2 同列是空的）——那种行是真表头的一部分，不能整行跳。
    """
    for i, c in enumerate(cur_row):
        if c is None or str(c).strip() == '':
            continue
        if i >= len(next_row) or next_row[i] is None or str(next_row[i]).strip() == '':
            return False
    return True


def _is_label_cell(v: Any) -> bool:
    """表头格特征：短文本、非纯数字/日期片段、无 6 位以上连续数字（排除证件号、电话、金额等数据格）。"""
    if v is None or not isinstance(v, str):
        return False
    s = v.strip()
    if not s or len(s) > 24:
        return False
    return not re.fullmatch(r'[\d.\-/%]+', s) and not re.search(r'\d{6,}', s)


def _clean_group_prefix(raw: str) -> str:
    """清理合并分组名中的括号长说明或重复粘贴尾巴（如「委托照料人（爷爷婆婆…）委托照料人」→「委托照料人」）。"""
    s = re.sub(r'[（(][^）)]*[）)]', '', raw or '').strip()
    if not s:
        return (raw or '').strip()
    s_compact = re.sub(r'\s+', '', s)
    m = re.fullmatch(r'(.{2,12}?)\1+', s_compact)
    if m:
        return m.group(1)
    tokens = [t for t in re.split(r'\s+', s) if t]
    if tokens:
        head = tokens[0]
        if len(head) >= 2 and all(head in t for t in tokens):
            return head
    return s


def _is_group_label_cell(v: Any) -> bool:
    if v is None or not isinstance(v, str):
        return False
    s = v.strip()
    if not s or len(s) > 100:
        return False
    return not re.fullmatch(r'[\d.\-/%]+', s) and not re.search(r'\d{6,}', s)


def _merge_two_level_header(non_empty_rows: List[List[Any]], hdr_idx: int):
    """185 + 212：两级合并表头 → 返回 (复合表头, 数据起始下标)；不是这种形态返回 None。

    兼容两种真实生产形态：
    1. 纵向重复型（如留守儿童花名册 21 列）：R1 与 R2 均含叶子表头，且同列同名 ≥1 格；
    2. 左侧纵向合并 + 右侧横向分组型（如流动儿童摸排表 41 列）：R1 左侧为叶子列名（R2 同列为空），
       R1 右侧为横向合并分组名（如 父亲 / 母亲 / 委托照料人，后续同组格为空），R2 仅在分组区填写子列名。
    """
    if hdr_idx + 1 >= len(non_empty_rows):
        return None
    r1, r2 = list(non_empty_rows[hdr_idx]), list(non_empty_rows[hdr_idx + 1])
    width = max(len(r1), len(r2))
    r1 += [None] * (width - len(r1))
    r2 += [None] * (width - len(r2))
    if _non_empty_count(r1) < 3 or _non_empty_count(r2) < 3:
        return None
    if not all(_is_group_label_cell(v) for v in r1 if v is not None and str(v).strip() != ''):
        return None
    if not all(_is_label_cell(v) for v in r2 if v is not None and str(v).strip() != ''):
        return None
    ta = ['' if v is None else str(v).replace('\r', '').replace('\n', '').strip() for v in r1]
    tb = ['' if v is None else str(v).replace('\r', '').replace('\n', '').strip() for v in r2]
    same = sum(1 for a, b in zip(ta, tb) if a and a == b)
    if same > 0 and not all(a == b for a, b in zip(ta, tb)):
        merged = [f'{a}_{b}' if (a and b and a != b) else (a or b) for a, b in zip(ta, tb)]
        return merged, hdr_idx + 2
    # 形态 2：左侧 R1 有值且 R2 为空（≥3 格），右侧 R2 有子列名（≥3 格）、至少 1 个 R1/R2 重叠分组起点，
    # 且至少 1 个横向合并续格（R1 为空而 R2 非空，避免把左侧稀疏数据行误判为二级子表头）
    left_only = sum(1 for a, b in zip(ta, tb) if a and not b)
    sub_cols = sum(1 for b in tb if b)
    group_starts = sum(1 for a, b in zip(ta, tb) if a and b and a != b)
    horiz_cont = sum(1 for a, b in zip(ta, tb) if not a and b)
    if left_only >= 3 and sub_cols >= 3 and group_starts >= 1 and horiz_cont >= 1:
        merged = []
        cur_group = ''
        for a, b in zip(ta, tb):
            if b:
                if a:
                    cur_group = _clean_group_prefix(a)
                if cur_group:
                    if b.startswith(cur_group + '_') or (b.startswith(cur_group) and len(b) > len(cur_group)):
                        merged.append(b)
                    else:
                        merged.append(f'{cur_group}_{b}')
                else:
                    merged.append(b)
            else:
                cur_group = ''
                merged.append(a)
        return merged, hdr_idx + 2
    return None


def _pick_header(non_empty_rows: List[List[Any]], hdr_idx: int) -> Tuple[List[Any], int]:
    """取表头单元格与数据起始下标（两级合并表头自动合成复合列名）。"""
    merged = _merge_two_level_header(non_empty_rows, hdr_idx)
    if merged is not None:
        return merged
    return non_empty_rows[hdr_idx], hdr_idx + 1


def _trim_trailing_empty(row: Sequence[Any]) -> List[Any]:
    """154：裁剪尾端连续空列（防御 Excel 脏格式把 max_column 撑到 16380 列导致的内存/索引膨胀）。"""
    lst = list(row or ())
    end = len(lst)
    while end > 0 and (lst[end - 1] is None or str(lst[end - 1]).strip() == ''):
        end -= 1
    return lst[:end]


def read_spreadsheet_table(filename: str, source, sheet_name: Optional[str] = None,
                           header_row: Optional[int] = None,
                           notes: Optional[List[str]] = None,
                           skip_hidden: bool = True) -> Tuple[List[str], List[List[Any]]]:
    """读取表头行与其余非空数据行（list[list]），自动跳过顶部合并大标题/分组行、清理表头换行符并裁剪尾端脏空列。

    notes: 传入 list 时回收源表提示（185：源表带筛选条件、被筛掉的隐藏行同样会入库），路由拼进回执即可。
    """
    matrix = read_spreadsheet_matrix(filename, source, sheet_name=sheet_name, notes=notes, skip_hidden=skip_hidden)
    non_empty: List[List[Any]] = []
    for raw in matrix:
        trimmed = _trim_trailing_empty(raw)
        if not trimmed:
            continue
        non_empty.append(trimmed)
    if not non_empty:
        return [], []
    if header_row is not None and isinstance(header_row, int) and header_row >= 1:
        hdr_idx = min(header_row - 1, len(non_empty) - 1)
        hdr_cells, data_start = non_empty[hdr_idx], hdr_idx + 1
    else:
        hdr_cells, data_start = _pick_header(non_empty, _detect_header_row_index(non_empty))
    headers = [
        '' if c is None else str(c).replace('\r', '').replace('\n', '').strip()
        for c in hdr_cells
    ]
    while headers and headers[-1] == '':
        headers.pop()
    width = len(headers)
    rows = [r[:width] for r in non_empty[data_start:]] if width else non_empty[data_start:]
    return headers, rows


def read_spreadsheet_table_multi(filename: str, source, max_sheets: int = 30,
                                 same_header_threshold: float = 0.7,
                                 domain: str | None = None,
                                 skip_hidden: bool = True) -> dict:
    """152：多 Sheet 表读取——同构 sheet 自动合并、不同构/无表头 sheet 跳过并回执名单。

    返回 {'headers': [...], 'rows': [...], 'merged_sheets': [名...], 'skipped_sheets': [{'sheet': 名, 'reason': 原因}]}。
    - 逐 sheet：非空行 → _detect_header_row_index（C-3 大标题跳过）→ 表头归一（去换行/星号/必填标注）；
    - 同构判定 = 与首个成功 sheet 表头集合的 Jaccard 相似度 ≥ same_header_threshold
      （0.7：兼容真实花名册「所在支部/所在党小组」一字差 0.75 与个别增删列；异构台账 0.1~0.3 远低于此线）；
    - 合并时**按表头名对齐重排**（首个 sheet 的 headers 为基准序；后续 sheet 缺列填 None、
      多余列丢弃）；对齐识别「同一业务列的不同叫法」：domain 别名表内互为 canonical/alias
      的表头视为等价（party：所在支部/所在党小组/所在党支部 同指支部列）；
    - 无表头脏表（首非空行呈数据状）与异构台账由低相似度天然拦截，回执带原因。
    - xlsx/xlsm 多 sheet 真遍历；xls/csv 单表文件天然单 sheet（行为与 read_spreadsheet_table 等价）。
    """
    ext = get_ext(filename)
    headers: List[str] = []
    rows: List[List[Any]] = []
    merged: List[str] = []
    skipped: List[dict] = []
    base_set: set = set()
    # domain 别名等价对：(a, b) 互为同 canonical 的成员 → 对齐时视为同一业务列
    equiv_pairs: set = set()
    if domain:
        from utils.header_aliases import _merged_aliases
        for canonical, aliases in _merged_aliases(domain).items():
            members = [canonical] + list(aliases)
            for i in range(len(members)):
                for j in range(len(members)):
                    if i != j:
                        equiv_pairs.add((members[i], members[j]))

    def _same_column(a: str, b: str) -> bool:
        return a == b or (a, b) in equiv_pairs or (b, a) in equiv_pairs

    def _norm_headers(raw_headers) -> List[str]:
        from utils.header_aliases import clean_header_text
        return [clean_header_text('' if c is None else str(c)) for c in raw_headers]

    if ext in ('.xlsx', '.xlsm'):
        data, _ = _load_bytes_and_ext(filename, source)
        wb = _load_openpyxl_safe(data, read_only=True, data_only=True)
        hidden_map = _scan_xlsx_hidden_row_nums(data) if skip_hidden else {}
        try:
            for sn in wb.sheetnames[:max_sheets]:
                ws = wb[sn]
                non_empty = []
                for raw in iter_xlsx_visible_rows(ws, hidden_map.get(_sheet_part_path(ws)), skip_hidden=skip_hidden):
                    trimmed = _trim_trailing_empty(raw)
                    if not trimmed:
                        continue
                    non_empty.append(trimmed)
                if not non_empty:
                    skipped.append({'sheet': sn, 'reason': '空表'})
                    continue
                hdr_idx = _detect_header_row_index(non_empty)
                hdr_cells, data_start = _pick_header(non_empty, hdr_idx)
                # 154：保留原始列索引（不压缩中间空表头列，避免数据列整体左移错位），仅裁剪尾端空表头
                raw_norm = _norm_headers(hdr_cells)
                while raw_norm and not raw_norm[-1]:
                    raw_norm.pop()
                non_blank_headers = [h for h in raw_norm if h]
                if not non_blank_headers:
                    skipped.append({'sheet': sn, 'reason': '未识别到表头（无表头脏表，已跳过）'})
                    continue
                if not headers:
                    headers = raw_norm
                    base_set = set(non_blank_headers)
                    width = len(headers)
                    rows.extend([r[:width] for r in non_empty[data_start:]])
                    merged.append(sn)
                    continue
                # 同构判定：Jaccard 相似度（仅按非空表头集合）
                cur_set = set(non_blank_headers)
                union = base_set | cur_set
                inter = base_set & cur_set
                jaccard = (len(inter) / len(union)) if union else 0.0
                if jaccard < same_header_threshold:
                    skipped.append({'sheet': sn,
                                    'reason': '表头与首个数据表不同构（相似度 %.0f%%），已跳过' % (jaccard * 100)})
                    continue
                # 按原始列索引对齐重排到基准 headers 序（保留中间空列位置，绝不错列）
                raw_by_col = non_empty[data_start:]
                mapped = []
                used = set()
                for h in headers:
                    if not h:
                        mapped.append(None)
                        continue
                    src = None
                    for i, ch in enumerate(raw_norm):
                        if not ch or i in used:
                            continue
                        if _same_column(h, ch):
                            src = i
                            used.add(i)
                            break
                    mapped.append(src)
                aligned = []
                for raw in raw_by_col:
                    aligned.append([raw[m] if m is not None and m < len(raw) else None for m in mapped])
                rows.extend(aligned)
                merged.append(sn)
        finally:
            wb.close()
        return {'headers': headers, 'rows': rows,
                'merged_sheets': merged, 'skipped_sheets': skipped}

    # xls/csv/xlsb：单表源——等价 read_spreadsheet_table
    h, r = read_spreadsheet_table(filename, source)
    merged.append('sheet1')
    return {'headers': h, 'rows': r, 'merged_sheets': merged, 'skipped_sheets': []}


def read_spreadsheet_dicts(filename: str, source, skip_hidden: bool = True) -> Tuple[List[str], List[dict]]:
    """读取首行为表头、其余非空行为 dict 列表（对齐 import_engine.read_xlsx 契约）。"""
    headers, rows = read_spreadsheet_table(filename, source, skip_hidden=skip_hidden)
    if not headers:
        return [], []
    dict_rows = []
    for raw in rows:
        dict_rows.append({
            headers[i]: (raw[i] if i < len(raw) else None)
            for i in range(len(headers))
        })
    return headers, dict_rows


def count_spreadsheet_rows(path: str, limit: int) -> Tuple[int, bool]:
    """统计数据行数（不含表头），达到 limit 即早停返回 (count, True)。

    语义对齐旧 count_rows_xlsx（034 行数护栏）：count >= limit 即判超限
    （调用处传 MAX_IMPORT_ROWS + 1 → 恰好 MAX_IMPORT_ROWS 行放行，边界行不漏拦）。
    """
    ext = get_ext(path)
    if ext in ('.xlsx', '.xlsm'):
        wb = _load_openpyxl_safe(path, read_only=True, data_only=True)
        try:
            ws = wb.active
            n = 0
            for idx, _row in enumerate(ws.iter_rows(values_only=True)):
                if idx == 0:
                    continue
                n += 1
                if n >= limit:
                    return n, True
            return n, False
        finally:
            wb.close()
    _headers, rows = read_spreadsheet_table(path, path)
    n = len(rows)
    return n, (n >= limit)
