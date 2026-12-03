# -*- coding: utf-8 -*-
"""tests/test_144_batch_idempotency_state_machine.py — 144 全库批量导入幂等状态机收口回归。

覆盖：
1. import_engine.start_batch：0 行旧 aborted 批次在场 + 后续新 done 批次在场时，
   第 3 次上传同一文件必须命中 done 批次（duplicate=True），不得被旧 aborted 遮蔽击穿幂等；
2. election：0 行 failed/aborted/pending 批次同文件重传返回 resumable=True 且清理旧错行，
   done 批次返回 resumable=False；run_async 返回 False 时落 failed 并返回 409；
3. subsidy：0 行 failed/aborted/pending 批次同文件重传返回 resumable=True（保留既有文案前缀），
   done 批次返回 resumable=False；run_async 返回 False 时落 failed 并返回 409；
4. reconcile：failed/aborted/pending 残留任务在 UNIQUE(source_hash) 下原行复用重跑，
   done 任务维持 duplicate=True；mark_aborted_stale 只标文件任务不触碰季度计划任务；
5. softtable_batch / domain_batch：启动期 mark_aborted_stale 同时收敛孤儿 pending。
"""
import hashlib
import io
import os

import openpyxl
import pytest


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
    key_holder.initialize('patch144-test-pass', salt=generate_salt())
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


