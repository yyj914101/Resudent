# -*- coding: utf-8 -*-
"""tests/test_154_364bea3_hotfix.py — 154 热修回归：多 Sheet 中间空列不偏移 + 16380 脏空列裁剪 + 语法与 JS 护栏。"""
import io
import os
import py_compile
import sys

import openpyxl

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_multi_sheet_preserves_index_with_blank_header_col_and_trims_dirty_cols():
    from utils.spreadsheet_reader import read_spreadsheet_table, read_spreadsheet_table_multi

    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = '主册'
    # 5 个共享非空表头 + 中间故意留 1 列空表头（索引 2） + 1 个别名等价表头（Jaccard = 5/7 = 0.714 >= 0.70），尾端追加脏空白格
    ws1.append(['序号', '姓名', None, '性别', '民族', '身份证号', '所在支部', None, None, None])
    ws1.append(['1', '张三', '无关占位', '男', '汉', '110101199001011234', '第一党支部', None, None, None])

    ws2 = wb.create_sheet('支部册')
    ws2.append(['序号', '姓名', None, '性别', '民族', '身份证号', '所在党小组', None, None])
    ws2.append(['1', '李四', '无关占位2', '女', '汉', '110101199001015678', '第二党支部', None, None])

    buf = io.BytesIO()
    wb.save(buf)
    data = buf.getvalue()

    # 1) read_spreadsheet_table 裁剪尾端空列
    h_single, r_single = read_spreadsheet_table('dirty.xlsx', data)
    assert h_single == ['序号', '姓名', '', '性别', '民族', '身份证号', '所在支部']
    assert r_single[0] == ['1', '张三', '无关占位', '男', '汉', '110101199001011234', '第一党支部']

    # 2) read_spreadsheet_table_multi 保留中间空列原索引，绝不左移错位
    res = read_spreadsheet_table_multi('dirty.xlsx', data, domain='party')
    assert res['merged_sheets'] == ['主册', '支部册']
    assert res['headers'] == ['序号', '姓名', '', '性别', '民族', '身份证号', '所在支部']
    assert len(res['rows']) == 2
    assert res['rows'][0][5] == '110101199001011234'
    assert res['rows'][0][6] == '第一党支部'
    assert res['rows'][1][5] == '110101199001015678'
    assert res['rows'][1][6] == '第二党支部'


def test_py_compile_fixed_files():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for rel in (
        'scripts/seed_demo_extra.py',
        'tests/test_086_governance_expand.py',
        'utils/spreadsheet_reader.py',
        'routes/care.py',
        'routes/youshu.py',
    ):
        py_compile.compile(os.path.join(root, rel), doraise=True)


def test_organization_list_js_has_fill_select_and_no_dup_modal_show():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    js = open(os.path.join(root, 'static/js/pages/organization_list.js'), encoding='utf-8').read()
    assert 'function _fillSelectOptions(' in js
    assert "        } else {\n            $('#formModal').modal('show');\n        }\n        $('#formModal').modal('show');" not in js
