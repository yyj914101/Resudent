# -*- coding: utf-8 -*-
"""tests/test_238_dashboard_stats_perf.py — Patch 238 首页统计聚合/缓存/单飞/轮询守卫。"""
import os
import threading
import time
from contextlib import contextmanager
from datetime import date

from sqlalchemy import event, text

from models import db, Resident, MedicalInsurance, Mediation


@contextmanager
def _sql_counter(app):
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


def _seed(app):
    with app.app_context():
        rows = []
        for i in range(160):
            rows.append(Resident(
                name='居民%03d' % i, household_code='H%03d' % (i // 4),
                gender='男' if i % 2 == 0 else '女',
                birth_date=date(1960 + i % 30, 1, 1),
                village_group='第%d组' % (i % 4 + 1),
                household_property='一般农户' if i % 3 else '脱贫户',
                household_type='农业户口', nation='汉族' if i % 5 else '壮族',
                status='normal', flow_status='常住',
            ))
        db.session.add_all(rows)
        db.session.add(Mediation(case_no='C001', status='closed'))
        db.session.add(Mediation(case_no='C002', status='open'))
        for i in range(60):
            db.session.add(MedicalInsurance(
                resident_id=i + 1, payment_year=2026,
                insurance_type='居民医保', village_group='第%d组' % (i % 4 + 1),
                is_paid='是' if i % 3 else '否', is_state_paid='是' if i % 2 else '否',
                is_deductible='是' if i % 4 == 0 else '否',
            ))
        db.session.commit()


def test_dashboard_stats_sql_aggregation_and_payload_cache(isolated_app_factory):
    from utils import agg_cache
    from utils.agg_cache import get_dashboard_counts
    app = isolated_app_factory()
    _seed(app)
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = 1
    agg_cache.invalidate()

    # 第一次：预热 counts + payload
    r1 = client.get('/dashboard/api/dashboard/stats')
    assert r1.status_code == 200
    d1 = r1.get_json()['data']
    assert d1['total_population'] == 160
    assert d1['group_stats'] and len(d1['group_stats']) == 4
    assert d1['closure_rate'] == 50.0
    assert d1['medical_total'] == 60 and d1['medical_paid'] == 40
    assert d1['medical_group_stats']

    # 热缓存（counts 与 payload 都命中）：当前用户查询 + 4 条数据指纹探测
    with _sql_counter(app) as stmts:
        r2 = client.get('/dashboard/api/dashboard/stats')
    assert r2.status_code == 200
    assert len(stmts) <= 7, '热路径 SQL 应仅为 User+数据指纹：%d 条' % len(stmts)
    assert r2.get_json()['data']['group_stats'] == d1['group_stats']

    # 仅清 payload 缓存（保留 counts 缓存）：测量实时部分 SQL 已聚合
    key = agg_cache.make_key('dashboard', 'stats_payload')
    with agg_cache._lock:
        agg_cache._store.pop(key, None)
    with _sql_counter(app) as stmts:
        r3 = client.get('/dashboard/api/dashboard/stats')
    assert r3.status_code == 200
    # 1 条 User + 实时部分：分组1 + 纠纷1 + 医保年度1 + 医保汇总1 + 医保分组1 + 户属性/户口1 + 民族1 + dict 2 ≈ ≤14
    assert len(stmts) <= 20, '实时部分 SQL 未聚合到位：%d 条' % len(stmts)
    assert r3.get_json()['data']['medical_paid_rate'] == d1['medical_paid_rate']


def test_agg_cache_get_or_compute_single_flight():
    from utils import agg_cache
    agg_cache.invalidate()
    key = agg_cache.make_key('test', 'single_flight')
    calls = []
    guard = threading.Lock()

    def _compute():
        with guard:
            calls.append(1)
        time.sleep(0.25)
        return {'v': 42}

    results = []
    def _worker():
        results.append(agg_cache.get_or_compute(key, _compute, ttl=5))

    threads = [threading.Thread(target=_worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(calls) == 1, '单飞失败，计算次数=%d' % len(calls)
    assert all(x == {'v': 42} for x in results)
    agg_cache.invalidate()


def test_dashboard_and_screen_poll_respect_visibility():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    js = open(os.path.join(root, 'static', 'js', 'pages', 'dashboard.js'), encoding='utf-8').read()
    assert 'document.hidden' in js
    tpl = open(os.path.join(root, 'templates', 'screen', 'screen.html'), encoding='utf-8').read()
    assert 'document.hidden' in tpl