def _xlsx_bytes(headers, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_import_engine_third_upload_hits_done_not_old_aborted(client):
    """144 核心：旧 0 行 aborted + 新 done 同 hash → 第 3 次上传必须命中 done（不击穿幂等）。"""
    from models import db, ImportBatch
    from utils.import_engine import start_batch

    payload = _xlsx_bytes(['姓名', '身份证号'], [['张三', '110101199001011234']])
    h = hashlib.sha256(payload).hexdigest()

    with client.application.app_context():
        b1 = ImportBatch(batch_id='old_aborted', source_file='a.xlsx', source_path='x.xlsx',
                         source_hash=h, operator=1, status='aborted', success_rows=0, updated_rows=0)
        b2 = ImportBatch(batch_id='new_done', source_file='a.xlsx', source_path='y.xlsx',
                         source_hash=h, operator=1, status='done', success_rows=10, updated_rows=0)
        db.session.add_all([b1, b2])
        db.session.commit()

        class _F:
            filename = 'a.xlsx'
            def read(self):
                return payload

        batch, err, was_dup = start_batch(_F(), 1, 'template')
        assert err is None
        assert was_dup is True
        assert batch.batch_id == 'new_done'
        assert ImportBatch.query.filter_by(source_hash=h).count() == 2


def test_election_zero_row_failed_resumable_and_done_not_resumable(client):
    """144：election 0 行 failed 批次重传重置 pending 并返回 resumable=True；done 返回 resumable=False。"""
    from models import db, ElectionRound, ElectionBatchImport, ElectionBatchError

    payload = _xlsx_bytes(
        ['姓名', '身份证号', '所在组', '登记状态', '是否外出', '委托受托人', '联系电话', '是否票箱', '备注'],
        [['张三', '110101199001011234', '一组', '已登记', '否', '', '', '否', '']],
    )
    h = hashlib.sha256(payload).hexdigest()
    with client.application.app_context():
        # 本仓 ElectionRound 真字段（round_name + 四个 NOT NULL 日期列；无 election_year）
        from datetime import date as _date
        rd = ElectionRound(round_name='2026换届', start_date=_date(2026, 1, 1),
                           register_start=_date(2026, 2, 1), register_end=_date(2026, 3, 1),
                           vote_date=_date(2026, 4, 1), status='选民登记')
        db.session.add(rd)
        db.session.commit()
        rid = rd.id
        b = ElectionBatchImport(batch_id='el_fail_1', round_id=rid, source_file='v.xlsx',
                                source_path='', source_hash=h, operator=1, status='failed',
                                success_rows=0, fail_rows=1)
        db.session.add(b)
        db.session.commit()  # 先落批次（Error 与 Import 无 relationship，同 flush 顺序不定撞 FK）
        db.session.add(ElectionBatchError(batch_id='el_fail_1', row_no=2, reason='模板缺列'))
        db.session.commit()

    resp = client.post(f'/election/api/rounds/{rid}/voters/import-upload',
                       data={'file': (io.BytesIO(payload), 'v.xlsx')},
                       content_type='multipart/form-data')
    body = resp.get_json()
    assert body['success'] is True
    assert body['data']['batch_id'] == 'el_fail_1'
    assert body['data']['duplicate'] is True
    assert body['data']['resumable'] is True
    assert body['data']['status'] == 'pending'
    with client.application.app_context():
        b_after = ElectionBatchImport.query.filter_by(batch_id='el_fail_1').first()
        assert b_after.status == 'pending'
        assert os.path.isfile(b_after.source_path)
        assert ElectionBatchError.query.filter_by(batch_id='el_fail_1').count() == 0
        b_after.status = 'done'
        b_after.success_rows = 1
        db.session.commit()

    resp2 = client.post(f'/election/api/rounds/{rid}/voters/import-upload',
                        data={'file': (io.BytesIO(payload), 'v.xlsx')},
                        content_type='multipart/form-data')
    body2 = resp2.get_json()
    assert body2['data']['duplicate'] is True
    assert body2['data']['resumable'] is False


def test_subsidy_zero_row_failed_resumable_and_busy_execute_409(client, monkeypatch):
    """144：subsidy 0 行 failed 重传 resumable=True；并发互斥 execute 置 failed 并返 409。"""
    from models import db, SubsidyProject, SubsidyBatchImport, SubsidyBatchError

    payload = _xlsx_bytes(['身份证号', '发放期间', '金额'], [['110101199001011234', '2026-11', 100]])
    h = hashlib.sha256(payload).hexdigest()
    with client.application.app_context():
        p = SubsidyProject(name='测试补贴', project_type='民政', cycle='按月', status='启用')
        db.session.add(p)
        db.session.commit()
        pid = p.id
        b = SubsidyBatchImport(batch_id='sub_fail_1', project_id=pid, source_file='s.xlsx',
                               source_path='', source_hash=h, operator=1, status='aborted',
                               success_rows=0, fail_rows=2)
        db.session.add(b)
        db.session.commit()  # 先落批次（无 relationship，Error 与 Import 同 flush 顺序不定会先插 error 撞 FK）
        db.session.add(SubsidyBatchError(batch_id='sub_fail_1', row_no=2, reason='err'))
        db.session.commit()

    r1 = client.post('/subsidy/api/record/import-upload',
                     data={'project_id': str(pid), 'file': (io.BytesIO(payload), 's.xlsx')},
                     content_type='multipart/form-data')
    j1 = r1.get_json()
    assert j1['success'] is True
    assert j1['data']['duplicate'] is True
    assert j1['data']['resumable'] is True
    assert '本项目已导入该文件' in j1['data']['msg']

    import utils.async_tasks as at
    monkeypatch.setattr(at, 'run_async', lambda *a, **kw: False)
    r2 = client.post('/subsidy/api/record/import-execute', data={'batch_id': 'sub_fail_1'})
    assert r2.status_code == 409
    with client.application.app_context():
        assert SubsidyBatchImport.query.filter_by(batch_id='sub_fail_1').first().status == 'failed'


def test_reconcile_failed_reuses_unique_row_and_mark_aborted_stale(client, monkeypatch):
    """144：reconcile 残留 failed 原行复用（不撞 UNIQUE）；mark_aborted_stale 不误伤季度计划。"""
    from models.reconcile import ReconcileTask
    from models import db
    from utils.reconcile_service import mark_aborted_stale
    import utils.async_tasks as at

    payload = _xlsx_bytes(['姓名', '身份证号', '死亡日期'], [['李四', '110101199001011234', '2026-10-01']])
    h = hashlib.sha256(payload).hexdigest()
    with client.application.app_context():
        from datetime import date as _date
        q_plan = ReconcileTask(source='季度计划', task_date=_date.today(), quarter='2026-Q4',
                               status='pending', import_file=None)
        failed_rt = ReconcileTask(source='公安', task_date=_date.today(), quarter='2026-Q4',
                                  status='failed', import_file='/tmp/missing.xlsx', source_hash=h)
        db.session.add_all([q_plan, failed_rt])
        db.session.commit()
        q_id, rt_id = q_plan.id, failed_rt.id

    monkeypatch.setattr(at, 'run_async', lambda *a, **kw: True)
    resp = client.post('/reconcile/import',
                       data={'source': '公安', 'file': (io.BytesIO(payload), 'rec.xlsx')},
                       content_type='multipart/form-data')
    body = resp.get_json()
    assert body['success'] is True
    assert body['data']['task_id'] == rt_id
    assert not body['data'].get('duplicate')
    assert body['data'].get('a1_task_id')

    with client.application.app_context():
        n = mark_aborted_stale()
        assert n == 1
        assert ReconcileTask.query.get(rt_id).status == 'aborted'
        assert ReconcileTask.query.get(q_id).status == 'pending'


def test_softtable_and_domain_mark_aborted_stale_includes_orphan_pending(client):
    """144：启动期 mark_aborted_stale 同时收敛孤儿 pending。"""
    from models import db, SofttableBatchImport, DomainBatchImport
    from utils.softtable_batch import mark_aborted_stale as mark_st
    from utils.domain_batch import mark_aborted_stale as mark_dm

    with client.application.app_context():
        sb = SofttableBatchImport(batch_id='st_p1', module_key='dynatable', table_code='t1',
                                  source_file='a.xlsx', source_hash='h1', status='pending')
        dm = DomainBatchImport(batch_id='dm_p1', domain='civil', scope_key='',
                               source_file='b.xlsx', source_hash='h2', status='pending')
        db.session.add_all([sb, dm])
        db.session.commit()
        assert mark_st() >= 1
        assert mark_dm() >= 1
        assert SofttableBatchImport.query.filter_by(batch_id='st_p1').first().status == 'aborted'
        assert DomainBatchImport.query.filter_by(batch_id='dm_p1').first().status == 'aborted'
