# -*- coding: utf-8 -*-
"""tests/test_236_unlock_index_async.py — Patch 236 解锁索引重建异步化/批量化守卫。

覆盖：
1) 批量重建 token 集合与旧 ORM 口径逐项一致（含短号 marker / 无证件居民）、SQL 数受控；
2) 状态缓存：重复 status 查询不重复 NOT EXISTS 全表扫；批量删 token 后缓存立即失效；
3) 后台调度：立即返回 building、重入不并发、完成后 ready；
4) 解锁路由走调度器（不阻塞请求）；
5) 启动器解锁超时放宽到 120s + 分阶段日志落盘。
"""
import inspect
import threading
import time
from contextlib import contextmanager

from sqlalchemy import event

from models import db, Resident, ResidentSearchIndexState, ResidentSearchToken
from utils.crypto import key_holder, generate_salt
import utils.resident_search_index as rsi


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


def _make_residents(n=120):
    """建 n 个居民：含完整证件、短号（marker）、无证件三类样本。"""
    rows = []
    for i in range(n):
        if i % 20 == 19:
            rows.append(Resident(name='无证件%03d' % i, status='normal'))
        elif i % 20 == 18:
            rows.append(Resident(
                name='短号%03d' % i, status='normal',
                id_card_enc=key_holder.encrypt('123'),
                id_card_hash='h%d' % i,
            ))
        else:
            idc = '5113241987' + '%08d' % i
            phone = '138%08d' % i
            rows.append(Resident(
                name='居民%03d' % i, status='normal',
                id_card=None,
                id_card_enc=key_holder.encrypt(idc),
                id_card_hash='id%d' % i,
                phone_enc=key_holder.encrypt(phone),
            ))
    db.session.add_all(rows)
    db.session.commit()
    return len(rows)


def test_rebuild_batched_matches_token_semantics(isolated_app_factory):
    app = isolated_app_factory()
    with app.app_context():
        key_holder.lock()
        key_holder.initialize('patch236-key', salt=generate_salt(), iterations=1000)
        _make_residents(120)
        before = {
            (t.resident_id, t.field, t.token_hash)
            for t in ResidentSearchToken.query.all()
        }
        assert before, '造数阶段应由 before_flush 维护 token'
        db.session.query(ResidentSearchToken).delete(synchronize_session=False)
        db.session.query(ResidentSearchIndexState).delete(synchronize_session=False)
        db.session.commit()

        with _sql_counter(app) as cnt:
            result = rsi.rebuild_resident_search_index()
        after = {
            (t.resident_id, t.field, t.token_hash)
            for t in ResidentSearchToken.query.all()
        }
        assert result['ready'] is True
        assert after == before, '批量重建 token 集合必须与原实现逐项一致'
        assert result['tokens'] == len(before)
        assert result['indexed'] == 120 - 6  # 6 个无证件居民不产生 token
        # 120 居民应走分批 executemany，SQL 次数远小于 token 行数
        assert cnt['n'] <= 20, '重建 SQL 次数异常偏高：%d' % cnt['n']


def test_status_cache_skips_repeat_scan_and_invalidates_on_delete(isolated_app_factory):
    app = isolated_app_factory()
    with app.app_context():
        key_holder.lock()
        key_holder.initialize('patch236-cache-key', salt=generate_salt(), iterations=1000)
        _make_residents(40)
        assert rsi.rebuild_resident_search_index()['ready'] is True

        with _sql_counter(app) as cnt:
            for _ in range(5):
                st = rsi.resident_search_index_status()
                assert st['ready'] is True and st['reason'] == 'ready'
        assert cnt['n'] <= 3, '状态缓存未生效：5 次查询触发 %d 条 SQL' % cnt['n']

        # 外部误删全部 token（ORM bulk delete）→ 事件失效缓存 → 立即判定 incomplete
        db.session.query(ResidentSearchToken).delete(synchronize_session=False)
        db.session.commit()
        lost = rsi.resident_search_index_status()
        assert lost['ready'] is False
        assert lost['reason'] == 'incomplete'
        assert '尚未就绪' in lost['message']

        # 再次重建恢复 ready
        assert rsi.rebuild_resident_search_index()['ready'] is True
        assert rsi.resident_search_index_status()['ready'] is True


