# -*- coding: utf-8 -*-
"""Patch 183 回归测试：Word 通用引擎 5 项专项隐患加固 + 纯 API 底座与各业务页原地工作台。"""
import io
import json
import os
from pathlib import Path

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from models import Role, User, db
from utils.crypto import generate_salt, key_holder
from utils.docx_form_engine import (
    WordFormStore,
    build_resident_autofill_dict,
    parse_docx_bytes,
)

ROOT = Path(__file__).resolve().parent.parent


def _make_form_docx_bytes():
    doc = Document()
    doc.add_paragraph('困难残疾人生活补贴申请审批表')
    tbl = doc.add_table(rows=3, cols=4)
    tbl.cell(0, 0).text = '姓名'
    tbl.cell(0, 1).text = ''
    tbl.cell(0, 2).text = '身份证号'
    tbl.cell(0, 3).text = ''
    tbl.cell(1, 0).text = '联系电话'
    tbl.cell(1, 1).text = ''
    tbl.cell(1, 2).text = '银行账号'
    tbl.cell(1, 3).text = ''
    tbl.cell(2, 0).text = '本人账户□ 他人账户□'
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_pure_doc_bytes():
    doc = Document()
    doc.add_paragraph('石垭社区2026年党建工作计划')
    doc.add_paragraph('一、坚持政治引领，全面推进基层党建规范化建设。')
    doc.add_paragraph('二、严格落实三会一课与主题党日制度。')
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _login_as(client, user):
    with client.session_transaction() as sess:
        sess['user_id'] = user.id
        sess['username'] = user.username
        sess['role_id'] = user.role_id


def test_cross_module_permission_template_id_and_rec_id_no_403(isolated_app_factory):
    """隐患 1：仅持 disabled 权限（无 notice 权限）的非管理员，按 template_id / rec_id 走完上传→保存→查记录→导出→删记录全链路不报 403。"""
    if not key_holder.is_initialized:
        key_holder.initialize('p183-test', salt=generate_salt())
    app = isolated_app_factory()
    with app.app_context():
        role_dis = Role(
            name='r183_disabled',
            description='仅残疾模块权限',
            permissions=json.dumps({f'disabled.{a}': True for a in ('view', 'add', 'edit', 'delete', 'export')}),
        )
        role_gov = Role(
            name='r183_gov',
            description='仅综治模块权限',
            permissions=json.dumps({f'mediation.{a}': True for a in ('view', 'add', 'edit', 'delete', 'export')}),
        )
        db.session.add_all([role_dis, role_gov])
        db.session.flush()
        u_dis = User(username='u183_dis', password_hash='x', role_id=role_dis.id, must_change_password=False)
        u_gov = User(username='u183_gov', password_hash='x', role_id=role_gov.id, must_change_password=False)
        db.session.add_all([u_dis, u_gov])
        db.session.commit()
        u_dis_id, u_gov_id = u_dis.id, u_gov.id

    c_dis = app.test_client()
    c_gov = app.test_client()
    with app.app_context():
        _login_as(c_dis, db.session.get(User, u_dis_id))
        _login_as(c_gov, db.session.get(User, u_gov_id))

    # 1. 上传至 disabled 模块
    r_up = c_dis.post('/word-form/api/template/upload', data={
        'file': (io.BytesIO(_make_form_docx_bytes()), '补贴审批表.docx'),
        'module_key': 'disabled',
        'category': '补贴申请',
    }, content_type='multipart/form-data')
    assert r_up.status_code == 200 and r_up.get_json()['success'] is True
    tpl_id = r_up.get_json()['data']['id']
    assert r_up.get_json()['data']['doc_kind'] == 'form'

    # 2. 不传 module_key，仅传 template_id 保存记录、查列表、导出、读单条、删单条 —— 均须 200
    r_save = c_dis.post('/word-form/api/record/save', json={
        'template_id': tpl_id,
        'title': '唐以国申请表',
        'values': {'t0_r0_c1': '唐以国', 't0_r0_c3': '511324195804101123', 't0_r1_c1': '15196723969'},
    })
    assert r_save.status_code == 200 and r_save.get_json()['success'] is True, r_save.get_data(as_text=True)
    rec_id = r_save.get_json()['data']['id']

    r_recs = c_dis.get(f'/word-form/api/records?template_id={tpl_id}')
    assert r_recs.status_code == 200 and len(r_recs.get_json()['data']) == 1

    r_rec = c_dis.get(f'/word-form/api/record/{rec_id}')
    assert r_rec.status_code == 200 and r_rec.get_json()['data']['values']['t0_r0_c3'] == '511324195804101123'

    r_exp = c_dis.post('/word-form/api/export-docx', json={
        'template_id': tpl_id,
        'values': {'t0_r0_c1': '唐以国'},
    })
    assert r_exp.status_code == 200

    # 3. 越权拦截：仅持综治权限的账号读取/导出/删除 disabled 模板与记录必须返回 403
    assert c_gov.get(f'/word-form/api/records?template_id={tpl_id}').status_code == 403
    assert c_gov.get(f'/word-form/api/record/{rec_id}').status_code == 403
    assert c_gov.post('/word-form/api/export-docx', json={'template_id': tpl_id}).status_code == 403
    assert c_gov.post(f'/word-form/api/record/{rec_id}/delete').status_code == 403

    # 4. 本模块删除记录成功
    assert c_dis.post(f'/word-form/api/record/{rec_id}/delete').status_code == 200


