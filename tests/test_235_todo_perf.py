# -*- coding: utf-8 -*-
"""tests/test_235_todo_perf.py — Patch 235 待办性能回归守卫。

覆盖：
1) /todo/ 页面只读：高居民数下 SQL 少、耗时低，不再触发自动巡检/写待办；
2) 自动巡检批量化：00k 级居民生成生日/年龄待办时 SQL 条数受控、幂等；
3) 60 岁常规年龄提醒的批量候选口径不变；
4) 模型/迁移 m055 索引：全新库 create_all 建齐、旧库迁移幂等。
"""
import importlib.util
import os
import sqlite3
import time
from contextlib import contextmanager
from datetime import date, timedelta

from sqlalchemy import event

from models import db, Resident, TodoItem


@contextmanager
def _sql_counter(app):
    cnt = {'n': 0}
    with app.app_context():
        eng = db.engine

        def _before(conn, cursor, statement, parameters, context, executemany):
            cnt['n'] += 1

        event.listen(eng, 'before_cursor_execute', _before)
        try:
            yield cnt
        finally:
            event.remove(eng, 'before_cursor_execute', _before)


def _login(client):
    with client.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = 'admin'


def _bulk_residents(n, birthday=None):
    rows = []
    for i in range(n):
        rows.append({
            'name': '压测居民%05d' % i,
            'status': 'normal',
            'flow_status': '常住',
            'birth_date': birthday,
        })
    db.session.bulk_insert_mappings(Resident, rows)


def test_m055_migration_idempotent_and_model_indexes(tmp_path, isolated_app_factory):
    # 1) 全新库：模型声明即建齐 3 个索引
    app = isolated_app_factory()
    with app.app_context():
        names = {row[1] for row in db.session.execute(
            db.text("PRAGMA index_list('todo_items')")).fetchall()}
        assert {'ix_todo_items_type_related', 'ix_todo_items_status_remind',
                'ix_todo_items_created_at'} <= names

    # 2) 旧库（无索引）跑 m055 幂等
    legacy = tmp_path / 'legacy_todo.db'
    conn = sqlite3.connect(str(legacy))
    conn.executescript(
        "CREATE TABLE todo_items (id INTEGER PRIMARY KEY, title VARCHAR(100), "
        "todo_type VARCHAR(50), status VARCHAR(20), remind_time DATETIME, "
        "related_id INTEGER, created_at DATETIME);"
    )
    conn.commit()
    conn.close()
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    spec = importlib.util.spec_from_file_location(
        'm055_todo_indexes', os.path.join(root, 'scripts', 'migrations', 'm055_todo_indexes.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    first = mod.migrate(str(legacy))
    assert len(first['created']) == 3 and not first['skipped']
    second = mod.migrate(str(legacy))
    assert not second['created'] and len(second['skipped']) == 3
    conn = sqlite3.connect(str(legacy))
    names = {row[1] for row in conn.execute("PRAGMA index_list('todo_items')")}
    conn.close()
    assert {'ix_todo_items_type_related', 'ix_todo_items_status_remind',
            'ix_todo_items_created_at'} <= names


def _window_birthday(today, days=2, age=30):
    target = today + timedelta(days=days)
    return date(target.year - age, target.month, target.day)


def test_todo_page_is_read_only_and_constant_sql(isolated_app_factory):
    app = isolated_app_factory()
    today = date.today()
    # 生日在 2 天后（确保落在默认 7 天窗口内）
    birth = _window_birthday(today)
    with app.app_context():
        _bulk_residents(1500, birthday=birth)
        db.session.commit()

    client = app.test_client()
    _login(client)
    with _sql_counter(app) as cnt:
        t0 = time.perf_counter()
        resp = client.get('/todo/', headers={'X-SPA-Fragment': '1'})
        elapsed_ms = (time.perf_counter() - t0) * 1000
    assert resp.status_code == 200
    # 只读：不触发自动巡检，不产生任何待办
    assert cnt['n'] <= 10, 'GET /todo/ SQL 条数应恒定且远小于 N：%d' % cnt['n']
    assert elapsed_ms < 800, 'GET /todo/ 不应随居民数线性变慢：%.0fms' % elapsed_ms
    with app.app_context():
        assert TodoItem.query.count() == 0


def test_run_auto_reminders_batched_sql_and_idempotent(isolated_app_factory):
    from routes.todo import run_auto_reminders
    app = isolated_app_factory()
    today = date.today()
    birth = _window_birthday(today)
    with app.app_context():
        _bulk_residents(1200, birthday=birth)
        db.session.commit()
        with _sql_counter(app) as cnt:
            t0 = time.perf_counter()
            stats = run_auto_reminders(today=today)
            elapsed_ms = (time.perf_counter() - t0) * 1000
        assert stats.get('birthday') == 1200
        assert cnt['n'] <= 35, '批量巡检 SQL 条数应远小于居民数：%d' % cnt['n']
        assert elapsed_ms < 3000, '1200 居民批量巡检过慢：%.0fms' % elapsed_ms
        assert TodoItem.query.filter_by(todo_type='birthday').count() == 1200

        # 幂等：同日重跑不新增、不写库
        with _sql_counter(app) as cnt2:
            stats2 = run_auto_reminders(today=today)
        assert stats2.get('birthday') == 0
        assert cnt2['n'] <= 20
        assert TodoItem.query.filter_by(todo_type='birthday').count() == 1200


def test_age_60_batch_window_and_yearly_dedup(isolated_app_factory):
    from routes.todo import check_age_reminders
    app = isolated_app_factory()
    today = date(2026, 6, 15)
    with app.app_context():
        soon = Resident(name='将满60', status='normal', birth_date=date(1966, 6, 20))
        later = Resident(name='超窗口', status='normal', birth_date=date(1966, 7, 20))
        old_done = Resident(name='去年已提醒', status='normal', birth_date=date(1966, 6, 18))
        db.session.add_all([soon, later, old_done])
        db.session.flush()
        # 去年已有一条 age_reminder：跨年不阻塞今年新提醒（口径同原实现）
        db.session.add(TodoItem(
            title='去年已提醒 年满59岁', todo_type='age_reminder',
            status='done', related_id=old_done.id,
            created_at=datetime_prev_year(today),
        ))
        db.session.commit()
        check_age_reminders(today=today)
        rows = TodoItem.query.filter_by(todo_type='age_reminder').all()
        by_rid = {}
        for r in rows:
            by_rid.setdefault(r.related_id, []).append(r)
        assert len(by_rid.get(soon.id, [])) == 1
        assert '年满60岁(办理养老退休)' in by_rid[soon.id][0].title
        assert later.id not in by_rid
        assert len(by_rid.get(old_done.id, [])) == 2  # 去年 done + 今年新增
        # 当年内重跑不重复
        check_age_reminders(today=today)
        assert TodoItem.query.filter_by(todo_type='age_reminder', related_id=soon.id).count() == 1


def datetime_prev_year(today):
    from datetime import datetime
    return datetime(today.year - 1, 6, 1)
