# -*- coding: utf-8 -*-
"""Patch 190A 回归测试：证明开具双模融合后端（HTML + DOCX 共存、临时 Word 直开、定稿不可变存档、R12 加密、统一居民自动回填）。"""
import hashlib
import io
import os
import sys

from docx import Document

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _make_valid_id(prefix17: str) -> str:
    weights = [7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2]
    check_map = '10X98765432'
    total = sum(int(ch) * w for ch, w in zip(prefix17, weights))
    return prefix17 + check_map[total % 11]


def _make_sample_docx_bytes(title='家庭收入证明', body_text='兹证明居民张三（编号：{{证明编号}}）情况属实。'):
    doc = Document()
    doc.add_paragraph(title)
    doc.add_paragraph(body_text)
    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = '姓名'
    tbl.cell(0, 1).text = ''
    tbl.cell(1, 0).text = '身份证号'
    tbl.cell(1, 1).text = ''
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_client(tmp_path, monkeypatch):
    import config
    from utils.crypto import key_holder, generate_salt
    if not key_holder.is_initialized:
        key_holder.initialize('测试口令190a', salt=generate_salt())

    db_path = str(tmp_path / 'shucun.db')
    upload_dir = str(tmp_path / 'uploads')
    data_dir = str(tmp_path / 'data')
    os.makedirs(upload_dir, exist_ok=True)
    os.makedirs(data_dir, exist_ok=True)
    monkeypatch.setenv('SHUCUN_DB_PATH', db_path)
    monkeypatch.setenv('SHUCUN_TEMP_DIR', str(tmp_path / 'temp'))
    monkeypatch.setenv('SHUCUN_UPLOAD_DIR', upload_dir)
    monkeypatch.setenv('SHUCUN_BACKUP_DIR', str(tmp_path / 'backups'))
    monkeypatch.setenv('SHUCUN_DATA_DIR', data_dir)
    monkeypatch.setenv('SHUCUN_LAN_AUTHORIZED', '1')
    monkeypatch.setattr(config, 'DB_PATH', db_path)
    monkeypatch.setattr(config, 'DATA_DIR', data_dir)
    monkeypatch.setattr(config, 'TEMP_DIR', str(tmp_path / 'temp'))
    monkeypatch.setattr(config.Config, 'UPLOAD_FOLDER', upload_dir)
    monkeypatch.setattr(config.Config, 'SQLALCHEMY_DATABASE_URI',
                        f'sqlite:///{db_path}?check_same_thread=False')
    monkeypatch.setattr(config.Config, 'IMPORTS_DIR', str(tmp_path / 'temp' / 'imports'))
    from app import create_app
    app = create_app()
    app.config['TESTING'] = True
    client = app.test_client()
    with client.session_transaction() as s:
        s['user_id'] = 1
        s['username'] = 'admin'
    return app, client


def test_m050_migration_idempotent(tmp_path, monkeypatch):
    app, _ = _make_client(tmp_path, monkeypatch)
    from scripts.migrations.m050_certificate_docx_mode import upgrade
    with app.app_context():
        assert upgrade() == 0


def test_upload_adhoc_docx_and_issue_with_immutable_archive_and_optional_save(tmp_path, monkeypatch):
    app, client = _make_client(tmp_path, monkeypatch)
    docx_bytes = _make_sample_docx_bytes()
    valid_id = _make_valid_id('51132419600505123')

    # 1. 临时上传 .docx（不存为正式模板）
    resp = client.post('/certificate/api/template/upload-docx', data={
        'file': (io.BytesIO(docx_bytes), '困难收入证明.docx'),
        'save_as_template': '0',
    }, content_type='multipart/form-data')
    j = resp.get_json()
    assert j['success'] is True, j
    word_tpl_id = j['data']['word_tpl_id']
    schema = j['data']['word_schema']
    assert j['data']['saved_template'] is None
    assert word_tpl_id and schema['blocks']

    # 找出表格里姓名与身份证号单元格 id
    name_cid = id_cid = None
    for blk in schema['blocks']:
        if blk.get('type') == 'table':
            for row in blk['rows']:
                cells = row['cells'] if isinstance(row, dict) else row
                for cell in cells:
                    if cell.get('bind') == 'name':
                        name_cid = cell['id']
                    elif cell.get('bind') == 'id_card':
                        id_cid = cell['id']
    assert name_cid and id_cid

    # 2. 一步开具 + 勾选顺便存为常用模板 + 生成定稿不可变归档
    issue_resp = client.post('/certificate/api/issue/create-docx', json={
        'word_tpl_id': word_tpl_id,
        'values': {name_cid: '孙珍荣', id_cid: valid_id},
        'subject_name': '孙珍荣',
        'subject_id_card': valid_id,
        'purpose': '民政困难复核',
        'copies': 2,
        'issue_unit': '石垭农村社区居民委员会',
        'save_as_template': True,
        'new_template_name': '困难收入证明（常用）',
    })
    ij = issue_resp.get_json()
    assert ij['success'] is True, ij
    d = ij['data']
    assert d['serial_no'].startswith('ZM')
    assert d['engine_type'] == 'docx'
    assert d['has_archived_docx'] is True
    assert len(d['archived_docx_sha256']) == 64
    assert d['saved_template']['name'] == '困难收入证明（常用）'
    assert d['saved_template']['engine_type'] == 'docx'

    # 3. 下载定稿原件，校验 SHA-256 与落盘文件严格一致，且包含回填姓名与自动编号
    dl = client.get(f"/certificate/api/issue/word/{d['id']}")
    assert dl.status_code == 200
    raw_out = dl.data
    assert hashlib.sha256(raw_out).hexdigest() == d['archived_docx_sha256']
    out_doc = Document(io.BytesIO(raw_out))
    all_text = '\n'.join(
        [p.text for p in out_doc.paragraphs] +
        [c.text for t in out_doc.tables for r in t.rows for c in r.cells]
    )
    assert '孙珍荣' in all_text
    assert d['serial_no'] in all_text

    # 4. 验证数据库 form_data 已 R12 加密身份证号，且详情接口可还原（支持照着再开一份）
    with app.app_context():
        from models import CertificateIssue
        row = CertificateIssue.query.get(d['id'])
        assert valid_id not in (row.form_data or '')

    detail = client.get(f"/certificate/api/issue/{d['id']}").get_json()
    assert detail['success'] is True
    assert detail['data']['word_tpl_id'] == word_tpl_id
    assert detail['data']['form_data']['values'][name_cid] == '孙珍荣'


