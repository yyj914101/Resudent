# -*- coding: utf-8 -*-
"""tests/test_241_resident_perf.py - Patch 241 resident endpoints performance guards."""
import importlib.util
import os
import sqlite3
import time
from contextlib import contextmanager

from sqlalchemy import event, text

from models import db, Resident, ResidentTag
from utils.crypto import key_holder, generate_salt, sha256_hash, sha256_prefix_hash
from utils.resident_flow import FLOW_IN, FLOW_OUT, FLOW_RESIDENT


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


def _load_m056():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(root, 'scripts', 'migrations', 'm056_resident_perf_indexes.py')
    spec = importlib.util.spec_from_file_location('m056_resident_perf_indexes', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_m056_indexes_idempotent_and_model_sync(tmp_path, isolated_app_factory):
    app = isolated_app_factory()
    with app.app_context():
        names = {row[1] for row in db.session.execute(text("PRAGMA index_list('residents')")).fetchall()}
        assert {
            'ix_residents_household_rel', 'ix_residents_status_flow',
            'ix_residents_id_card_prefix_hash', 'ix_residents_phone_prefix_hash',
            'idx_resident_id_card', 'idx_resident_name_group',
        } <= names
        assert 'ix_residents_name' not in names and 'ix_residents_id_card' not in names

    legacy = tmp_path / 'legacy_res.db'
    conn = sqlite3.connect(str(legacy))
    conn.executescript(
        "CREATE TABLE residents (id INTEGER PRIMARY KEY, name VARCHAR(50), id_card VARCHAR(18), "
        "household_code VARCHAR(50), relationship VARCHAR(50), status VARCHAR(20), "
        "flow_status VARCHAR(10), id_card_prefix_hash VARCHAR(64), phone_prefix_hash VARCHAR(64), "
        "village_group VARCHAR(50));"
        "CREATE INDEX idx_resident_id_card ON residents(id_card);"
        "CREATE INDEX idx_resident_name_group ON residents(name, village_group);"
        "CREATE INDEX ix_residents_id_card ON residents(id_card);"
        "CREATE INDEX ix_residents_name ON residents(name);"
    )
    conn.commit()
    conn.close()
    m056 = _load_m056()
    first = m056.migrate(str(legacy))
    assert len(first['created']) == 4
    assert set(first['dropped']) == {'ix_residents_id_card', 'ix_residents_name'}
    second = m056.migrate(str(legacy))
    assert not second['created'] and not second['dropped'] and len(second['skipped']) == 4
    conn = sqlite3.connect(str(legacy))
    names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    conn.close()
    assert {'ix_residents_household_rel', 'ix_residents_status_flow',
            'ix_residents_id_card_prefix_hash', 'ix_residents_phone_prefix_hash'} <= names
    assert 'ix_residents_id_card' not in names and 'ix_residents_name' not in names


def test_resident_stats_single_aggregate_and_values(isolated_app_factory):
    app = isolated_app_factory()
    with app.app_context():
        rows = [
            Resident(name='A', status='normal', flow_status=FLOW_RESIDENT, household_code='H1',
                     gender='m', village_group='g1', id_card_invalid=False),
            Resident(name='B', status='normal', flow_status=FLOW_IN, household_code='H1',
                     gender='f', village_group='g1', id_card_invalid=False),
            Resident(name='C', status='normal', flow_status=FLOW_OUT, household_code='H2',
                     gender='f', village_group='g1', id_card_invalid=False),
            Resident(name='D', status='deceased', flow_status=FLOW_RESIDENT, household_code='H3',
                     gender='m', village_group='g2', id_card_invalid=True),
            Resident(name='E', status='moved_out', flow_status=FLOW_RESIDENT, household_code='H4',
                     gender='m', village_group='g2', id_card_invalid=False),
        ]
        db.session.add_all(rows)
        db.session.commit()
    c = app.test_client()
    with c.session_transaction() as s:
        s['user_id'] = 1
    with _sql_counter(app) as cnt:
        r = c.get('/resident/api/stats')
    assert r.status_code == 200
    d = r.get_json()['data']
    assert d['total_all'] == 5
    assert d['active_count'] == 2
    assert d['household_count'] == 1
    assert d['inflow_count'] == 1
    assert d['deceased_count'] == 1
    assert d['moved_out_count'] == 2
    assert d['inactive_count'] == 3
    assert d['id_card_error_count'] == 1
    assert cnt['n'] <= 10, 'stats SQL should be aggregated, got %d' % cnt['n']


def test_household_summary_lightweight_row_and_page(isolated_app_factory):
    app = isolated_app_factory()
    with app.app_context():
        rows = []
        for i in range(40):
            rows.append(Resident(
                name='R%02d' % i, household_code='H%03d' % (i // 3),
                relationship='head' if i % 3 == 0 else 'member',
                gender='m', birth_date=None, status='normal', flow_status=FLOW_RESIDENT,
                village_group='g1', grid='', address='', household_property='',
                household_name='N%02d' % i,
            ))
        db.session.add_all(rows)
        db.session.commit()
    c = app.test_client()
    with c.session_transaction() as s:
        s['user_id'] = 1
    with _sql_counter(app) as cnt:
        t = time.perf_counter()
        r = c.get('/resident/api/household-summary?page=2&limit=5')
        elapsed = (time.perf_counter() - t) * 1000
    assert r.status_code == 200
    d = r.get_json()['data']
    assert d['total_persons'] == 40 and d['total_households'] == 14
    assert d['pages'] == 3 and len(d['data']) == 5 and d['page'] == 2
    assert cnt['n'] <= 3, 'household summary should be one SQL, got %d' % cnt['n']
    assert elapsed < 800


def test_token_sensitive_search_narrows_candidates(isolated_app_factory, monkeypatch):
    app = isolated_app_factory()
    with app.app_context():
        key_holder.lock()
        key_holder.initialize('patch241-key', salt=generate_salt(), iterations=1000)
        target = None
        for i in range(30):
            idc = '4502251960' + '%08d' % (1000 + i)
            phone = '139%08d' % (2000 + i)
            r = Resident(
                name='S%02d' % i, status='normal', flow_status=FLOW_RESIDENT,
                id_card=None, id_card_enc=key_holder.encrypt(idc),
                id_card_hash=sha256_hash(idc),
                id_card_prefix_hash=sha256_prefix_hash(idc[:6], 6),
                phone=None, phone_enc=key_holder.encrypt(phone),
                phone_hash=sha256_hash(phone),
                phone_prefix_hash=sha256_prefix_hash(phone[:6], 6),
            )
            db.session.add(r)
            if i == 17:
                target = idc
        db.session.commit()
        from utils.resident_search_index import rebuild_resident_search_index
        assert rebuild_resident_search_index()['ready'] is True
        calls = {'n': 0}
        orig = key_holder.decrypt

        def counted(cipher):
            calls['n'] += 1
            return orig(cipher)

        monkeypatch.setattr(key_holder, 'decrypt', counted)
        c = app.test_client()
        with c.session_transaction() as s:
            s['user_id'] = 1
        resp = c.get('/resident/api/list?page=1&limit=15&id_card=' + target[-8:])
        d = resp.get_json()['data']
        assert resp.status_code == 200
        assert d['total'] == 1 and len(d['data']) == 1
        assert d['data'][0]['name'] == 'S17'
        assert calls['n'] <= 12, 'token narrowing should avoid decrypting all bucket rows, decrypt=%d' % calls['n']
