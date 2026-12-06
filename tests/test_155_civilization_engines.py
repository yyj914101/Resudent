# -*- coding: utf-8 -*-
"""tests/test_155_civilization_engines.py — 155 文明实践站回归：KV 单页批量抽取 + Word 模块隔离 + 相册文件夹存储 + UI 守卫。"""
import io
import os
import sys
import tempfile
import zipfile

import openpyxl
from docx import Document

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _make_kv_xlsx(date_val, place, people, theme, content):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.merge_cells('A1:B1')
    ws['A1'] = '日兴镇石垭社区新时代文明实践活动记录'
    ws['A2'], ws['B2'] = '活动时间', date_val
    ws['A3'], ws['B3'] = '活动地点', place
    ws['A4'], ws['B4'] = '参加人员', people
    ws['A6'], ws['B6'] = '活动主题', theme
    ws.merge_cells('A7:A12')
    ws.merge_cells('B7:B12')
    ws['A7'], ws['B7'] = '活\n\n\n动\n\n\n内\n\n\n容', content
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_kv_batch_extract_xlsx_and_zip_with_serial_date_and_blank_skip():
    from utils.kv_sheet_extractor import extract_kv_batch

    f1 = _make_kv_xlsx(46220, '日兴镇农贸街', '社区志愿者', '"普及安全知识"', '开展夏季安全宣传。')
    f2 = _make_kv_xlsx('2026年1月至2月', '石垭社区公路沿线', '居委会、志愿者', '交通安全劝导', '春运交通劝导。')
    f_blank = _make_kv_xlsx(None, None, None, None, None)

    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, 'w') as zf:
        zf.writestr('活动记录/1、安全宣传.xlsx', f1)
        zf.writestr('活动记录/2、交通劝导.xlsx', f2)
        zf.writestr('活动记录/空白表.xlsx', f_blank)
        zf.writestr('活动记录/~$临时锁.xlsx', b'ignored')

    res = extract_kv_batch([('活动记录.zip', zbuf.getvalue())], domain='civilization')
    assert len(res['rows']) == 2
    assert len(res['skipped']) == 1
    assert '空白表.xlsx' in res['skipped'][0]['source_file']
    h = res['headers']
    assert '活动日期' in h and '活动内容' in h and '参与人员' in h
    idx_date = h.index('活动日期')
    idx_theme = h.index('活动主题')
    idx_content = h.index('活动内容')
    assert res['rows'][0][idx_date] == '2026-07-17'
    assert res['rows'][0][idx_theme] == '普及安全知识'
    assert res['rows'][0][idx_content] == '开展夏季安全宣传。'
    assert res['rows'][1][idx_date] == '2026年1月至2月'


def test_word_form_store_module_key_and_category_scoping():
    from utils.docx_form_engine import WordFormStore

    def _docx_bytes(text):
        doc = Document()
        doc.add_paragraph(text)
        b = io.BytesIO()
        doc.save(b)
        return b.getvalue()

    with tempfile.TemporaryDirectory() as tmp:
        store = WordFormStore(tmp)
        store.create_template_from_docx(_docx_bytes('通用模板'), 'common.docx')
        store.create_template_from_docx(
            _docx_bytes('组织架构'), 'org.docx', module_key='civilization', category='doc'
        )
        store.create_template_from_docx(
            _docx_bytes('居民公约红黑榜'), 'conv.docx', module_key='civilization', category='convention'
        )
        assert len(store.list_templates()) == 3
        civ_all = store.list_templates(module_key='civilization')
        assert len(civ_all) == 2
        civ_docs = store.list_templates(module_key='civilization', category='doc')
        assert len(civ_docs) == 1 and civ_docs[0]['filename'] == 'org.docx'
        assert civ_docs[0]['paragraphs_count'] >= 1


def test_album_store_folder_and_photo_lifecycle():
    from utils.album_store import AlbumStore

    with tempfile.TemporaryDirectory() as tmp:
        store = AlbumStore(os.path.join(tmp, 'data'), os.path.join(tmp, 'uploads'), 'civilization')
        fld = store.create_folder('第三届集体升学礼', activity_date='2026-08-18', created_by='admin')
        photo = store.add_photo(fld['id'], '现场合影.jpg', b'\xff\xd8\xff\xe0fakejpeg', uploaded_by='admin')
        p_meta, abs_path = store.resolve_photo(photo['id'])
        assert p_meta['original_name'] == '现场合影.jpg'
        assert os.path.isfile(abs_path)

        store.rename_folder(fld['id'], '第三届集体升学礼庆典活动')
        folders = store.list_folders()
        assert folders[0]['name'] == '第三届集体升学礼庆典活动'
        assert len(folders[0]['photos']) == 1

        store.delete_photo(photo['id'])
        assert len(store.list_folders()[0]['photos']) == 0
        store.delete_folder(fld['id'])
        assert store.list_folders() == []