def test_html_issue_create_supports_rendered_override_and_sanitizes(tmp_path, monkeypatch):
    app, client = _make_client(tmp_path, monkeypatch)
    tpls = client.get('/certificate/api/templates').get_json()['data']
    assert tpls
    tpl = next((t for t in tpls if '居住' in (t.get('name') or '')), tpls[0])
    valid_id = _make_valid_id('51132419580912342')

    resp = client.post('/certificate/api/issue/create', json={
        'template_id': tpl['id'],
        'values': {'姓名': '王秀兰', '身份证号': valid_id, '现住址': '石垭村二组12号'},
        'purpose': '子女入学',
        'issue_unit': '石垭农村社区居民委员会',
        'rendered_override': '<p>现场微调正文：编号 {{证明编号}}</p><script>alert(1)</script>',
    })
    j = resp.get_json()
    assert j['success'] is True, j
    rendered = j['data']['rendered_content']
    assert '现场微调正文' in rendered
    assert j['data']['serial_no'] in rendered
    assert '<script>' not in rendered


def test_resident_autofill_endpoint_returns_html_and_docx_mappings(tmp_path, monkeypatch):
    app, client = _make_client(tmp_path, monkeypatch)
    valid_id = _make_valid_id('51132419750318221')
    with app.app_context():
        from models import db, Resident
        from utils.crypto import key_holder
        r = Resident(
            name='李建国',
            id_card=valid_id,
            id_card_enc=key_holder.encrypt(valid_id),
            gender='男',
            address='石垭村一组18号',
            phone='13800138000',
            phone_enc=key_holder.encrypt('13800138000'),
        )
        db.session.add(r)
        db.session.commit()
        rid = r.id

    resp = client.get(f'/certificate/api/resident/{rid}/autofill')
    j = resp.get_json()
    assert j['success'] is True, j
    data = j['data']
    assert data['html_values']['姓名'] == '李建国'
    assert data['html_values']['身份证号'] == valid_id
    assert data['docx_values']['name'] == '李建国'
    assert data['docx_values']['id_card'] == valid_id


def test_serial_collision_never_overwrites_archived_final(tmp_path, monkeypatch):
    """并发抢号撞号重试：前一份不可变定稿必须原样保留，且本次模板行不因回滚丢失。"""
    app, client = _make_client(tmp_path, monkeypatch)
    docx_bytes = _make_sample_docx_bytes()
    valid_id = _make_valid_id('51132419600505123')
    j = client.post('/certificate/api/template/upload-docx', data={
        'file': (io.BytesIO(docx_bytes), 'collision.docx'),
        'save_as_template': '0',
    }, content_type='multipart/form-data').get_json()
    schema = j['data']['word_schema']
    ids = {}
    for blk in schema['blocks']:
        if blk.get('type') == 'table':
            for row in blk['rows']:
                cells = row['cells'] if isinstance(row, dict) else row
                for cell in cells:
                    if cell.get('bind') in ('name', 'id_card'):
                        ids[cell['bind']] = cell['id']
    wtid = j['data']['word_tpl_id']

    first = client.post('/certificate/api/issue/create-docx', json={
        'word_tpl_id': wtid,
        'values': {ids['name']: '孙珍荣', ids['id_card']: valid_id},
        'subject_name': '孙珍荣', 'subject_id_card': valid_id,
    }).get_json()
    assert first['success'], first
    serial = first['data']['serial_no']
    orig_bytes = client.get(f"/certificate/api/issue/word/{first['data']['id']}").data
    assert hashlib.sha256(orig_bytes).hexdigest() == first['data']['archived_docx_sha256']

    import routes.certificate as cr
    real_next = cr._next_serial_no
    calls = {'n': 0}

    def colliding(now):
        calls['n'] += 1
        return serial if calls['n'] == 1 else real_next(now)

    monkeypatch.setattr(cr, '_next_serial_no', colliding)
    second = client.post('/certificate/api/issue/create-docx', json={
        'word_tpl_id': wtid,
        'values': {ids['name']: '李建国', ids['id_card']: valid_id},
        'subject_name': '李建国', 'subject_id_card': valid_id,
        'save_as_template': True,
        'new_template_name': '并发重试模板',
    }).get_json()
    assert second['success'], second
    assert second['data']['serial_no'] != serial

    # 1. 历史定稿一字未变（不可变归档契约）
    after_bytes = client.get(f"/certificate/api/issue/word/{first['data']['id']}").data
    assert after_bytes == orig_bytes
    assert hashlib.sha256(after_bytes).hexdigest() == first['data']['archived_docx_sha256']

    # 2. 重试时新建的模板行已落库，且被本次开具记录正确引用
    assert second['data']['saved_template']['name'] == '并发重试模板'
    with app.app_context():
        from models import CertificateIssue, CertificateTemplate
        row2 = CertificateIssue.query.get(second['data']['id'])
        assert row2.template_id is not None
        assert CertificateTemplate.query.get(row2.template_id) is not None