def test_r12_record_encryption_and_cascade_orphan_delete(tmp_path):
    """隐患 3 & 4：保存记录敏感字段 R12 加密落盘（磁盘零明文）、读取透明解密、删模板级联清理孤儿记录。"""
    if not key_holder.is_initialized:
        key_holder.initialize('p183-r12', salt=generate_salt())
    store = WordFormStore(str(tmp_path / 'wf'))
    tpl = store.create_template_from_docx(_make_form_docx_bytes(), '审批表.docx', module_key='disabled')
    rec = store.save_record(
        tpl['id'],
        '测试 R12',
        {
            't0_r0_c1': '唐以国',
            't0_r0_c3': '511324195804101123',
            't0_r1_c1': '15196723969',
            't0_r1_c3': '6228480012345678901',
        },
        operator='admin',
    )
    raw_disk = (tmp_path / 'wf' / 'records' / f"{rec['id']}.json").read_text(encoding='utf-8')
    assert '511324195804101123' not in raw_disk
    assert '15196723969' not in raw_disk
    assert '6228480012345678901' not in raw_disk
    assert 'r12enc:' in raw_disk

    loaded = store.get_record(rec['id'])
    assert loaded['values']['t0_r0_c3'] == '511324195804101123'
    assert loaded['values']['t0_r1_c1'] == '15196723969'
    assert loaded['values']['t0_r1_c3'] == '6228480012345678901'

    # 删模板时级联清理孤儿记录
    assert store.delete_template(tpl['id']) is True
    assert not (tmp_path / 'wf' / 'records' / f"{rec['id']}.json").exists()
    assert store.list_records(tpl['id']) == []


def test_default_api_templates_isolates_other_modules(isolated_app_factory):
    """隐患 4：报表审批默认拉取 /word-form/api/templates 时不混显党建/安全/残疾等其他模块模板。"""
    app = isolated_app_factory()
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = 'admin'
        sess['role_id'] = 1

    for mk, fn in (('party', '党建计划.docx'), ('disabled', '残疾审批.docx'), ('', '通用报表.docx')):
        r = client.post('/word-form/api/template/upload', data={
            'file': (io.BytesIO(_make_pure_doc_bytes()), fn),
            'module_key': mk,
        }, content_type='multipart/form-data')
        assert r.status_code == 200

    default_list = client.get('/word-form/api/templates').get_json()['data']
    assert [t['title'] for t in default_list] == ['通用报表']

    party_list = client.get('/word-form/api/templates?module_key=party').get_json()['data']
    assert [t['title'] for t in party_list] == ['党建计划']


