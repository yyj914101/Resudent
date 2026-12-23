# -*- coding: utf-8 -*-
"""185 导入加固回归：真实文件驱动的表格底座修复 + 锁定态导入入口集中守卫 + 前后端契约。

与 185A 外发补丁的差异（套打后真模型复核，测试全绿 ≠ 真实文件可用）：
- #8 WPS 文本筛选器：补丁只包了 load_workbook，而 openpyxl 只读模式惰性解析，异常在 iter_rows 末尾才抛，
  三份真实文件（低保档案/优抚花名册/退役建档）打上补丁后仍读不了。本测试用真实 openpyxl + 真实形态的
  WPS XML 复现（不再用假的 load_workbook），并覆盖预扫分块边界、数据无损、损坏文件口径不变。
- #11 多级表头：补丁只认 3~4 格分组行；真实退役文件是「大标题 + 合并区逐格重复的组名」13 格行，
  留守儿童花名册是两级合并表头（父亲×5 / 母亲×6 / 监护人×5）。本测试钉住两种真实形态与不误伤形态。
- 锁定态守卫：补丁逐端点护了 6 个入口；隔离实例锁定态逐端点探测发现域批量引擎 8 个域把无证件号的残缺行
  写进业务表、7 个直导入口 500。改为按路由规则集中拦截，本测试在锁定态下逐端点断言 423（行为型守卫）。
"""
import io
import json
import os
import re
import zipfile

import openpyxl
import pytest

_VAL = '石垭社区居委会'.encode('utf-8')
WPS_FILTER_BLOCK = (
    # 与真实文件同形：<autoFilter> 在 </sheetData> 之后，内部还夹着 WPS 写错位的 sortState / extLst
    b'<autoFilter ref="A2:D6" xmlns:etc="http://www.wps.cn/officeDocument/2017/etCustomData" '
    b'etc:filterBottomFollowUsedRange="0">'
    b'<filterColumn colId="0"><customFilters>'
    b'<customFilter operator="equal" val="' + _VAL + b'"/></customFilters></filterColumn>'
    b'<sortState ref="A2:D6"><sortCondition ref="A2"/></sortState><extLst/></autoFilter>'
)


def _openpyxl_rejects_text_filter() -> bool:
    """当前 openpyxl 是否拒收不带通配符的文本筛选值（3.1.2 拒收；requirements 钉 3.1.5，以运行时为准）。"""
    from openpyxl.worksheet.filters import CustomFilter
    try:
        CustomFilter(operator='equal', val='石垭社区居委会')
    except ValueError:
        return True
    return False


