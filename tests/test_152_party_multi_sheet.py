# -*- coding: utf-8 -*-
"""tests/test_152_party_multi_sheet.py — 党员管理多 Sheet 花名册合并导入验收。

覆盖：
1. read_spreadsheet_table_multi：同构多 sheet 合并 + 不同构跳过回执 + 无表头脏表跳过
   + 单表文件（xls/csv/单 sheet xlsx）行为等价 read_spreadsheet_table；
2. party api_import 多 sheet 合并导入 + 跨 sheet 身份证去重（append=skip）；
3. 152 真实表头映射缺口：「所在党小组」→ branch、「入党时间」→ join_date、「现居住址」←家庭地址；
4. 回执 msg 报告已合并/跳过名单。
"""
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _make_app(tmp_path, monkeypatch):
    import config
    db_path = str(tmp_path / 'shucun.db')
    for key, value in {
        'SHUCUN_DB_PATH': db_path,
        'SHUCUN_TEMP_DIR': str(tmp_path / 'temp'),
        'SHUCUN_UPLOAD_DIR': str(tmp_path / 'uploads'),
        'SHUCUN_BACKUP_DIR': str(tmp_path / 'backups'),
        'SHUCUN_DATA_DIR': str(tmp_path / 'data'),
        'SHUCUN_LOG_DIR': str(tmp_path / 'logs'),
        'SHUCUN_LICENSE_FILE': str(tmp_path / 'license.key'),
        'SHUCUN_LAN_AUTHORIZED': '1',
        'SHUCUN_DISABLE_PERIODIC': '1',
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(config, 'DB_PATH', db_path)
    monkeypatch.setattr(config, 'TEMP_DIR', str(tmp_path / 'temp'))
    monkeypatch.setattr(config, 'UPLOAD_DIR', str(tmp_path / 'uploads'))
    monkeypatch.setattr(config, 'BACKUP_DIR', str(tmp_path / 'backups'))
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path / 'data'))
    monkeypatch.setattr(config.Config, 'SQLALCHEMY_DATABASE_URI',
                        'sqlite:///%s?check_same_thread=False' % db_path)
    for sub in ('temp', 'uploads', 'backups', 'data', 'logs'):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)
    from models import db, User, Role
    from app import create_app
    application = create_app()
    with application.app_context():
        db.create_all()
        if not Role.query.first():
            db.session.add(Role(id=1, name='admin'))
            db.session.add(Role(id=2, name='user'))
        if not User.query.first():
            db.session.add(User(id=1, username='admin', password_hash='x', role_id=1))
        db.session.commit()
    application.config['TESTING'] = True
    from utils.crypto import generate_salt, key_holder
    key_holder.initialize('p152-test', salt=generate_salt())
    return application


def _client(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch)
    c = app.test_client()
    with c.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = 'admin'
    c.application = app
    return c


def _wb_bytes(sheets):
    """sheets: [(sheet名, headers, rows)]。"""
    import openpyxl
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for sn, headers, rows in sheets:
        ws = wb.create_sheet(title=sn)
        ws.append(headers)
        for r in rows:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


HEADERS = ['序号', '姓名', '性别', '民族', '家庭地址', '身份证号', '年龄', '学历',
           '入党时间', '转正时间', '联系电话', '所在党小组']


def test_multi_sheet_same_signature_merges(tmp_path):
    """同构多 sheet 合并 + 不同构跳过回执 + 无表头脏表跳过。"""
    from utils.spreadsheet_reader import read_spreadsheet_table_multi
    data = _wb_bytes([
        ('党委党员花名册162人', ['序号', '姓名', '性别'], [['1', '张三', '男']]),
        ('第一党支部53人', ['序号', '姓名', '性别'], [['2', '李四', '女']]),
        ('流动党员', ['序号', '流入地党组织名称', '流动原因'], [['1', '某社区', '务工']]),
        ('转出党员', [None, None], [['33', '刘琼', '女']]),
    ])
    out = read_spreadsheet_table_multi('demo.xlsx', data)
    assert out['headers'] == ['序号', '姓名', '性别']
    assert len(out['rows']) == 2
    assert out['merged_sheets'] == ['党委党员花名册162人', '第一党支部53人']
    skipped = {s['sheet']: s['reason'] for s in out['skipped_sheets']}
    assert '流动党员' in skipped and '不同构' in skipped['流动党员']
    assert '转出党员' in skipped