def test_ooxml_sdt_doc_kind_and_multiphone_autofill():
    """隐患 5：纯文档 vs 可填报自动判定 + w:sdt 内容控件解包 + 多电话方案 A 拆主号。"""
    s_form = parse_docx_bytes(_make_form_docx_bytes(), filename='审批表.docx')
    s_doc = parse_docx_bytes(_make_pure_doc_bytes(), filename='工作计划.docx')
    assert s_form['doc_kind'] == 'form'
    assert s_doc['doc_kind'] == 'document'

    # 构造含 w:sdt 内容控件的 .docx
    doc = Document()
    sdt = OxmlElement('w:sdt')
    sdt_c = OxmlElement('w:sdtContent')
    p = OxmlElement('w:p')
    r = OxmlElement('w:r')
    t = OxmlElement('w:t')
    t.text = '内容控件内正文段落'
    r.append(t)
    p.append(r)
    sdt_c.append(p)
    sdt.append(sdt_c)
    doc.element.body.insert(0, sdt)
    buf = io.BytesIO()
    doc.save(buf)
    parsed_sdt = parse_docx_bytes(buf.getvalue(), filename='sdt.docx')
    assert any('内容控件内正文段落' in (b.get('text') or '') for b in parsed_sdt['blocks'])

    # 多电话方案 A：自动拆取主号
    if not key_holder.is_initialized:
        key_holder.initialize('p183-phone', salt=generate_salt())

    class _FakeRes:
        name = '唐以国'
        gender = '男'
        birth_date = None
        address = '石垭社区1组'
        village_group = '1组'
        nation = '汉'
        marital_status = ''
        bank_name = ''
        id_card_enc = key_holder.encrypt('511324195804101123')
        phone_enc = key_holder.encrypt('15196723969 / 18383297096 / 18483231186')
        bank_card_enc = None

    af = build_resident_autofill_dict(_FakeRes())
    assert af['phone'] == '15196723969'
    assert '18383297096' in af['phone_all']


def test_frontend_csrf_msg_and_near_module_mounts(isolated_app_factory):
    """隐患 2 & 1:1 就近挂载：党建 CSRF 头、module_word_docs 读 resp.msg、残疾/退役军人就近挂载与全局工作台。"""
    party_js = (ROOT / 'static/js/pages/party_word_docs.js').read_text(encoding='utf-8')
    assert 'X-CSRF-Token' in party_js
    assert 'WordWorkbench.open' in party_js
    assert '\ufffd' not in party_js

    mod_js = (ROOT / 'static/js/pages/module_word_docs.js').read_text(encoding='utf-8')
    assert 'resp.msg || resp.message' in mod_js
    assert 'WordWorkbench.open' in mod_js

    app = isolated_app_factory()
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = 'admin'
        sess['role_id'] = 1

    for url, mount_id in (('/disabled/', 'disabledWordDocsMount'), ('/veteran/', 'veteranWordDocsMount')):
        resp = client.get(url)
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert mount_id in html
        assert 'word_workbench.js' in html
        assert 'word_workbench.css' in html


# ---------------------------------------------------------------------------
# 183 套打复核回归（补丁自带 5 例之外，全量揪出/探针实锤的补丁缺陷）
# ---------------------------------------------------------------------------