def test_schedule_build_runs_in_background_and_dedups(isolated_app_factory, monkeypatch):
    app = isolated_app_factory()
    with app.app_context():
        key_holder.lock()
        key_holder.initialize('patch236-bg-key', salt=generate_salt(), iterations=1000)
        _make_residents(60)
        db.session.query(ResidentSearchToken).delete(synchronize_session=False)
        db.session.query(ResidentSearchIndexState).delete(synchronize_session=False)
        db.session.commit()

        orig = rsi.rebuild_resident_search_index
        gate = threading.Event()
        calls = []

        def slow_rebuild():
            calls.append(1)
            gate.wait(5)
            return orig()

        monkeypatch.setattr(rsi, 'rebuild_resident_search_index', slow_rebuild)
        t0 = time.perf_counter()
        first = rsi.schedule_resident_search_index_build(app, background=True)
        assert time.perf_counter() - t0 < 1.0
        assert first.get('building') is True
        first_thread = rsi._BUILD_STATE['thread']
        assert first_thread is not None and first_thread.is_alive()

        # 构建中状态短路由：不再跑全表检查
        mid = rsi.resident_search_index_status()
        assert mid['ready'] is False and mid.get('building') is True
        # 重入调度：不启动第二个线程
        second = rsi.schedule_resident_search_index_build(app, background=True)
        assert second.get('building') is True
        assert rsi._BUILD_STATE['thread'] is first_thread
        gate.set()
        assert rsi.wait_for_search_index_build(timeout=15) is True
        assert len(calls) == 1
        db.session.remove()
        done = rsi.resident_search_index_status()
        assert done['ready'] is True
        assert not done.get('building')


def test_unlock_route_uses_scheduler_not_sync_build(isolated_app_factory, monkeypatch):
    app = isolated_app_factory()
    calls = []

    def fake_schedule(application=None, background=None):
        calls.append(application)
        return {'ready': False, 'reason': 'incomplete',
                'message': '身份证及手机号片段索引尚未就绪', 'building': True}

    monkeypatch.setattr(rsi, 'schedule_resident_search_index_build', fake_schedule)
    from utils.crypto import bootstrap_token
    with app.app_context():
        key_holder.lock()
    tok = bootstrap_token.issue()
    client = app.test_client()
    t0 = time.perf_counter()
    resp = client.get('/auth/bootstrap-key', query_string={'token': tok, 'password': 'TestPass123'})
    assert resp.status_code == 200
    assert resp.get_json()['success'] is True
    assert len(calls) == 1 and calls[0] is app
    assert time.perf_counter() - t0 < 2.0


def test_launcher_bootstrap_timeout_and_stage_log(tmp_path, monkeypatch):
    import launcher
    assert launcher.BOOTSTRAP_KEY_TIMEOUT_SECONDS >= 60
    sig = inspect.signature(launcher.request_bootstrap_key)
    assert sig.parameters['timeout'].default == launcher.BOOTSTRAP_KEY_TIMEOUT_SECONDS

    log_path = tmp_path / 'launcher_startup.log'
    monkeypatch.setenv('SHUCUN_LAUNCH_LOG_PATH', str(log_path))
    bridge = object.__new__(launcher.LauncherWebBridge)
    bridge.port = 5000
    bridge.sync_cfg = {'role': 'standalone'}
    bridge.app_dir = str(tmp_path)
    monkeypatch.setattr(launcher, 'is_port_open', lambda *a, **kw: True)
    monkeypatch.setattr(launcher, 'request_key_status',
                        lambda port: {'unlocked': False, 'initialized': False})
    monkeypatch.setattr(launcher, 'request_bootstrap_token', lambda port: 'tok')
    monkeypatch.setattr(launcher, 'request_bootstrap_key',
                        lambda port, tok, pwd: (True, 'ok'))
    monkeypatch.setattr(bridge, '_navigate_in_window', lambda url: True)

    res = bridge.unlock_and_start('TestPass123')
    assert res['ok'] is True
    text = log_path.read_text(encoding='utf-8')
    for stage in ('unlock_begin', 'service_port_already_open', 'key_status',
                  'bootstrap_token_ok', 'bootstrap_key_result', 'navigate_after_unlock'):
        assert stage in text, '缺少启动器阶段日志：%s' % stage