def test_multi_sheet_near_signature_aligned_merge(tmp_path):
    """152 真实场景：主册「所在支部」vs 支部册「所在党小组」一字差 + 大标题行 → Jaccard ≥0.7 判同构、列按表头名对齐。"""
    from utils.spreadsheet_reader import read_spreadsheet_table_multi
    data = _wb_bytes([
        ('党委党员花名册162人', ['2026年花名册'],
         [['序号', '姓名', '性别', '家庭地址', '身份证号', '联系电话', '所在支部'],
          ['1', '张三', '男', '地址一', '110101198001011237', '13800001111', '第一党支部']]),
        ('第一党支部53人', ['2025年第一党支部'],
         [['序号', '姓名', '性别', '家庭地址', '身份证号', '联系电话', '所在党小组'],
          ['2', '李四', '女', '地址二', '110101198102021231', '13800002222', '第一党支部']]),
        ('流动党员', ['流动党员信息台账'],
         [['序号', '乡镇', '流入地', '流动原因'],
          ['1', '日兴镇', '某社区', '务工']]),
    ])
    out = read_spreadsheet_table_multi('real.xlsx', data, domain='party')
    assert out['merged_sheets'] == ['党委党员花名册162人', '第一党支部53人']
    assert out['headers'][1] == '姓名' and '所在支部' in out['headers']
    assert '所在党小组' not in out['headers'], '合并后列序以首 sheet 为基准（对齐重排）'
    skipped = {s['sheet'] for s in out['skipped_sheets']}
    assert '流动党员' in skipped
    # 行对齐：李四行的「所在支部」列取自其「所在党小组」
    li = [r for r in out['rows'] if r[1] == '李四'][0]
    assert li[6] == '第一党支部'
    assert li[3] == '地址二' and li[5] == '13800002222'


def test_multi_sheet_single_file_equivalent(tmp_path):
    """单 sheet xlsx：行为与 read_spreadsheet_table 等价（含大标题行跳过）。"""
    from utils.spreadsheet_reader import read_spreadsheet_table_multi, read_spreadsheet_table
    data = _wb_bytes([
        ('党员花名册', ['2026年花名册'], [['序号', '姓名'], ['1', '张三']]),
    ])
    out = read_spreadsheet_table_multi('single.xlsx', data)
    h, r = read_spreadsheet_table('single.xlsx', data)
    assert out['headers'] == h
    assert [list(x) for x in out['rows']] == [list(x) for x in r]
    assert out['merged_sheets'] == ['党员花名册']


def test_party_multi_sheet_import_merge_and_dedupe(tmp_path, monkeypatch):
    """party 多 sheet 导入：合并入库 + 跨 sheet 身份证去重（append=skip）+ 回执名单。"""
    client = _client(tmp_path, monkeypatch)
    # 两个同构 sheet：sheet1 甲乙；sheet2 甲（重复，append 应跳过）+丙（新增）
    data = _wb_bytes([
        ('党委党员花名册162人', HEADERS, [
            ['1', '测试党员甲', '男', '汉族', '地址一', '110101198001011237', '45', '大专', '2000-07-01', '2001-07-01', '13800001111', '第一党支部'],
            ['2', '测试党员乙', '女', '汉族', '地址二', '110101198102021231', '44', '本科', '2003-07-01', '2004-07-01', '13800002222', '第二党支部'],
        ]),
        ('第一党支部53人', HEADERS, [
            ['1', '测试党员甲', '男', '汉族', '地址一', '110101198001011237', '45', '大专', '2000-07-01', '2001-07-01', '13800001111', '第一党支部'],
            ['2', '测试党员丙', '男', '汉族', '地址三', '110101198203031233', '43', '大专', '2005-07-01', '2006-07-01', '13800003333', '第一党支部'],
        ]),
        ('流动党员', ['序号', '流入地', '流动原因'], [['1', '某地', '务工']]),
    ])
    resp = client.post('/party/api/import', data={
        'mode': 'append', 'file': (io.BytesIO(data), 'party_multi.xlsx'),
    }, content_type='multipart/form-data').get_json()
    assert resp['success'] is True, resp
    # 甲乙丙三个不同的人新增；sheet2 甲与 sheet1 甲同证 → append 跳过
    assert '新增3条' in resp['msg'] and '跳过1条' in resp['msg']
    assert '已合并 sheet：党委党员花名册162人、第一党支部53人' in resp['msg']
    assert '流动党员' in resp['msg'] and '不同构' in resp['msg']

    with client.application.app_context():
        from models import PartyMember
        names = {p.name for p in PartyMember.query.all()}
        assert names == {'测试党员甲', '测试党员乙', '测试党员丙'}
        # 152 缺口：branch 由「所在党小组」列回退落值；join_date 由「入党时间」落值
        jia = PartyMember.query.filter_by(name='测试党员甲').first()
        assert jia.branch == '第一党支部'
        assert jia.join_date is not None and jia.join_date.strftime('%Y-%m-%d') == '2000-07-01'
        assert jia.confirm_date is not None and jia.confirm_date.strftime('%Y-%m-%d') == '2001-07-01'


def test_party_single_sheet_contract_unchanged(tmp_path, monkeypatch):
    """单 sheet 文件行为不变（080 列缺失兜底契约）。"""
    client = _client(tmp_path, monkeypatch)
    data = _wb_bytes([
        ('党员花名册', ['姓名', '身份证号', '性别', '手机号码'], [
            ['测试单表丁', '11010119900303123X', '男', '13800004444'],
        ]),
    ])
    resp = client.post('/party/api/import', data={
        'mode': 'append', 'file': (io.BytesIO(data), 'single.xlsx'),
    }, content_type='multipart/form-data').get_json()
    assert resp['success'] is True, resp
    assert '新增1条' in resp['msg']