def test_primary_phone_uses_plan_a_single_source():
    """补丁缺陷回归：_primary_phone 须走方案 A 单一真源 utils/phone_utils。
    补丁原写法从 utils.sensitive_fields 导入 normalize_phones（该符号不存在，且真实 API 返回 str
    而非二元组），ImportError 被吞后落到兜底正则——兜底不认 | ｜ 分隔符，多号整串当主号回填。
    """
    from utils.docx_form_engine import _primary_phone
    src = (ROOT / 'utils/docx_form_engine.py').read_text(encoding='utf-8')
    assert 'from utils.phone_utils import primary_phone' in src
    assert 'from utils.sensitive_fields import normalize_phones' not in src
    for raw in (
        '15196723969|18383297096',
        '15196723969｜18383297096',
        '15196723969 / 18383297096 / 18483231186',
        '15196723969、18383297096',
        '15196723969\n18383297096',
        '15196723969，18383297096',
    ):
        assert _primary_phone(raw) == '15196723969', raw
    assert _primary_phone('') == ''
    assert _primary_phone(None) == ''
    assert _primary_phone('0817-1234567') == '0817-1234567'


def _wrap_in_sdt(block_el):
    """把一个 body 级块元素（w:p / w:tbl）包进 w:sdt 内容控件。"""
    sdt = OxmlElement('w:sdt')
    sdt_c = OxmlElement('w:sdtContent')
    sdt_c.append(block_el)
    sdt.append(sdt_c)
    return sdt


def _row0_cell_texts(tbl_el):
    tr = tbl_el.find(qn('w:tr'))
    return [
        ''.join(x.text or '' for x in tc.iter(qn('w:t')))
        for tc in tr.findall(qn('w:tc'))
    ]


def test_sdt_content_control_paragraph_render_alignment():
    """补丁缺陷回归：w:sdt 解包后导出侧段落序号须与解析侧同口径。
    补丁只改了解析（_iter_body_elements），导出仍用 doc.paragraphs（不含控件内段落）→
    用户改字整体错位一段：正文第一段被写成封面改字、第二段改字丢失。
    """
    from utils.docx_form_engine import render_docx_with_values
    doc = Document()
    sdt = OxmlElement('w:sdt')
    sdt_c = OxmlElement('w:sdtContent')
    p = OxmlElement('w:p')
    r = OxmlElement('w:r')
    t = OxmlElement('w:t')
    t.text = '封面标题（内容控件内）'
    r.append(t)
    p.append(r)
    sdt_c.append(p)
    sdt.append(sdt_c)
    doc.element.body.insert(0, sdt)
    doc.add_paragraph('正文第一段')
    doc.add_paragraph('正文第二段')
    buf = io.BytesIO()
    doc.save(buf)
    raw = buf.getvalue()

    schema = parse_docx_bytes(raw, filename='sdt.docx')
    assert [b['text'] for b in schema['blocks']] == ['封面标题（内容控件内）', '正文第一段', '正文第二段']
    vals = {'p_0': '【改】封面', 'p_1': '【改】一段', 'p_2': '【改】二段'}
    out = Document(io.BytesIO(render_docx_with_values(raw, schema, values=vals)))
    assert [pp.text for pp in out.paragraphs] == ['【改】一段', '【改】二段']
    sdt_el = out.element.body.find(qn('w:sdt'))
    assert '【改】封面' in ''.join(x.text or '' for x in sdt_el.iter(qn('w:t')))


def test_sdt_content_control_table_render_alignment():
    """补丁缺陷回归：控件内表格同理——导出侧表格序号须按同一遍历口径落位。"""
    from utils.docx_form_engine import render_docx_with_values
    doc = Document()
    t_in = doc.add_table(rows=1, cols=2)
    t_in.cell(0, 0).text = '控件表左'
    t_in.cell(0, 1).text = ''
    doc.element.body.insert(0, _wrap_in_sdt(t_in._tbl))
    t_body = doc.add_table(rows=1, cols=2)
    t_body.cell(0, 0).text = '正文表左'
    t_body.cell(0, 1).text = ''
    doc.add_paragraph('尾段')
    buf = io.BytesIO()
    doc.save(buf)
    raw = buf.getvalue()

    schema = parse_docx_bytes(raw, filename='sdt_tbl.docx')
    assert [b['type'] for b in schema['blocks']] == ['table', 'table', 'paragraph']
    vals = {'t0_r0_c1': '控件表右值', 't1_r0_c1': '正文表右值'}
    out = Document(io.BytesIO(render_docx_with_values(raw, schema, values=vals)))
    sdt_el = out.element.body.find(qn('w:sdt'))
    assert _row0_cell_texts(sdt_el.find(qn('w:sdtContent')).find(qn('w:tbl'))) == ['控件表左', '控件表右值']
    assert _row0_cell_texts(out.tables[0]._tbl) == ['正文表左', '正文表右值']


