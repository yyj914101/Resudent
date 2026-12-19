# -*- coding: utf-8 -*-
"""Patch 174 回归测试：清库保留 import_profiles、关爱短行导入防越界与流动性扫描归零。"""
import io
import os
import subprocess
import sys

import openpyxl


def _admin_client(app):
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = 'admin'
        sess['role'] = 'admin'
        sess['role_id'] = 1
    return client


def test_care_target_import_handles_short_rows(isolated_app_factory):
    """routes/care.py _gv 对尾部缺列短行不得抛 IndexError。"""
    app = isolated_app_factory()
    from models import db
    from models.resident import Resident
    from utils.crypto import generate_salt, key_holder, sha256_hash
    if not key_holder.is_initialized:
        key_holder.initialize('patch174-test', salt=generate_salt())

    ic = '511300195501011234'
    with app.app_context():
        r = Resident(
            name='测试老人甲',
            gender='男',
            id_card=None,
            id_card_enc=key_holder.encrypt(ic),
            id_card_hash=sha256_hash(ic),
            status='normal',
        )
        db.session.add(r)
        db.session.commit()

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(['姓名', '身份证号', '目标类型', '老人类型', '监护人', '困难原因', '需求'])
    ws.append(['测试老人甲', ic, '老人', '独居'])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    client = _admin_client(app)
    resp = client.post(
        '/care/api/target/import',
        data={'file': (buf, 'care_short_row.xlsx')},
        content_type='multipart/form-data',
    )
    assert resp.status_code == 200
    body = resp.get_json()
    assert body['success'] is True, body.get('msg')
    assert '新增1条' in body['msg']


def test_clear_db_preserves_import_profiles(isolated_app_factory):
    """routes/backup.py 一键清库必须保留 import_profiles 内置导入方案。"""
    app = isolated_app_factory()
    from models import db
    from models.import_engine import ImportProfile

    with app.app_context():
        if not ImportProfile.query.filter_by(name='测试内置方案').first():
            p = ImportProfile(
                profile_key='test_builtin_case',
                name='测试内置方案',
                mapping_json='[{"header": "姓名", "field": "name"}]',
                is_builtin=True,
            )
            db.session.add(p)
            db.session.commit()
        before_cnt = ImportProfile.query.count()
        assert before_cnt >= 1

    client = _admin_client(app)
    with client.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = 'admin'
    from werkzeug.security import generate_password_hash
    with app.app_context():
        from models import User
        u = User.query.filter_by(username='admin').first()
        if u:
            u.password_hash = generate_password_hash('Admin@123')
            db.session.commit()
    resp = client.post('/backup/api/clear-db', data={'password': 'Admin@123'})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body['success'] is True

    with app.app_context():
        after_cnt = ImportProfile.query.count()
        assert after_cnt == before_cnt, '清库后 import_profiles 被误清空'


def test_scan_flow_judge_zero_fail_and_zero_warn():
    """scripts/checks/scan_flow_judge.py 必须 0 硬失败且 0 warn。"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = subprocess.run(
        [sys.executable, os.path.join(root, 'scripts/checks/scan_flow_judge.py')],
        capture_output=True, text=True, check=False,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert 'flow_status 裸比较（硬 FAIL）：0 处' in r.stdout
    assert "status=='moved_out' 旧状态字面（warn 债务，归口 T11）：0 处" in r.stdout
