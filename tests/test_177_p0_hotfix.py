# -*- coding: utf-8 -*-
"""Patch 177 — P0 生产实测止血补丁回归测试。"""
import io
from pathlib import Path
import openpyxl
import pytest

from models import (
    CareTarget, Dibao, Disabled, DomainBatchImport, ElderSubsidy,
    MedicalInsurance, db,
)

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def app(isolated_app_factory):
    from utils.crypto import key_holder
    a = isolated_app_factory()
    if not key_holder.is_initialized:
        key_holder.initialize('TestPass123!')
    return a


@pytest.fixture
def admin_client(app):
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = 'admin'
        sess['role'] = 'admin'
    return client


def _make_xlsx(headers, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def test_action_td_no_inline_stop_propagation():
    """党员管理与居民管理操作列 <td> 不得内联 stopPropagation 阻断委托点击。"""
    party_js = (ROOT / 'static/js/pages/party_list.js').read_text(encoding='utf-8')
    resident_js = (ROOT / 'static/js/pages/resident_list.js').read_text(encoding='utf-8')
    assert '<td class="col-action pm-actions-cell" onclick="event.stopPropagation()">' not in party_js
    assert '<td class="rq-actions-cell" onclick="event.stopPropagation()">' not in resident_js
    assert '<td class="col-action pm-actions-cell">' in party_js
    assert '<td class="rq-actions-cell">' in resident_js


def test_detail_v2_copy_and_backup_wbak_ui():
    """detail_v2.js 剪贴板复制在弹窗内执行并校验结果；备份页统一 .wbak。"""
    d2_js = (ROOT / 'static/js/detail_v2.js').read_text(encoding='utf-8')
    assert "document.querySelector('.modal.show') || document.body" in d2_js
    assert "if (ok) onOk(); else onFail();" in d2_js

    backup_html = (ROOT / 'templates/backup/list.html').read_text(encoding='utf-8')
    backup_js = (ROOT / 'static/js/pages/backup_list.js').read_text(encoding='utf-8')
    assert 'accept=".wbak"' in backup_html
    assert 'accept=".db"' not in backup_html
    assert '.wbak' in backup_js


def test_medical_and_pension_clear_also_clears_domain_batches(app, admin_client):
    """医保/养老清空年度时同步清理 DomainBatchImport，避免同文件重导命中旧 done 批次。"""
    with app.app_context():
        db.session.add(MedicalInsurance(
            name='测试医保人', payment_year=2026, insurance_type='resident', is_paid='是'
        ))
        db.session.add(DomainBatchImport(
            batch_id='med_b177', domain='medical', scope_key='resident',
            source_file='med.xlsx', source_hash='hash_med_177', status='done',
        ))
        db.session.add(MedicalInsurance(
            name='测试农保人', payment_year=2026, insurance_type='rural_pension', is_paid='是'
        ))
        db.session.add(DomainBatchImport(
            batch_id='pen_b177', domain='pension', scope_key='',
            source_file='pen.xlsx', source_hash='hash_pen_177', status='done',
        ))
        db.session.commit()

    r1 = admin_client.post('/medical-insurance/api/clear', data={'payment_year': '2026'})
    assert r1.status_code == 200 and r1.get_json()['success'] is True

    r2 = admin_client.post('/pension/api/clear', data={'payment_year': '2026'})
    assert r2.status_code == 200 and r2.get_json()['success'] is True

    with app.app_context():
        assert DomainBatchImport.query.filter_by(domain='medical').count() == 0
        assert DomainBatchImport.query.filter_by(domain='pension').count() == 0


def test_care_target_import_allows_unlinked_residents(app, admin_client):
    """关爱对象同步导入解除居民档案强校验，未入主档对象可正常入库。"""
    buf = _make_xlsx(
        ['姓名', '身份证号', '目标类型', '老人类型', '困难原因'],
        [['测试未入库老人', '110101195001011234', '老人', '困难', '独居高龄']],
    )
    resp = admin_client.post(
        '/care/api/target/import',
        data={'file': (buf, 'elder_care.xlsx')},
        content_type='multipart/form-data',
    )
    assert resp.status_code == 200
    body = resp.get_json()
    assert body['success'] is True, body
    assert '新增1条' in (body.get('message') or body.get('msg') or '')

    with app.app_context():
        ct = CareTarget.query.filter_by(name='测试未入库老人').first()
        assert ct is not None
        assert ct.resident_id is None
        assert ct.id_card_hash is not None


def test_dibao_and_disabled_preserve_business_serial_no(app, admin_client):
    """低保与残疾导入保存业务「序号」至 ext_data 并在详情序列化输出 serial_no。"""
    buf_db = _make_xlsx(
        ['序号', '成员姓名', '身份证号', '救助类别'],
        [['88', '测试低保对象', '110101198001012345', '城保A类']],
    )
    r_db = admin_client.post(
        '/dibao/api/import',
        data={'file': (buf_db, 'dibao.xlsx')},
        content_type='multipart/form-data',
    )
    assert r_db.status_code == 200 and r_db.get_json()['success'] is True

    with app.app_context():
        rec = Dibao.query.filter_by(name='测试低保对象').first()
        assert rec is not None
        rec_id = rec.id
    det = admin_client.get(f'/dibao/api/detail/{rec_id}').get_json()
    assert det['success'] is True
    assert str(det['data'].get('serial_no')) == '88'

    buf_ds = _make_xlsx(
        ['序号', '姓名', '身份证号', '残疾类别', '残疾等级'],
        [['109', '测试残疾对象', '110101198202023456', '肢体', '二级']],
    )
    r_ds = admin_client.post(
        '/disabled/api/import',
        data={'file': (buf_ds, 'disabled.xlsx')},
        content_type='multipart/form-data',
    )
    assert r_ds.status_code == 200 and r_ds.get_json()['success'] is True

    with app.app_context():
        drec = Disabled.query.filter_by(name='测试残疾对象').first()
        assert drec is not None
        drec_id = drec.id
    ddet = admin_client.get(f'/disabled/api/detail/{drec_id}').get_json()
    assert ddet['success'] is True
    assert str(ddet['data'].get('serial_no')) == '109'


def test_elder_subsidy_import_reports_skipped_duplicate_details(app, admin_client):
    """高龄补贴同人同月重复行在 append 模式下返回明确跳过原因明细。"""
    buf = _make_xlsx(
        ['姓名', '身份证号', '补贴月份', '补贴总额'],
        [
            ['测试高龄人', '110101194001014567', '2026-03', 100],
            ['测试高龄人', '110101194001014567', '2026-03', 100],
        ],
    )
    resp = admin_client.post(
        '/elder-subsidy/api/import',
        data={'file': (buf, 'elder_subsidy.xlsx'), 'mode': 'append'},
        content_type='multipart/form-data',
    )
    assert resp.status_code == 200
    body = resp.get_json()
    assert body['success'] is True
    assert body['data']['imported'] == 1
    assert body['data']['skipped'] == 1
    assert len(body['data']['skipped_details']) == 1
    assert '同人同月去重跳过' in body['data']['skipped_details'][0]