def _seed_disabled_and_gov_users(app):
    with app.app_context():
        role_dis = Role(
            name='r183_disabled',
            description='仅残疾模块权限',
            permissions=json.dumps({f'disabled.{a}': True for a in ('view', 'add', 'edit', 'delete', 'export')}),
        )
        role_gov = Role(
            name='r183_gov',
            description='仅综治模块权限',
            permissions=json.dumps({f'mediation.{a}': True for a in ('view', 'add', 'edit', 'delete', 'export')}),
        )
        db.session.add_all([role_dis, role_gov])
        db.session.flush()
        u_dis = User(username='u183_dis', password_hash='x', role_id=role_dis.id, must_change_password=False)
        u_gov = User(username='u183_gov', password_hash='x', role_id=role_gov.id, must_change_password=False)
        db.session.add_all([u_dis, u_gov])
        db.session.commit()
        u_dis_id, u_gov_id = u_dis.id, u_gov.id

    c_dis, c_gov = app.test_client(), app.test_client()
    with app.app_context():
        _login_as(c_dis, db.session.get(User, u_dis_id))
        _login_as(c_gov, db.session.get(User, u_gov_id))
    return c_dis, c_gov


def test_explicit_module_key_cannot_override_template_owner(isolated_app_factory):
    """补丁缺陷回归（隐患 1 的安全另一半）：客户端自报 module_key 不得压过模板/记录真实归属。
    补丁只补了「不传 module_key」时的回退解析；显式传入时仍以客户端值为准——仅持综治权限的
    账号给 disabled 模板/记录请求带上 module_key=governance 即按 mediation 位放行（越权读写）。
    修复口径：模板/记录可解析时，服务端真值（模板 module_key）优先。
    """
    if not key_holder.is_initialized:
        key_holder.initialize('p183-spoof', salt=generate_salt())
    app = isolated_app_factory()
    c_dis, c_gov = _seed_disabled_and_gov_users(app)

    r_up = c_dis.post('/word-form/api/template/upload', data={
        'file': (io.BytesIO(_make_form_docx_bytes()), '残疾审批表.docx'),
        'module_key': 'disabled',
    }, content_type='multipart/form-data')
    assert r_up.status_code == 200 and r_up.get_json()['success'] is True
    tpl_id = r_up.get_json()['data']['id']
    r_save = c_dis.post('/word-form/api/record/save', json={
        'template_id': tpl_id, 'module_key': 'disabled', 'title': '改参越权回归',
        'values': {'t0_r0_c1': '唐以国'},
    })
    assert r_save.status_code == 200, r_save.get_data(as_text=True)
    rec_id = r_save.get_json()['data']['id']

    # 伪造 module_key=governance（→ mediation 位，c_gov 持有）访问 disabled 模板与记录：一律 403
    assert c_gov.get(f'/word-form/api/template/{tpl_id}?module_key=governance').status_code == 403
    assert c_gov.get(f'/word-form/api/records?template_id={tpl_id}&module_key=governance').status_code == 403
    assert c_gov.get(f'/word-form/api/record/{rec_id}?module_key=governance').status_code == 403
    assert c_gov.post('/word-form/api/export-docx', json={
        'template_id': tpl_id, 'module_key': 'governance',
    }).status_code == 403
    assert c_gov.post('/word-form/api/record/{rec_id}/delete'.format(rec_id=rec_id), json={
        'module_key': 'governance',
    }).status_code == 403
    assert c_gov.post('/word-form/api/record/save', json={
        'template_id': tpl_id, 'module_key': 'governance', 'values': {},
    }).status_code == 403

    # 记录仍在（越权删除未生效）；本模块账号带正确 module_key 不受影响
    assert c_dis.get(f'/word-form/api/record/{rec_id}?module_key=disabled').status_code == 200
    assert c_dis.get(f'/word-form/api/template/{tpl_id}?module_key=disabled').status_code == 200
    # 列表类无模板引用的端点仍按 module_key 鉴权（不变）
    assert c_gov.get('/word-form/api/templates?module_key=governance').status_code == 200
    assert c_gov.get('/word-form/api/templates?module_key=disabled').status_code == 403


