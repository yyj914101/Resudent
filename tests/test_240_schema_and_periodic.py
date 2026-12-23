# -*- coding: utf-8 -*-
"""tests/test_240_schema_and_periodic.py — Patch 240 启动/后台任务治理守卫。

覆盖：
1) schema 版本闸门（user_version=SCHEMA_COMPAT_VERSION）：二次 create_app 跳过 ensure_columns；residents 缺列仍自愈；
2) skip_startup_hooks=True 不跑启动 DDL；
3) run_async 复用宿主 app（不再 create_app）；
4) lazy_check_periodic 当日持久化标记防重启重跑；
5) generate_warnings 批量化（40 居民 SQL 不随人线性增长）且结果/Todo 正确。
"""
from contextlib import contextmanager
from datetime import date, timedelta

from sqlalchemy import event, text

from models import db


def _schema_version():
    from app import SCHEMA_COMPAT_VERSION
    return SCHEMA_COMPAT_VERSION


@contextmanager
def _sql_trace(app):
    stmts = []
    with app.app_context():
        eng = db.engine
        def _before(conn, cursor, statement, parameters, context, executemany):
            stmts.append(statement)
        event.listen(eng, 'before_cursor_execute', _before)
        try:
            yield stmts
        finally:
            event.remove(eng, 'before_cursor_execute', _before)


def test_schema_version_gate_skips_ddl_but_heals_missing_resident_columns(
        isolated_app_factory, monkeypatch):
    app = isolated_app_factory()
    with app.app_context():
        assert int(db.session.execute(text('PRAGMA user_version')).scalar() or 0) == _schema_version()

    import utils.schema_ensure as se
    calls = []
    orig = se.ensure_columns
    def sponged(*a, **kw):
        calls.append(a[0] if a else '?')
        return orig(*a, **kw)
    monkeypatch.setattr(se, 'ensure_columns', sponged)

    from app import create_app
    app2 = create_app()
    assert calls == [], 'schema 版本一致时不应重复 ensure_columns：%r' % calls

    # 模拟旧库缺失 residents 兼容列：轻量探针失败 → 必须重跑 DDL 自愈
    with app2.app_context():
        db.session.execute(text('ALTER TABLE residents DROP COLUMN ext_data'))
        db.session.commit()
    app3 = create_app()
    assert 'residents' in calls and len(calls) > 5
    with app3.app_context():
        cols = {row[1] for row in db.session.execute(text('PRAGMA table_info(residents)')).fetchall()}
        assert 'ext_data' in cols
        assert int(db.session.execute(text('PRAGMA user_version')).scalar() or 0) == _schema_version()


def test_skip_startup_hooks_skips_startup_ddl(isolated_app_factory, monkeypatch, tmp_path):
    import config
    from config import Config
    fresh_db = tmp_path / 'fresh_skip.db'
    monkeypatch.setattr(Config, 'SQLALCHEMY_DATABASE_URI',
                        f'sqlite:///{fresh_db}?check_same_thread=False')
    monkeypatch.setattr(config, 'DB_PATH', str(fresh_db))
    import utils.schema_ensure as se
    calls = []
    orig = se.ensure_columns
    monkeypatch.setattr(se, 'ensure_columns', lambda *a, **kw: calls.append(a) or orig(*a, **kw))
    from app import create_app
    app = create_app(skip_startup_hooks=True)
    assert calls == []
    with app.app_context():
        # create_all 兜底建齐模型列
        cols = {row[1] for row in db.session.execute(text('PRAGMA table_info(residents)')).fetchall()}
        assert {'flow_status', 'ext_data', 'source'} <= cols


