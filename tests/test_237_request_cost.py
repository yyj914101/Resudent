# -*- coding: utf-8 -*-
"""tests/test_237_request_cost.py — Patch 237 全局请求固定成本守卫。

覆盖：静态资源 0 SQL；渲染页复用 g.current_user（不再重复查 User）；
连接池 16+16；SQLite PRAGMA（cache_size/temp_store/mmap_size）；JSON 中文直出。
"""
import time
from contextlib import contextmanager

from sqlalchemy import text

from models import db


@contextmanager
def _sql_trace(app):
    stmts = []
    with app.app_context():
        eng = db.engine
        def _before(conn, cursor, statement, parameters, context, executemany):
            stmts.append(statement)
        from sqlalchemy import event
        event.listen(eng, 'before_cursor_execute', _before)
        try:
            yield stmts
        finally:
            event.remove(eng, 'before_cursor_execute', _before)


def test_static_request_issues_zero_sql(isolated_app_factory):
    app = isolated_app_factory()
    client = app.test_client()
    with _sql_trace(app) as stmts:
        r1 = client.get('/static/css/tokens.css')
    assert r1.status_code == 200 and stmts == []
    with client.session_transaction() as sess:
        sess['user_id'] = 1
    with _sql_trace(app) as stmts:
        r2 = client.get('/static/js/spa.js')
    assert r2.status_code == 200 and stmts == [], '登录态静态资源不应查 User：%r' % stmts


def test_rendered_fragment_reuses_current_user(isolated_app_factory):
    app = isolated_app_factory()
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = 1
    with _sql_trace(app) as stmts:
        r = client.get('/todo/', headers={'X-SPA-Fragment': '1'})
    assert r.status_code == 200
    user_selects = [s for s in stmts if 'from users' in s.lower()]
    assert len(user_selects) == 1, '单次渲染应只查一次 User，实际 %d 条：%r' % (
        len(user_selects), user_selects)


def test_engine_pool_and_sqlite_pragmas(isolated_app_factory):
    app = isolated_app_factory()
    with app.app_context():
        pool = db.engine.pool
        assert pool.size() == 16
        assert getattr(pool, '_max_overflow', None) == 16
        assert db.session.execute(text('PRAGMA cache_size')).scalar() == -32768
        assert db.session.execute(text('PRAGMA temp_store')).scalar() == 2
        mmap = db.session.execute(text('PRAGMA mmap_size')).scalar()
        assert mmap and int(mmap) > 0


def test_json_utf8_no_ascii_escape(isolated_app_factory):
    app = isolated_app_factory()
    assert app.json.ensure_ascii is False
    dumped = app.json.dumps({'x': '中文测试'})
    assert '中文测试' in dumped and '\\u' not in dumped
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = 1
    resp = client.get('/todo/api/types')
    assert resp.status_code == 200
    raw = resp.get_data()
    assert '日常工作'.encode('utf-8') in raw
    assert b'\\u65e5' not in raw
