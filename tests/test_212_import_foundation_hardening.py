# -*- coding: utf-8 -*-
"""Patch 212 回归测试：全站导入底座加固。

覆盖：
1. 默认 skip_hidden=True 自动跳过 WPS/Excel 筛选或手工隐藏行，skip_hidden=False 可显式全量读取；
2. read_spreadsheet_table_multi 多 Sheet 读取同样默认跳过隐藏行；
3. 顶部签章/填报说明行（报送单位/填报人/联系电话）自动跳过，不误判为表头；
4. 流动儿童 41 列“左纵向合并 + 右横向分组”两级合并表头正确合成复合列名，且不把子表头当首行数据。
"""
import io
import openpyxl

from utils.spreadsheet_reader import (
    read_spreadsheet_table,
    read_spreadsheet_table_multi,
)


def _xlsx_bytes(rows, hidden_rows=()):
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    for rnum in hidden_rows:
        ws.row_dimensions[rnum].hidden = True
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_default_skips_hidden_rows_and_opt_in_reads_all():
    raw = _xlsx_bytes([
        ['序号', '姓名', '村（社区）'],
        [1, '石垭老人A', '石垭社区'],
        [2, '他村老人B', '他村'],
        [3, '石垭老人C', '石垭社区'],
        [4, '他村老人D', '他村'],
    ], hidden_rows=(3, 5))

    notes = []
    hdrs, rows = read_spreadsheet_table('老人摸排.xlsx', io.BytesIO(raw), notes=notes)
    assert hdrs == ['序号', '姓名', '村（社区）']
    assert [r[1] for r in rows] == ['石垭老人A', '石垭老人C']
    assert notes and '已自动跳过 2 行隐藏数据' in notes[0]

    hdrs2, rows2 = read_spreadsheet_table('老人摸排.xlsx', io.BytesIO(raw), skip_hidden=False)
    assert [r[1] for r in rows2] == ['石垭老人A', '他村老人B', '石垭老人C', '他村老人D']


def test_multi_sheet_skips_hidden_rows_by_default():
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = '一月'
    ws1.append(['姓名', '组别'])
    ws1.append(['可见甲', '1组'])
    ws1.append(['隐藏乙', '2组'])
    ws1.row_dimensions[3].hidden = True
    ws2 = wb.create_sheet('二月')
    ws2.append(['姓名', '组别'])
    ws2.append(['可见丙', '3组'])
    ws2.append(['隐藏丁', '4组'])
    ws2.row_dimensions[3].hidden = True
    buf = io.BytesIO()
    wb.save(buf)

    res = read_spreadsheet_table_multi('多表.xlsx', io.BytesIO(buf.getvalue()))
    assert [r[0] for r in res['rows']] == ['可见甲', '可见丙']


def test_skip_meta_signoff_row_with_contact_phone():
    raw = _xlsx_bytes([
        ['仪陇县城镇燃气安全隐患排查整治台账'],
        ['报送单位（盖章）：日兴镇石垭社区居民委员会', None, None, None, '填报人：林蛟', None, None, None, '联系电话：18781796699'],
        ['序号', '乡镇（街道）', '燃气企业名称', '隐患地址', '隐患情况描述', '隐患分级', '计划整改措施', '整改责任人'],
        [1, '日兴镇', 'XX燃气', '一街1号', '软管老化', '一般', '更换金属管', '张三'],
    ])
    hdrs, rows = read_spreadsheet_table('燃气安全问题台账.xlsx', io.BytesIO(raw))
    assert hdrs[0] == '序号' and '燃气企业名称' in hdrs and '整改责任人' in hdrs
    assert len(rows) == 1 and rows[0][2] == 'XX燃气'


def test_merge_migrant_child_two_level_horizontal_group_header():
    r1 = ['日兴流动儿童登记表']
    r2 = ['序号', '儿童姓名', '身份证号', '儿童性别', '民族', '父亲', None, None, '母亲', None, None, '委托照料人（爷爷婆婆之类的）委托照料人', None]
    r3 = [None, None, None, None, None, '父亲姓名', '父亲身份证号', '联系电话', '母亲姓名', '母亲身份证件号', '联系电话', '委托照料情况', '照料人姓名']
    r4 = [1, '小流', '511324201501011234', '男', '汉族', '大流', '511324198501011234', '13800000001', '流母', '511324198601011234', '13800000002', '祖父母照料', '流爷']
    raw = _xlsx_bytes([r1, r2, r3, r4])

    hdrs, rows = read_spreadsheet_table('日兴镇石垭社区流动儿童摸排信息表.xlsx', io.BytesIO(raw))
    assert len(hdrs) == 13
    assert '父亲姓名' in hdrs and '父亲_联系电话' in hdrs
    assert '母亲姓名' in hdrs and '母亲_联系电话' in hdrs
    assert '委托照料人_委托照料情况' in hdrs and '委托照料人_照料人姓名' in hdrs
    assert len(rows) == 1 and rows[0][1] == '小流'