def test_run_async_reuses_host_app(isolated_app_factory, monkeypatch):
    app = isolated_app_factory()
    import app as app_module
    def must_not_create(*a, **kw):
        raise AssertionError('run_async 不应在 app 上下文中再次 create_app')
    monkeypatch.setattr(app_module, 'create_app', must_not_create)
    from utils.async_tasks import create_task, run_async, get_task
    import time

    def worker(task_id, **kw):
        from utils.async_tasks import _update
        from models import db as _db
        _update(task_id, status='done', progress=100, result_summary='复用 app 成功')
        _db.session.commit()

    with app.app_context():
        t = create_task('test_reuse', 'tester', '复用 app 测试')
        db.session.commit()
        assert run_async('test_reuse', t.task_id, worker) is True
        for _ in range(100):
            db.session.expire_all()
            row = get_task(t.task_id)
            if row and row.status == 'done':
                break
            time.sleep(0.02)
        assert get_task(t.task_id).status == 'done'
        assert get_task(t.task_id).result_summary == '复用 app 成功'


def test_lazy_check_periodic_daily_marker(isolated_app_factory, monkeypatch):
    app = isolated_app_factory()
    import utils.async_tasks as at
    scheduled = []
    monkeypatch.setattr(at, 'run_async',
                        lambda task_type, task_id, fn, *a, **kw: scheduled.append((task_type, task_id)) or True)
    with app.app_context():
        at.lazy_check_periodic()
        at.lazy_check_periodic()
        at.lazy_check_periodic()
    assert len(scheduled) == 1, '同一自然日重启/重触发不应重复建 lazy_check 任务：%r' % scheduled


def test_generate_warnings_batched_sql(isolated_app_factory):
    from models import Resident, SubsidyProject, SubsidyRecord, WarnRecord, TodoItem
    from utils.warn_service import generate_warnings
    app = isolated_app_factory()
    with app.app_context():
        today = date.today()
        residents = []
        for i in range(40):
            bd = date(today.year - (82 if i % 2 == 0 else 70), today.month, min(today.day, 28))
            r = Resident(name='预警居民%02d' % i, birth_date=bd, status='normal', flow_status='常住')
            residents.append(r)
        db.session.add_all(residents)
        db.session.flush()
        p_cycle = SubsidyProject(name='高龄津贴', project_type='高龄津贴', cycle='月',
                                 status='启用')
        p_age = SubsidyProject(name='年龄上限项目', project_type='高龄津贴', cycle='一次性',
                               age_max=80, status='启用')
        p_stop = SubsidyProject(name='停用项目', project_type='高龄津贴', cycle='月',
                                status='停用')
        db.session.add_all([p_cycle, p_age, p_stop])
        db.session.flush()
        old = today - timedelta(days=50)
        for i, r in enumerate(residents):
            db.session.add(SubsidyRecord(resident_id=r.id, project_id=p_cycle.id,
                                         issue_date=old, period=old.strftime('%Y-%m'),
                                         amount=100, source='normal', status='正常'))
            if i % 2 == 0:
                db.session.add(SubsidyRecord(resident_id=r.id, project_id=p_age.id,
                                             issue_date=today - timedelta(days=3),
                                             period=today.strftime('%Y-%m'), amount=100,
                                             source='normal', status='正常'))
            if i < 5:
                db.session.add(SubsidyRecord(resident_id=r.id, project_id=p_stop.id,
                                             issue_date=today - timedelta(days=2),
                                             period=today.strftime('%Y-%m'), amount=100,
                                             source='normal', status='正常'))
        db.session.commit()

        with _sql_trace(app) as stmts:
            res = generate_warnings()
        # 40 居民 × 3 项目：周期 40 条 + 年龄 20 条 + 停发 5 条 = 65 条；SQL 必须远小于人数
        assert res['new'] == 65, res
        assert len(stmts) <= 20, 'generate_warnings 仍有 N+1：%d 条 SQL' % len(stmts)
        assert WarnRecord.query.filter_by(status='未处置').count() == 65
        todos = TodoItem.query.filter_by(todo_type='warn', status='todo').all()
        assert len(todos) == 65
        # 幂等复跑
        assert generate_warnings()['new'] == 0
