# -*- coding: utf-8 -*-
"""tests/test_242_quick_search_perf.py - Patch 242 quick-search candidate/budget guards."""
import os
import time

from sqlalchemy import event, text

from models import db, Resident
from utils.crypto import key_holder, generate_salt, sha256_hash, sha256_prefix_hash


def _prepare_residents(app, n=140):
    with app.app_context():
        key_holder.lock()
        key_holder.initialize('patch242-key', salt=generate_salt(), iterations=1000)
        for i in range(n):
            idc = '4502251990' + '%08d' % (3000 + i)
            phone = '137%08d' % (5000 + i)
            db.session.add(Resident(
                name='QS%03d' % i, status='normal',
                id_card=None, id_card_enc=key_holder.encrypt(idc),
                id_card_hash=sha256_hash(idc),
                id_card_prefix_hash=sha256_prefix_hash(idc[:6], 6),
                phone=None, phone_enc=key_holder.encrypt(phone),
                phone_hash=sha256_hash(phone),
                phone_prefix_hash=sha256_prefix_hash(phone[:6], 6),
                birth_date=None,
            ))
        db.session.commit()
        from utils.resident_search_index import rebuild_resident_search_index
        assert rebuild_resident_search_index()['ready'] is True


def test_quick_search_verify_budget_and_single_candidate_query(isolated_app_factory, monkeypatch):
    app = isolated_app_factory()
    _prepare_residents(app, 140)
    import utils.resident_profile360 as p360
    calls = {'verify': 0}

    def never_match(resident, token):
        calls['verify'] += 1
        return False

    monkeypatch.setattr(p360, '_matches_fuzzy_digit_token', never_match)
    stmts = []
    with app.app_context():
        eng = db.engine
        def _before(conn, cursor, statement, parameters, context, executemany):
            stmts.append(statement)
        event.listen(eng, 'before_cursor_execute', _before)
        try:
            c = app.test_client()
            with c.session_transaction() as s:
                s['user_id'] = 1
            t = time.perf_counter()
            r = c.get('/resident/api/quick-search?q=1990')
            elapsed = (time.perf_counter() - t) * 1000
        finally:
            event.remove(eng, 'before_cursor_execute', _before)
    assert r.status_code == 200
    d = r.get_json()
    assert d['success'] is True
    assert calls['verify'] <= p360.MAX_FUZZY_VERIFY_PER_REQUEST
    assert calls['verify'] > 0
    # one LIKE candidate query + one candidate rows query (no id list + second IN query)
    cand_selects = [s for s in stmts if 'FROM residents' in s and 'residents.id IN' in s]
    assert len(cand_selects) <= 1, 'candidate rows should be fetched once, got %d' % len(cand_selects)
    assert elapsed < 1500


def test_quick_search_frontend_debounce_and_abort_contract():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    js = open(os.path.join(root, 'static', 'js', 'components', 'global_search_360.js'),
              encoding='utf-8').read()
    assert 'AbortController' in js
    assert '}, 300);' in js
    assert '}, 200);' not in js
    assert "err.name === 'AbortError'" in js