def _make_xlsx_bytes(sheets, inject_wps_autofilter=False, hidden_rows=(), plain_autofilter=False):
    """构造内存 .xlsx。

    inject_wps_autofilter：往第 1 个工作表注入 WPS 文本筛选器（纯中文 customFilter，真实形态）；
    hidden_rows：把这些行号标记为隐藏（WPS 筛选后落盘的形态）；plain_autofilter：openpyxl 原生 autoFilter（合法）。
    """
    wb = openpyxl.Workbook()
    first = True
    for name, rows in sheets.items():
        ws = wb.active if first else wb.create_sheet(title=name)
        if first:
            ws.title = name
            for r in hidden_rows:
                ws.row_dimensions[r].hidden = True
            if plain_autofilter:
                ws.auto_filter.ref = 'A1:D%d' % max(2, len(rows))
            first = False
        for r in rows:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    raw = buf.getvalue()
    if not inject_wps_autofilter:
        return raw
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw), 'r') as zin, \
            zipfile.ZipFile(out, 'w', compression=zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            content = zin.read(item.filename)
            if item.filename == 'xl/worksheets/sheet1.xml':
                assert b'</sheetData>' in content
                content = content.replace(b'</sheetData>', b'</sheetData>' + WPS_FILTER_BLOCK, 1)
            zout.writestr(item, content)
    return out.getvalue()


def _with_blank_rows(raw, count=900):
    """往第 1 个工作表塞「有格式没值」的空行，外加一条跨多个分块的超长隐藏数据行。

    对应真实优抚花名册形态：9541 个 <row> 里只有 531 行有值——提示里的「表内共 N 行」不能把格式空行算进去。
    """
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw), 'r') as zin, \
            zipfile.ZipFile(out, 'w', compression=zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            content = zin.read(item.filename)
            if item.filename == 'xl/worksheets/sheet1.xml':
                blanks = b''.join(b'<row r="%d" spans="1:4" s="1" customFormat="1"/>' % (100 + i)
                                  for i in range(count // 2))
                blanks += b''.join(b'<row r="%d" spans="1:4" s="1" customFormat="1">'
                                   b'<c r="A%d" s="1"/><c r="B%d" s="1"/></row>' % (5000 + i, 5000 + i, 5000 + i)
                                   for i in range(count // 2))
                blanks += b'<row r="9999" spans="1:4" hidden="1"><c r="A9999" s="1"/></row>'      # 隐藏的空行
                long_text = ('长' * 1500).encode('utf-8')
                blanks += (b'<row r="9000" spans="1:4" hidden="1"><c r="C9000" t="inlineStr"><is><t>'
                           + long_text + b'</t></is></c></row>')                                # 比分块还长的隐藏数据行
                content = content.replace(b'</sheetData>', blanks + b'</sheetData>', 1)
            zout.writestr(item, content)
    return out.getvalue()


ROSTER = [['姓名', '身份证号', '保障人数', '月保障金额'],
          ['测试甲', '511324199001010011', 2, 545],
          ['测试乙', '511324199001010022', 1, 300],
          ['测试丙', '511324199001010033', 3, 700],
          ['测试丁', '511324199001010044', 2, 545],
          ['测试戊', '511324199001010055', 1, 300]]


def _make_client(app, username='t185_admin'):
    from models import db, User
    with app.app_context():
        user = User(username=username, password_hash='x', role_id=1, is_active=True)
        db.session.add(user)
        db.session.commit()
        uid = user.id
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = uid
        sess['username'] = username
        sess['csrf_token'] = 'tok-185'
    return client


@pytest.fixture()
def ctx(isolated_app_factory):
    """隔离应用（临时库）+ 已解锁密钥 + 超管登录态。"""
    from utils.crypto import key_holder, generate_salt
    if not key_holder.is_initialized:
        key_holder.initialize('t185-test', salt=generate_salt())
    app = isolated_app_factory()
    return app, _make_client(app)


def _lock(monkeypatch):
    from utils.crypto import key_holder
    monkeypatch.setattr(type(key_holder), 'is_initialized', property(lambda self: False))


def _post_file(client, url, raw, filename='t185.xlsx', **form):
    data = {'file': (io.BytesIO(raw), filename)}
    for k, v in form.items():
        data[k] = v
    return client.post(url, data=data, content_type='multipart/form-data')


# ══════════════════════════════ #8 WPS 文本筛选器 ══════════════════════════════

def test_01_wps_text_filter_real_lazy_failure_is_fixed():
    """真实 openpyxl + 真实形态 WPS XML：加载不抛、迭代末尾才抛；经统一读取器各入口无损解析。"""
    from utils.spreadsheet_reader import (
        read_spreadsheet_table, read_spreadsheet_matrix, list_spreadsheet_sheets,
        read_spreadsheet_table_multi, spreadsheet_filter_notes,
    )
    raw = _make_xlsx_bytes({'人员档案2026': ROSTER}, inject_wps_autofilter=True, hidden_rows=(3, 5))

    # 对照：坐实失败形态——只读模式 load_workbook 成功，iter_rows 到末尾（<autoFilter> 在 </sheetData> 之后）才抛
    if _openpyxl_rejects_text_filter():
        wb_raw = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        ws_raw = wb_raw['人员档案2026']
        with pytest.raises(ValueError):
            list(ws_raw.iter_rows(values_only=True))
        wb_raw.close()

    headers, rows = read_spreadsheet_table('低保_wps.xlsx', io.BytesIO(raw))
    assert headers == ['姓名', '身份证号', '保障人数', '月保障金额']
    assert [r[0] for r in rows] == ['测试甲', '测试丙', '测试戊']   # 212：默认跳过筛选隐藏行，仅导可见行
    _h_all, rows_all = read_spreadsheet_table('人员档案.xlsx', io.BytesIO(raw), skip_hidden=False)
    assert [r[0] for r in rows_all] == ['测试甲', '测试乙', '测试丙', '测试丁', '测试戊']

    matrix = read_spreadsheet_matrix('x.xlsx', io.BytesIO(raw))
    assert len(matrix) == 4   # 212：默认跳过 2 行隐藏行（1 表头 + 3 可见行）
    assert [s['name'] for s in list_spreadsheet_sheets('x.xlsx', io.BytesIO(raw))] == ['人员档案2026']
    multi = read_spreadsheet_table_multi('x.xlsx', io.BytesIO(raw))
    assert multi['headers'][:2] == ['姓名', '身份证号'] and len(multi['rows']) == 3

    # 隐藏行提示：单表入口 notes 回收；整本工作簿按表名返回；干净文件不产生提示
    notes = []
    read_spreadsheet_table('x.xlsx', io.BytesIO(raw), notes=notes)
    assert len(notes) == 1 and '⚠ 源表带筛选条件：表内共 6 行，其中 2 行被筛掉隐藏（可见仅 4 行）' in notes[0]
    assert '石垭社区居委会' not in notes[0]      # 不回显筛选值：真实台账的筛选值有门牌地址/含人名的字号，回执会明文进操作日志
    assert set(spreadsheet_filter_notes('x.xlsx', io.BytesIO(raw))) == {'人员档案2026'}
    clean = _make_xlsx_bytes({'人员档案2026': ROSTER})
    clean_notes = []
    read_spreadsheet_table('x.xlsx', io.BytesIO(clean), notes=clean_notes)
    assert clean_notes == [] and spreadsheet_filter_notes('x.xlsx', io.BytesIO(clean)) == {}

    # 自带逐 Sheet 遍历的读取器（低保多 Sheet）同享修复
    from routes.dibao import _extract_dibao_sheets
    dib = _extract_dibao_sheets('低保_wps.xlsx', raw)
    assert dib[0][0] == '人员档案2026' and len(dib[0][2]) == 3


def test_02_wps_text_filter_fixed_across_all_load_paths(tmp_path):
    """reader 之外的上传解析入口（行数护栏/居民主档引擎/非只读加载/软表 V2）同享修复。"""
    from utils.spreadsheet_reader import count_spreadsheet_rows, _load_openpyxl_safe
    from utils import import_engine
    raw = _make_xlsx_bytes({'人员档案2026': ROSTER}, inject_wps_autofilter=True)
    path = tmp_path / 'wps.xlsx'
    path.write_bytes(raw)

    assert count_spreadsheet_rows(str(path), 1000) == (5, False)
    assert import_engine.count_rows_xlsx(str(path), 1000) == (5, False)
    headers, rows = import_engine.read_xlsx(str(path))
    assert headers[:2] == ['姓名', '身份证号'] and len(rows) == 5

    wb = _load_openpyxl_safe(raw, read_only=False, data_only=True)       # 非只读：原本在加载那一刻就抛
    try:
        assert wb['人员档案2026'].max_row == 6
    finally:
        wb.close()
    wb = _load_openpyxl_safe(str(path), read_only=True, data_only=True)  # 路径入参
    wb.close()

    from utils.kv_sheet_extractor import extract_kv_sheet
    kv = _make_xlsx_bytes({'活动': [['活动主题', '测试活动'], ['参与人数', 20], ['备注', 'x']]},
                          inject_wps_autofilter=True)
    assert extract_kv_sheet(kv, 'a.xlsx', domain='civilization')['fields']['活动主题'] == '测试活动'

    from utils.softtable_v2_parser import parse_workbook_v2
    with open(path, 'rb') as fh:
        assert parse_workbook_v2('wps.xlsx', fh)      # 非只读双视图加载不抛（结构契约由 132/178 钉）


def test_03_strip_autofilter_is_lossless_and_corrupt_files_keep_their_error():
    """剥筛选器不动单元格数据/公式；合法 autoFilter 原样放行；损坏文件仍抛 openpyxl 自己的异常。"""
    from utils.spreadsheet_reader import _strip_xlsx_autofilter, _load_openpyxl_safe, read_spreadsheet_table
    src = _make_xlsx_bytes({'S1': [['姓名', '数量', '公式'], ['甲', 2, '=B2*3'], ['乙', 5, '=B3*3']]},
                           plain_autofilter=True)
    with zipfile.ZipFile(io.BytesIO(src)) as zf:
        names = zf.namelist()
        assert b'<autoFilter' in zf.read('xl/worksheets/sheet1.xml')
    cleaned = _strip_xlsx_autofilter(src)
    with zipfile.ZipFile(io.BytesIO(cleaned)) as zf:
        assert zf.namelist() == names and b'<autoFilter' not in zf.read('xl/worksheets/sheet1.xml')
    a = openpyxl.load_workbook(io.BytesIO(src))
    b = openpyxl.load_workbook(io.BytesIO(cleaned))
    assert [[c.value for c in row] for row in a.active.iter_rows()] == \
           [[c.value for c in row] for row in b.active.iter_rows()]
    assert read_spreadsheet_table('x.xlsx', io.BytesIO(src))[0] == ['姓名', '数量', '公式']

    # 合法 autoFilter 不触发重写（返回的就是原字节）
    import utils.spreadsheet_reader as sr
    assert sr._load_openpyxl_safe_ex(src)[0].sheetnames == ['S1']

    # 非 zip：交给 openpyxl 抛它自己的异常类型，不被预扫吞掉或改写
    with pytest.raises(Exception) as ei:
        _load_openpyxl_safe(b'not-a-zip-at-all')
    assert 'wildcard' not in str(ei.value)
    bad = b'PK\x03\x04' + b'\x00' * 40
    with pytest.raises(Exception):
        _load_openpyxl_safe(bad)


def test_04_filter_scan_survives_chunk_boundaries(monkeypatch):
    """预扫的分块接缝：把块调到 64 字节强制每个标签都跨块，行数/隐藏数/筛选值仍与默认块一致。"""
    import utils.spreadsheet_reader as sr
    raw = _make_xlsx_bytes({'S': ROSTER}, inject_wps_autofilter=True, hidden_rows=(3, 5))
    full = sr._scan_xlsx_filters(raw)
    monkeypatch.setattr(sr, '_SCAN_CHUNK', 64)
    tiny = sr._scan_xlsx_filters(raw)
    assert tiny == full
    info = next(iter(full.values()))
    assert info == {'custom': True, 'values': ['石垭社区居委会'], 'rows': 6, 'hidden': 2}

    # 手工隐藏行（无筛选器）也要提示；表对象/透视表部件里的文本筛选器同样剥除
    manual = sr._scan_xlsx_filters(_make_xlsx_bytes({'S': ROSTER}, hidden_rows=(2,)))
    assert next(iter(manual.values())) == {'custom': False, 'values': [], 'rows': 6, 'hidden': 1}

    # 「表内共 N 行」只数有内容的行：格式空行、隐藏的空行都不计，比分块还长的隐藏数据行要计（且只计一次）
    padded = sr._scan_xlsx_filters(_with_blank_rows(raw))
    pinfo = padded['xl/worksheets/sheet1.xml']
    assert pinfo == {'custom': True, 'values': ['石垭社区居委会'], 'rows': 7, 'hidden': 3}
    monkeypatch.setattr(sr, '_SCAN_CHUNK', 64)
    assert sr._scan_xlsx_filters(_with_blank_rows(raw))['xl/worksheets/sheet1.xml'] == pinfo
    assert sr._filter_note(pinfo) == ('⚠ 源表带筛选条件：表内共 7 行，其中 3 行被筛掉隐藏（可见仅 4 行）；'
                                      '已自动跳过 3 行隐藏数据，仅导入可见的 4 行')
    assert sr._filter_note(next(iter(manual.values()))) == ('⚠ 源表存在隐藏行：表内共 6 行，其中 1 行处于隐藏状态（可见仅 5 行）；'
                                                            '已自动跳过 1 行隐藏数据，仅导入可见的 5 行')
    assert sr._filter_note({'custom': False, 'values': [], 'rows': 6, 'hidden': 0}) == ''
    # 只有筛选器、没有隐藏行（筛选没筛掉任何行）→ 不提示
    assert sr._filter_note({'custom': True, 'values': ['x'], 'rows': 6, 'hidden': 0}) == ''
    # 表对象部件里的文本筛选器同样被预扫识别并剥除（表对象预扫范围 xl/tables/）
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(_make_xlsx_bytes({'S': ROSTER})), 'r') as zin, \
            zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            zout.writestr(item, zin.read(item.filename))
        zout.writestr('xl/tables/table1.xml',
                      b'<table xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" id="1" name="T1" '
                      b'ref="A1:D6">' + WPS_FILTER_BLOCK + b'</table>')
    packed = buf.getvalue()
    assert sr._scan_xlsx_filters(packed)['xl/tables/table1.xml']['custom'] is True
    with zipfile.ZipFile(io.BytesIO(sr._strip_xlsx_autofilter(packed))) as zf:
        assert b'customFilter' not in zf.read('xl/tables/table1.xml')
        assert zf.read('xl/tables/table1.xml').startswith(b'<table ')     # 表定义本体保留


def test_05_filter_note_reaches_import_receipts(ctx):
    """导入回执带隐藏行提示（data.notes + msg），且明确「被隐藏的行同样入库」。"""
    app, c = ctx
    raw = _make_xlsx_bytes({'人员档案2026': ROSTER}, inject_wps_autofilter=True, hidden_rows=(3, 5))
    from models import db, Disabled, Veteran, Youshu
    with app.app_context():
        for url, model in (('/disabled/api/import', Disabled), ('/veteran/api/import', Veteran),
                           ('/youshu/api/import', Youshu)):
            resp = _post_file(c, url, raw)
            body = resp.get_json()
            assert resp.status_code == 200, (url, body)
            assert body['success'] is True, (url, body)
            assert body['data']['notes'] and '其中 2 行被筛掉隐藏' in body['data']['notes'][0]
            assert '已自动跳过 2 行隐藏数据' in body['msg']
            assert '石垭社区居委会' not in body['msg']        # 筛选值不进回执（回执会经 log_operation 明文入库）
            assert db.session.query(model).count() == 3, model      # 212：默认跳过 2 行隐藏行，仅 3 条可见行入库
            db.session.query(model).delete()
            db.session.commit()

    # 低保多 Sheet：按表名给提示
    dib_raw = _make_xlsx_bytes({'人员档案2025': [['成员姓名', '身份证号', '保障人口数', '保障金额'], ['低甲', '511324199001010011', 2, 600]],
                                '人员档案2026': [['成员姓名', '身份证号', '保障人口数', '保障金额'], ['低乙', '511324199001010022', 1, 300]]},
                               inject_wps_autofilter=True, hidden_rows=(2,))
    resp = _post_file(c, '/dibao/api/import', dib_raw)
    body = resp.get_json()
    assert body['success'] is True and '新增1条' in body['msg']
    assert '[人员档案2025] ⚠ 源表带筛选条件' in body['msg'] and '人员档案2026' not in body['msg'].split('⚠')[1]


# ══════════════════════════════ #11 多级表头 ══════════════════════════════

def _xlsx(rows):
    return io.BytesIO(_make_xlsx_bytes({'数据表': rows}))


def test_06_header_group_rows_and_two_level_header():
    import utils.spreadsheet_reader as sr
    from utils.spreadsheet_reader import read_spreadsheet_table

    # 真实退役建档形态：R1 = 大标题 + 合并区逐格重复的「一、基本信息」（13 格 / 10 非空），R2 = 带星号叶子表头
    veteran = [
        ['日兴镇退役军人/军属基本信息', '一、基本信息', '一、基本信息', '一、基本信息', '一、基本信息', '一、基本信息',
         '一、基本信息', '一、基本信息', None, None, '一、基本信息', None, '一、基本信息'],
        ['序号', '*姓名', '*性别', '*民族', '*出生日期', '*政治面貌', '*身份证号', '*联系电话', '工作情况', '身份类别',
         '*户籍地', '村居', '*户籍地详细地址'],
        [6, '聂测试', '男', '汉族', '1952-11-03', '中共党员', '512927195211030011', '13696230000', '务农', '回乡生产生活退役义务兵',
         '四川省南充市仪陇县日兴镇', '白塔九湾村村委会', '九湾村二组20号'],
    ]
    headers, rows = read_spreadsheet_table('veteran.xlsx', _xlsx(veteran))
    assert headers[:3] == ['序号', '*姓名', '*性别'] and len(rows) == 1 and rows[0][1] == '聂测试'

    # 补丁原形态：R1 单格大标题 + R2 3 格分组行 + R3 真表头；显式 header_row 覆盖同样生效
    grouped = [
        ['日兴镇退役军人/军属基本信息'],
        ['基本信息', None, None, '服役信息', None, None, '联系方式'],
        ['序号', '姓名', '身份证号码', '性别', '民族', '出生年月', '退役类别', '身份类别', '联系电话'],
        [1, '张退役', '511324198001011234', '男', '汉族', '1980-01', '退役士兵', '自主就业', '13800138000'],
    ]
    headers, rows = read_spreadsheet_table('veteran.xlsx', _xlsx(grouped))
    assert '姓名' in headers and '身份证号码' in headers
    assert len(rows) == 1 and rows[0][1] == '张退役'
    h2, r2 = read_spreadsheet_table('veteran.xlsx', _xlsx(grouped), header_row=3)
    assert h2 == headers and len(r2) == 1

    # 真实留守儿童花名册形态：两级合并表头 → 「父_子」复合列名（与 164 引擎 ext 字段键同口径），R2 不再当数据
    leftbehind = [
        ['姓名', '身份证', '性别', '户籍地址', '居住地址', '父亲', '父亲', '父亲', '父亲', '父亲',
         '母亲', '母亲', '母亲', '母亲', '母亲', '母亲', '监护人', '监护人', '监护人', '监护人', '监护人'],
        ['姓名', '身份证', '性别', '户籍地址', '居住地址', '姓名', '现状况', '身份证件号', '联系方式', '户籍地地址',
         '姓名', '现状况', '身份证件类型', '身份证件号', '联系方式', '户籍地地址', '姓名', '身份证件号', '性别', '联系电话', '与儿童关系'],
        ['熊测试', '511324201510010011', '男', '日兴镇', '日兴镇', '熊大', '正常', '511324198806010011', '18282036323', None,
         None, None, None, None, None, '正常', None, None, None, None],
    ]
    headers, rows = read_spreadsheet_table('lb.xlsx', _xlsx(leftbehind))
    assert headers == ['姓名', '身份证', '性别', '户籍地址', '居住地址', '父亲_姓名', '父亲_现状况', '父亲_身份证件号',
                       '父亲_联系方式', '父亲_户籍地地址', '母亲_姓名', '母亲_现状况', '母亲_身份证件类型', '母亲_身份证件号',
                       '母亲_联系方式', '母亲_户籍地地址', '监护人_姓名', '监护人_身份证件号', '监护人_性别',
                       '监护人_联系电话', '监护人_与儿童关系']
    assert len(rows) == 1 and rows[0][0] == '熊测试'
    multi = sr.read_spreadsheet_table_multi('lb.xlsx', _xlsx(leftbehind))
    assert multi['headers'][:6] == headers[:6] and len(multi['rows']) == 1
    from routes.dibao import _extract_dibao_sheets
    assert _extract_dibao_sheets('lb.xlsx', _make_xlsx_bytes({'S': leftbehind}))[0][1][5] == '父亲_姓名'


def test_07_header_rules_do_not_misfire():
    """不误伤：妇联换届统计表形态（R1 混合行、R2 同列为空）、普通表头后首行缺值、重复表头行、KV 竖表。"""
    from utils.spreadsheet_reader import read_spreadsheet_table

    # 妇联换届统计表：R1 = 纵向合并的叶子列名 + 分组名（合并区留空），R2 前 3 列为空 → R1 仍是表头（与 master 一致）
    women = [
        ['乡镇（街道）名称', '村（社区）名称', '村（社区）委员会主任是否为女', '村（社区）委员会委员', '',
         '村（社区）妇联班子人员情况', '', '', ''],
        [None, None, None, '总人数', '女性人数', '姓名', '年龄', '政治面貌', '联系电话'],
        ['日兴镇', '石垭社区', '否', '7', '4', '刘测试', '47', '党员', '18783928223'],
    ]
    headers, rows = read_spreadsheet_table('w.xlsx', _xlsx(women))
    assert headers[:3] == ['乡镇（街道）名称', '村（社区）名称', '村（社区）委员会主任是否为女']
    assert len(rows) == 1   # 212：两级合并表头自动合成，子表头不再混入数据行

    # 普通表头后的首行数据缺值（身份证/电话为空）→ 绝不被当成两级表头
    sparse = [['村', '组', '姓名', '身份证号', '电话', '备注'],
              ['石垭社区', '一组', '张三', None, None, None],
              ['石垭社区', '二组', '李四', '511324199001010011', '13800138000', None]]
    headers, rows = read_spreadsheet_table('s.xlsx', _xlsx(sparse))
    assert headers == ['村', '组', '姓名', '身份证号', '电话', '备注'] and len(rows) == 2

    # 首行数据全是短文本（无数字）也不触发
    textual = [['类别', '名称', '状态', '备注'], ['低保', '张三', '在保', '无'], ['特困', '李四', '在保', '无']]
    assert len(read_spreadsheet_table('t.xlsx', _xlsx(textual))[1]) == 2

    # 重复的表头行（分页打印）与完全同名的两行不合并
    dup = [['姓名', '身份证', '性别'], ['姓名', '身份证', '性别'], ['张三', '511324199001010011', '男']]
    headers, rows = read_spreadsheet_table('d.xlsx', _xlsx(dup))
    assert headers == ['姓名', '身份证', '性别'] and len(rows) == 2

    # KV 竖表 / 极简 1~2 列表不受影响
    kv = [['姓名', '张三', '性别', '男'], ['身份证号', '511324199001010011', '电话', '13800138000']]
    assert read_spreadsheet_table('k.xlsx', _xlsx(kv))[0] == kv[0]
    two = [['项目', '金额'], ['甲', 1], ['乙', 2]]
    assert read_spreadsheet_table('2.xlsx', _xlsx(two))[0] == ['项目', '金额']

    # 宽分组行规则的边界：上一行无特征词、下一行含 ≥2 特征词且不更窄 → 跳过上一行
    # （真实台账的数据行不会恰好是「姓名/身份证号/性别」这几个词，按分组行处理）
    narrow = [['甲', '乙', '丙'], ['姓名', '身份证号', '性别'], ['张三', '511324199001010011', '男']]
    assert read_spreadsheet_table('n.xlsx', _xlsx(narrow))[0] == ['姓名', '身份证号', '性别']


# ══════════════════════════════ 锁定态导入入口集中守卫 ══════════════════════════════

def test_08_locked_import_endpoints_all_return_423(ctx, monkeypatch):
    """行为型守卫：锁定态下每个受管导入入口（不管带不带文件、参数对不对）一律 423 + 解锁指引。

    豁免表不得有失效项；豁免入口不得被拦；未登录仍走 401；解锁态零影响。
    """
    app, c = ctx
    from utils.decorators import crypto_import_guard_applies, CRYPTO_IMPORT_EXEMPT
    rules = sorted({r.rule for r in app.url_map.iter_rules()
                    if 'POST' in r.methods and ('import' in r.rule or 'upload' in r.rule)})
    assert len(rules) > 60
    assert not [k for k in CRYPTO_IMPORT_EXEMPT if k not in rules], 'CRYPTO_IMPORT_EXEMPT 有失效项'

    _lock(monkeypatch)
    guarded = [r for r in rules if crypto_import_guard_applies(r)]
    # 185A 补丁逐端点护住的 6 个入口在受管清单内
    for must in ('/resident/api/import', '/import/upload', '/import/<batch_id>/execute',
                 '/disabled/api/import', '/veteran/api/import', '/care/api/target/import', '/shop/api/import'):
        assert must in guarded
    # 软表上传两步只解析不落库：按 132 既有契约放行（锁定态由建批步骤返回 400 可读错误）
    assert '/dynatable/api/upload' not in guarded and '/dynatable/api/upload-v2' not in guarded
    assert '/dynatable/api/import-execute' in guarded
    for rule in guarded:
        url = (rule.replace('<batch_id>', 'x').replace('<code>', 'x')
               .replace('<int:rid>', '1').replace('<folder_id>', '1'))
        resp = c.post(url, data={}, content_type='multipart/form-data')
        body = resp.get_json(silent=True) or {}
        assert resp.status_code == 423, (rule, resp.status_code)
        assert body.get('code') == 'CRYPTO_LOCKED' and body.get('success') is False
        assert body.get('unlock_url') == '/auth/unlock' and '/auth/unlock' in body.get('msg', '')

    # 豁免入口不被守卫拦（状态码由各自逻辑决定，唯独不是 423）
    for rule in rules:
        if rule in guarded:
            continue
        url = (rule.replace('<batch_id>', 'x').replace('<code>', 'x')
               .replace('<int:rid>', '1').replace('<folder_id>', '1'))
        resp = c.post(url, data={}, content_type='multipart/form-data')
        assert resp.status_code != 423, rule

    # 未登录：交给登录钩子，不是 423
    anon = app.test_client()
    assert anon.post('/dibao/api/import', data={}).status_code != 423


def test_09_locked_domain_batch_and_direct_imports_write_nothing(ctx, monkeypatch):
    """锁定态不再空跑：域批量引擎 8 个域与直导入口 423 即止，业务表零写入。

    修复前（隔离实例锁定态实测）：回「已提交后台分批导入」后整批失败，并把无证件号的残缺行写进
    低保 228 / 残疾 79 / 关爱 43 / 特困 752 行；垃圾桶等 7 个直导入口 500。
    """
    app, c = ctx
    _lock(monkeypatch)
    from models import db
    sample = _make_xlsx_bytes({'S': [['姓名', '身份证号', '保障人口数', '保障金额', '儿童类型', '性别'],
                                     ['锁定测试', '511324199001010011', 2, 600, '困境', '男']]})

    def _counts():
        out = {}
        with app.app_context():
            names = [r[0] for r in db.session.execute(db.text(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"))]
            for t in names:
                out[t] = db.session.execute(db.text('SELECT COUNT(*) FROM "%s"' % t)).scalar()
        return out

    before = _counts()
    for url in ('/dibao/api/import-upload', '/dibao/api/import', '/disabled/api/import-upload',
                '/disabled/api/import', '/care/special/api/import-upload', '/care/child/api/import-upload',
                '/care/target/api/import-upload', '/medical-insurance/api/import-upload',
                '/pension/api/import-upload', '/welfare/api/import-upload', '/sanitation/api/bins/import',
                '/sanitation/api/cleaners/import', '/safety/api/emergency/duty/import',
                '/safety/api/emergency/teams/import', '/party/api/import', '/party/development/api/import',
                '/pension/retired/api/import', '/organization/api/import-roster', '/organization/api/import-militia',
                '/civilization/api/teams/import', '/elder-subsidy/api/import', '/youshu/api/import', '/welfare/api/import'):
        resp = _post_file(c, url, sample)
        assert resp.status_code == 423, (url, resp.status_code, resp.get_data(as_text=True)[:200])
    # 批次执行（JSON 体）同样 423
    resp = c.post('/dibao/api/import-execute', json={'token': 'deadbeef', 'mode': 'append'})
    assert resp.status_code == 423
    assert _counts() == before      # 全库逐表行数不变：没有残缺行、没有批次、没有失败记录


def test_10_locked_guard_yields_to_auth_and_permission(ctx, monkeypatch):
    """守卫排在权限钩子之后：未登录 401；无导入权限的业务角色 403（不泄露锁定状态）。"""
    app, _c = ctx
    _lock(monkeypatch)
    from models import db, Role, User
    assert app.test_client().post('/dibao/api/import', data={}).status_code in (401, 302)
    with app.app_context():
        role = Role(name='t185_noparty', permissions=json.dumps({'schema_version': 3}))
        db.session.add(role)
        db.session.flush()
        user = User(username='t185_limited', password_hash='x', role_id=role.id, is_active=True)
        db.session.add(user)
        db.session.commit()
        uid = user.id
    limited = app.test_client()
    with limited.session_transaction() as sess:
        sess['user_id'] = uid
        sess['username'] = 't185_limited'
    resp = limited.post('/party/api/import', data={'file': (io.BytesIO(b'x'), 'a.xlsx')},
                        content_type='multipart/form-data')
    assert resp.status_code == 403, resp.status_code


def test_11_unlocked_state_is_untouched(ctx):
    """解锁态守卫零影响：导入照常落库。"""
    app, c = ctx
    raw = _make_xlsx_bytes({'S': [['姓名', '身份证号', '儿童类型', '性别', '困难原因'],
                                  ['解锁测试', '511324201001010011', '困境', '女', '家庭困难']]})
    resp = _post_file(c, '/care/api/target/import', raw, category='dilemma')
    assert resp.status_code == 200 and resp.get_json()['success'] is True
    from models import CareTarget
    with app.app_context():
        rec = CareTarget.query.filter_by(name='解锁测试').first()
        assert rec is not None and rec.target_type == '儿童' and rec.child_type == '困境'


# ══════════════════════════════ 185A 补丁原有契约 ══════════════════════════════

def test_12_disabled_multisheet_probe_and_selective_import(ctx):
    """残疾导入支持多 Sheet 枚举，并按 sheet_name 精准单页导入，绝不混入第一个全县 Sheet。"""
    app, c = ctx
    raw = _make_xlsx_bytes({
        'Sheet1': [['姓名', '身份证号', '残疾类别', '残疾等级'],
                   ['全县误导甲', '511324199001010991', '肢体', '二级'],
                   ['全县误导乙', '511324199001010992', '视力', '一级']],
        '石垭社区': [['姓名', '身份证号', '残疾类别', '残疾等级'],
                     ['石垭残疾测试人', '511324199001010881', '肢体', '三级']],
    })
    r_sheets = _post_file(c, '/disabled/api/import/sheets', raw)
    assert r_sheets.status_code == 200
    names = [s['name'] for s in r_sheets.get_json()['data']['sheets']]
    assert names == ['Sheet1', '石垭社区']

    r_imp = _post_file(c, '/disabled/api/import', raw, sheet_name='石垭社区', mode='append')
    body = r_imp.get_json()
    assert r_imp.status_code == 200 and body['success'] is True
    assert body['data']['imported'] + body['data']['skipped'] == 1
    from models import Disabled
    with app.app_context():
        assert Disabled.query.filter_by(name='全县误导甲').first() is None
        assert Disabled.query.filter_by(name='石垭残疾测试人').first() is not None


def test_13_care_target_import_category_and_no_silent_elder(ctx):
    """关爱对象导入：显式 category / 表头特征优先；认不出直接 400；非政策性儿童类型拒行不入库。"""
    app, c = ctx
    from models import CareTarget

    def one_sheet(headers, row):
        return _make_xlsx_bytes({'Sheet1': [headers, row]})

    # A：拼音文件名 + 显式 category=migrant → 流动儿童
    r1 = _post_file(c, '/care/api/target/import',
                    one_sheet(['姓名', '身份证号', '居住登记'], ['测试流动娃A', '511324201501010111', '已登记']),
                    filename='liudong.xlsx', category='migrant')
    assert r1.status_code == 200 and r1.get_json()['success'] is True
    with app.app_context():
        ct = CareTarget.query.filter_by(name='测试流动娃A').first()
        assert ct.target_type == '儿童' and ct.child_type == '流动'

    # B：无 category + 无特征表头 + 拼音文件名 → 400 拒收，绝不静默归老人
    r2 = _post_file(c, '/care/api/target/import',
                    one_sheet(['姓名', '身份证号', '联系电话'], ['未知对象甲', '511324201001010122', '13900000000']),
                    filename='unknown_list.xlsx')
    assert r2.status_code == 400 and r2.get_json()['success'] is False
    with app.app_context():
        assert CareTarget.query.filter_by(name='未知对象甲').first() is None

    # C：真实困境儿童花名册表头（儿童主任走访列）+ 拼音文件名 → 表头嗅探落困境
    r3 = _post_file(c, '/care/api/target/import',
                    one_sheet(['序号', '姓名', '性别', '身份证号码', '儿童类别', '儿童主任走访', '户籍地址'],
                              [1, '困境娃C', '女', '511324201601010133', '其他低保儿童', '是', '石垭']),
                    filename='kunming_mingdan.xlsx')
    assert r3.status_code == 200, r3.get_data(as_text=True)
    with app.app_context():
        ct = CareTarget.query.filter_by(name='困境娃C').first()
        assert ct.target_type == '儿童' and ct.child_type == '困境'

    # D：「儿童类型」是非政策性子类型且无任何分类线索 → 明确拒行（首轮生产实测 43 条因此全部不可见）
    r4 = _post_file(c, '/care/api/target/import',
                    one_sheet(['姓名', '身份证号', '儿童类型'], ['子类型娃D', '511324201701010144', '其他低保儿童']),
                    filename='mingdan.xlsx')
    body4 = r4.get_json()
    assert body4['success'] is False and '不在政策性入册类型' in body4['msg']
    with app.app_context():
        assert CareTarget.query.filter_by(name='子类型娃D').first() is None

    # E：真实留守儿童花名册两级表头（父亲_户籍地地址 等）+ 拼音文件名 → 留守；监护人取复合列
    lb = _make_xlsx_bytes({'S': [
        ['姓名', '身份证', '性别', '户籍地址', '居住地址', '父亲', '父亲', '父亲', '父亲', '父亲', '监护人', '监护人'],
        ['姓名', '身份证', '性别', '户籍地址', '居住地址', '姓名', '现状况', '身份证件号', '户籍地地址', '联系方式', '姓名', '与儿童关系'],
        ['留守娃E', '511324201801010155', '女', '日兴镇', '日兴镇', '留父', '正常', '511324198506010011', '日兴镇', '13800138000', '留奶', '祖母'],
    ]})
    r5 = _post_file(c, '/care/api/target/import', lb, filename='ertong_huamingce.xlsx')
    assert r5.status_code == 200 and r5.get_json()['success'] is True, r5.get_data(as_text=True)
    with app.app_context():
        ct = CareTarget.query.filter_by(name='留守娃E').first()
        assert ct.target_type == '儿童' and ct.child_type == '留守' and ct.guardian == '留奶'
        assert CareTarget.query.filter_by(name='姓名').first() is None     # 子表头行不再被当数据


def test_14_notice_import_no_silent_dibao_fallback(ctx):
    """公示上传 columns=[] 时按 notice_type 取标准列；缺 notice_type 400 拒收，不再兜底 dibao。"""
    app, c = ctx
    raw_elderly = _make_xlsx_bytes({'Sheet1': [['组别', '户主姓名', '补助金额（元）'], ['一组', '高龄张三', 100]]})
    r_ok = _post_file(c, '/notice/api/record/import', raw_elderly, columns='[]', notice_type='elderly')
    assert r_ok.status_code == 200
    body_ok = r_ok.get_json()
    assert body_ok['success'] is True and not body_ok['data'].get('unmatched')
    assert len(body_ok['data']['rows']) == 1
    r_bad = _post_file(c, '/notice/api/record/import', raw_elderly, columns='[]')
    assert r_bad.status_code == 400 and r_bad.get_json()['success'] is False


def test_15_shop_alias_and_empty_name_fallback(ctx):
    """shop 支持「个体经营户名称」别名，空店名自动用户主姓名兜底不拒行。"""
    app, c = ctx
    raw_shop = _make_xlsx_bytes({'Sheet1': [
        ['个体经营户名称', '户主姓名', '联系电话'],
        ['日兴百货185', '王老板', '13800138001'],
        ['', '李无名小店兜底185', '13800138002'],
    ]})
    r = _post_file(c, '/shop/api/import', raw_shop, mode='append')
    body = r.get_json()
    assert r.status_code == 200 and body['success'] is True and '兜底' in body['msg']
    from models import Shop
    with app.app_context():
        assert Shop.query.filter_by(name='日兴百货185').first() is not None
        assert Shop.query.filter_by(name='李无名小店兜底185').first() is not None


# ══════════════════════════════ 源码守卫 ══════════════════════════════

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _app_py_files():
    out = [os.path.join(APP_ROOT, 'app.py')]
    for sub in ('routes', 'utils', 'models'):
        for dp, _dn, fn in os.walk(os.path.join(APP_ROOT, sub)):
            out += [os.path.join(dp, f) for f in fn if f.endswith('.py')]
    return out


def test_16_no_direct_openpyxl_load_outside_safe_loader():
    """应用代码不得直接 openpyxl.load_workbook：上传解析一律经 _load_openpyxl_safe（兼容 WPS 文本筛选器）。"""
    offenders = []
    for path in _app_py_files():
        with open(path, encoding='utf-8') as fh:
            for no, line in enumerate(fh, 1):
                if 'load_workbook(' in line and not line.lstrip().startswith('#'):
                    offenders.append('%s:%d' % (os.path.relpath(path, APP_ROOT), no))
    safe_loader = 'utils%sspreadsheet_reader.py' % os.sep
    assert [o.split(':')[0] for o in offenders] == [safe_loader, safe_loader], offenders   # 仅安全加载器自身两处


def test_17_frontend_contract():
    """前端契约：423 解锁指引不被吞；回执 <br> 正常换行；回执不被当 HTML 执行；补丁的前端接线在位。"""
    def read(rel):
        with open(os.path.join(APP_ROOT, rel), encoding='utf-8') as fh:
            return fh.read().replace('\r\n', '\n')

    app_js = read('static/js/app.js')
    assert "xhr.responseJSON.code === 'CRYPTO_LOCKED'" in app_js
    assert "esc(r.msg).replace(/&lt;br&gt;/g, '<br>')" in app_js
    assert "var emsg = (xhr && xhr.responseJSON && xhr.responseJSON.msg) ? xhr.responseJSON.msg : '导入失败';" in app_js

    veteran = read('static/js/pages/veteran_list.js')
    assert ".split(/<br\\s*\\/?>/i)" in veteran                    # 逐行转义，不再整段 .html(r.msg)
    assert "+ (r.msg || '导入存在失败行" not in veteran
    assert "(r.data && r.data.notes) || []" in veteran              # 有提示时弹窗停留
    assert 'id="veteranImpResult"' in read('templates/veteran/list.html')

    care = read('static/js/pages/care_target_list.js')
    assert "fd.append('category', curCat)" in care and "replace(/&lt;br&gt;/g,'<br>')" in care

    disabled = read('static/js/pages/disabled_list.js')
    assert "url: '/disabled/api/import/sheets'" in disabled and "extra.sheet_name = sheetName" in disabled
    assert 'id="disabledSheetSelect"' in read('templates/disabled/list.html')

    notice = read('static/js/pages/notice_list.js')
    assert "JSON.stringify(data.columns || [])" in notice and "fd.append('notice_type'" in notice

    anchor = read('static/js/components/softtable_anchor_bar.js')
    assert "document.readyState === 'loading'" in anchor and 'function boot()' in anchor
