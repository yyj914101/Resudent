# -*- coding: utf-8 -*-
"""全站 Excel / Word A4 纸张适配与防撑爆公共底座（Patch 192D）。

提供两套无侵入守卫函数：
1. apply_excel_a4_setup / apply_workbook_a4_setup：
   - 强制 PAPERSIZE_A4；
   - 按有效列数/估算总宽自动判定 A4 纵向或横向；
   - 开启 fitToPage + fitToWidth=1 + fitToHeight=0（横向永不拆页，纵向自然分页）；
   - 自动重复打印表头行（print_title_rows），约束单列宽上限并启用自动换行，防止长文本撑爆或缩成蚂蚁字。
2. ensure_docx_a4_guard：
   - 对非 A4 纸型节区归一为标准 A4（210mm x 297mm 或横向 297mm x 210mm）；
   - 钳制页边距在安全区间，约束 Word 内表格总宽不超过可用版心宽度并开启 autofit。
"""
from openpyxl.styles import Alignment
from openpyxl.utils import get_column_letter

_DEFAULT_WRAP = Alignment(wrap_text=True, vertical="center")


def _display_len(val) -> int:
    """估算单元格显示宽度（中文按 2 计，ASCII 按 1 计）。"""
    if val is None:
        return 0
    s = str(val).splitlines()[0] if str(val) else ""
    total = 0
    for ch in s:
        total += 2 if ord(ch) > 127 else 1
    return total


def apply_excel_a4_setup(
    ws,
    orientation: str = "auto",
    repeat_header_rows: int = 1,
    wrap_text: bool = True,
    min_col_width: float = 9.0,
    max_col_width: float = 34.0,
):
    """为单个 openpyxl Worksheet 应用标准 A4 防撑爆打印配置。"""
    max_col = max(1, int(ws.max_column or 1))
    max_row = int(ws.max_row or 0)

    total_est_width = 0.0
    sample_rows = min(max_row, 80)
    for col_idx in range(1, max_col + 1):
        letter = get_column_letter(col_idx)
        dim = ws.column_dimensions[letter]
        cur_w = float(dim.width) if dim.width else 0.0

        est = 0
        for r_idx in range(1, sample_rows + 1):
            est = max(est, _display_len(ws.cell(row=r_idx, column=col_idx).value))
        target_w = max(cur_w, min(max_col_width, max(min_col_width, est + 3)))
        target_w = min(max_col_width, max(min_col_width, target_w))
        dim.width = round(target_w, 1)
        total_est_width += target_w

    if wrap_text and max_row > 0:
        for r_idx in range(1, max_row + 1):
            for c_idx in range(1, max_col + 1):
                cell = ws.cell(row=r_idx, column=c_idx)
                if cell.value is None:
                    continue
                al = cell.alignment
                if al is None or (not al.wrap_text and not any((
                    al.horizontal, al.vertical, al.text_rotation,
                    al.shrink_to_fit, al.indent,
                ))):
                    cell.alignment = _DEFAULT_WRAP
                elif not al.wrap_text:
                    cell.alignment = Alignment(
                        horizontal=al.horizontal,
                        vertical=al.vertical or "center",
                        text_rotation=al.text_rotation,
                        wrap_text=True,
                        shrink_to_fit=al.shrink_to_fit,
                        indent=al.indent,
                    )

    if orientation == "auto":
        use_landscape = max_col >= 8 or total_est_width > 95.0
        ws.page_setup.orientation = (
            ws.ORIENTATION_LANDSCAPE if use_landscape else ws.ORIENTATION_PORTRAIT
        )
    elif orientation == "landscape":
        ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    else:
        ws.page_setup.orientation = ws.ORIENTATION_PORTRAIT

    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0

    ws.page_margins.left = 0.35
    ws.page_margins.right = 0.35
    ws.page_margins.top = 0.5
    ws.page_margins.bottom = 0.5
    ws.page_margins.header = 0.25
    ws.page_margins.footer = 0.25
    ws.print_options.horizontalCentered = True

    if repeat_header_rows and repeat_header_rows >= 1 and max_row >= repeat_header_rows:
        ws.print_title_rows = f"1:{int(repeat_header_rows)}"

    return ws


def apply_workbook_a4_setup(wb, orientation: str = "auto", repeat_header_rows: int = 1, **kwargs):
    """对整个 openpyxl Workbook 的所有工作表统一应用 A4 防撑爆设置。"""
    for ws in wb.worksheets:
        apply_excel_a4_setup(
            ws,
            orientation=orientation,
            repeat_header_rows=repeat_header_rows,
            **kwargs,
        )
    return wb


def ensure_docx_a4_guard(doc, default_margin_mm: float = 20.0):
    """为 python-docx Document 加装 A4 版心与宽表防撑爆守卫。"""
    from docx.shared import Mm

    a4_short_mm = 210.0
    a4_long_mm = 297.0
    tol_mm = 4.0

    min_printable_emu = None
    for sec in doc.sections:
        w_mm = sec.page_width.mm if sec.page_width else 0.0
        h_mm = sec.page_height.mm if sec.page_height else 0.0
        is_landscape = w_mm > h_mm and w_mm > 0 and h_mm > 0

        if is_landscape:
            if abs(w_mm - a4_long_mm) > tol_mm or abs(h_mm - a4_short_mm) > tol_mm:
                sec.page_width = Mm(a4_long_mm)
                sec.page_height = Mm(a4_short_mm)
        else:
            if abs(w_mm - a4_short_mm) > tol_mm or abs(h_mm - a4_long_mm) > tol_mm:
                sec.page_width = Mm(a4_short_mm)
                sec.page_height = Mm(a4_long_mm)

        for attr in ("top_margin", "bottom_margin", "left_margin", "right_margin"):
            cur = getattr(sec, attr, None)
            cur_mm = cur.mm if cur else default_margin_mm
            clamped = max(8.0, min(38.0, cur_mm))
            setattr(sec, attr, Mm(clamped))

        printable = int(sec.page_width) - int(sec.left_margin) - int(sec.right_margin)
        if printable > 0:
            if min_printable_emu is None or printable < min_printable_emu:
                min_printable_emu = printable

    if min_printable_emu and getattr(doc, "tables", None):
        for tbl in doc.tables:
            try:
                tbl.autofit = True
                col_widths = [int(c.width) for c in tbl.columns if c.width]
                total_w = sum(col_widths)
                if total_w > min_printable_emu and total_w > 0:
                    ratio = min_printable_emu / float(total_w)
                    for col in tbl.columns:
                        if col.width:
                            col.width = max(int(Mm(8)), int(int(col.width) * ratio))
            except Exception:
                continue

    return doc
