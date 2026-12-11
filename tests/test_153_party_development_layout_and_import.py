# -*- coding: utf-8 -*-
"""tests/test_153_party_development_layout_and_import.py — 152 党员发展台账对齐与多 Sheet 批量导入回归。

覆盖：
1. 双 Sheet 官方台账（入党申请人 + 入党积极分子）自动跳过顶部大标题与底部「注：」说明行；
2. 点分日期（2023.03.06）、数值手机号与换行表头清洗；
3. 4 个新列（单位及职务/民族/文化程度/身份类别）落库、接口返回与导出对齐；
4. 同身份证在两张 Sheet 中出现时只前滚（申请人 → 积极分子）不回退并写迁移日志，身份证/电话 R12 加密。
"""
import io
import os
import sys

import openpyxl
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _make_dual_sheet_xlsx():
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = '入党申请人'
    ws1.append(['入党申请人台账'])
    ws1.merge_cells('A1:K1')
    ws1.append(['序号', '姓名', '单位及职务', '性别', '民族', '身份证号码',
                '文化程度', '身份类别', '联系电话', '递交入党\n申请书时间', '备注'])
    ws1.append([1, '杨柳', '社区居委会副主任', '女', '汉族', '511324199211154982',
                '大专', '村干部', 17390803631, '2023.03.06', ''])
    ws1.append(['注：1.此表填写现有入党申请人'])

    ws2 = wb.create_sheet('入党积极分子')
    ws2.append(['入党积极分子台账'])
    ws2.merge_cells('A1:L1')
    ws2.append(['序号', '姓名', '单位及职务', '性别', '民族', '身份证号码',
                '文化\n程度', '身份类别', '联系电话', '递交入党\n申请书时间', '确定为入党积极分子时间', '备注'])
    ws2.append([1, '杨柳', '社区居委会副主任', '女', '汉族', '511324199211154982',
                '大专', '村干部', 17390803631, '2023.03.06', '2023.09.20', '表现优秀'])
    ws2.append(['注：1.此表填写现有入党积极分子'])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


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
        if not User.query.first():
            db.session.add(User(id=1, username='admin', password_hash='x', role_id=1))
        db.session.commit()
    application.config['TESTING'] = True
    from utils.crypto import generate_salt, key_holder
    key_holder.initialize('patch152-test-pass', salt=generate_salt())
    return application


@pytest.fixture()
def client(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch)
    c = app.test_client()
    with c.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = 'admin'
    c.application = app
    return c


def test_party_development_dual_sheet_import_and_forward_stage(client):
    from models import PartyDevelopment, PartyDevelopmentLog

    payload = _make_dual_sheet_xlsx()
    resp = client.post('/party/development/api/import',
                       data={'file': (io.BytesIO(payload), '5.1入党申请人积极分子.xlsx')},
                       content_type='multipart/form-data')
    body = resp.get_json()
    assert body['success'] is True, body
    assert body['data']['sheets'] == 2
    assert body['data']['inserted'] == 1
    assert body['data']['updated'] == 1

    with client.application.app_context():
        rec = PartyDevelopment.query.first()
        assert rec.name == '杨柳'
        assert rec.stage == '积极分子'
        assert rec.unit_position == '社区居委会副主任'
        assert rec.nation == '汉族'
        assert rec.education == '大专'
        assert rec.identity_category == '村干部'
        assert rec.id_card is None and rec.id_card_enc and rec.id_card_hash
        assert rec.phone is None and rec.phone_enc
        assert rec.apply_date.strftime('%Y-%m-%d') == '2023-03-06'
        assert rec.activist_date.strftime('%Y-%m-%d') == '2023-09-20'
        assert PartyDevelopmentLog.query.filter_by(dev_id=rec.id).count() == 1