def test_workbench_js_hardening():
    """原地抽屉工作台组件回归：载入记录回填 resident_id / 纯文档历史入口 / 只读态复选框 / 数值字段收敛。"""
    wb_js = (ROOT / 'static/js/components/word_workbench.js').read_text(encoding='utf-8')
    # 载入历史记录回填 resident_id（否则再保存会抹掉记录与居民的关联）
    assert 'state.residentId = resp.data.resident_id || null;' in wb_js
    # 纯文档模式：保存后的改字须可再次载入（历史记录入口），居民回填盒对纯文档隐藏
    assert 'id="wbBtnHistory"' in wb_js
    assert 'id="wbResBox"' in wb_js
    # 只读态（未开启在线改字）复选框不可点
    assert "td.getAttribute('contenteditable') !== 'true'" in wb_js
    # 下拉浮层展开时 Escape 只关浮层，不连带关抽屉（未保存改字防丢）；捕获阶段先记录浮层态
    assert "escMenuOpen = e.key === 'Escape' && !!document.querySelector('.custom-select__menu.is-open');" in wb_js
    assert "state.open && !escMenuOpen) close();" in wb_js
    # 数值字段过 Number()（schema 可经 /schema 端点任意写入，防 style 属性逃逸）
    assert 'Number(b.font_px) || 14' in wb_js
    assert 'Number(cell.font_px) || 13' in wb_js
    assert '\ufffd' not in wb_js
    # 全站 customSelect 点选项后以 jQuery trigger('change') 派发：下拉 change 须 jQuery 绑定，原生监听收不到
    # （浏览器实证：下拉值变了画布/卡片列表不响应——纸张/页边距/类型筛选三枚死控件）
    assert "$(wrap.querySelector('#wbOrientSel')).on('change'" in wb_js
    assert "$(wrap.querySelector('#wbMarginSel')).on('change'" in wb_js
    assert ".trigger('refresh.cs')" in wb_js
    # 载入记录须恢复保存时的纸张/页边距（记录随带 schema_snapshot；只取纸张两项，blocks 仍以服务器模板为真源）
    assert 'syncPaperControls()' in wb_js
    assert 'snap.paper_orient' in wb_js and 'snap.paper_margin' in wb_js
    mod_js = (ROOT / 'static/js/pages/module_word_docs.js').read_text(encoding='utf-8')
    assert "$(kindSel).on('change'" in mod_js
    # 下拉须带内联 width（customSelect 对无内联宽 select 强制 block/100% → 横排副栏纵向堆叠，175/176 同族）
    assert 'id="wbOrientSel" style="width:118px;height:27px;font-size:12px"' in wb_js
    assert 'id="wbMarginSel" style="width:118px;height:27px;font-size:12px"' in wb_js
    # 括号配平（本机无 Node，静态兜底）
    for a, b in (('(', ')'), ('[', ']'), ('{', '}')):
        assert wb_js.count(a) == wb_js.count(b), (a, b)
