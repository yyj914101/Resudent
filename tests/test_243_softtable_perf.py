# -*- coding: utf-8 -*-
"""tests/test_243_softtable_perf.py - Patch 243 softtable list two-stage decode guards."""
import json
import os
import time

from models import db
from models.dynamic_table import DynamicTable, DynamicField, DynamicRecord
from utils.crypto import key_holder, generate_salt


def _seed_soft_table(app, n=600, code='perf243_tbl'):
    with app.app_context():
        key_holder.lock()
        key_holder.initialize('patch243-key', salt=generate_salt(), iterations=1000)
        tbl = DynamicTable.query.filter_by(code=code).first()
        if tbl is None:
            tbl = DynamicTable(code=code, name='Perf243', module_key='governance', created_by='perf')
            db.session.add(tbl)
            db.session.flush()
        else:
            DynamicRecord.query.filter_by(table_id=tbl.id).delete()
        if DynamicField.query.filter_by(table_id=tbl.id).count() == 0:
            for code_f, dn, dt, sens, so in (
                ('f00', 'Name', 'text', 'none', 0),
                ('f01', 'IdCard', 'text', 'identity', 1),
                ('f02', 'Phone', 'text', 'identity', 2),
                ('f03', 'Amount', 'amount', 'none', 3),
            ):
                db.session.add(DynamicField(
                    table_id=tbl.id, code=code_f, display_name=dn, data_type=dt,
                    sensitivity=sens, sort_order=so,
                ))
        db.session.flush()
        rows = []
        for i in range(n):
            data = {
                'f00': 'Res%03d' % i,
                'f01': key_holder.encrypt('4502251990' + '%08d' % i),
                'f02': key_holder.encrypt('138%08d' % i),
                'f03': i * 10,
            }
            rows.append(DynamicRecord(
                table_id=tbl.id, data=json.dumps(data, ensure_ascii=False),
                digest='{}', created_by='perf',
            ))
        db.session.add_all(rows)
        db.session.commit()
        return tbl.id, tbl


def test_roster_list_rows_two_stage_decode_and_perf(isolated_app_factory):
    from utils import roster_facade as facade
    app = isolated_app_factory()
    with app.app_context():
        _tid, tbl = _seed_soft_table(app, 600)
        t = time.perf_counter()
        res = facade.list_rows(tbl, page=1, limit=15)
        elapsed = (time.perf_counter() - t) * 1000
        assert res['total'] == 600 and res['truncated'] is False
        assert len(res['data']) == 15
        first = res['data'][0]
        assert first['f00'] == 'Res000'
        assert first['f03'] == 0
        assert '*' in first['f01'] and '4502251990' not in first['f01']
        assert '*' in first['f02']
        assert elapsed < 1000, 'softtable list too slow: %.0fms' % elapsed

        filt = facade.list_rows(tbl, page=1, limit=15, filters={'f00': 'Res599'})
        assert filt['total'] == 1 and filt['data'][0]['f03'] == 5990
        srt = facade.list_rows(tbl, page=1, limit=15, sort='f03', order='desc')
        assert srt['data'][0]['f03'] == 5990


def test_dynatable_api_records_two_stage_decode(isolated_app_factory):
    app = isolated_app_factory()
    with app.app_context():
        _tid, tbl = _seed_soft_table(app, 300, code='perf243_api')
        code = tbl.code
    client = app.test_client()
    with client.session_transaction() as s:
        s['user_id'] = 1
    t = time.perf_counter()
    r = client.get('/dynatable/api/t/%s/records?page=1&limit=15' % code)
    elapsed = (time.perf_counter() - t) * 1000
    assert r.status_code == 200
    payload = r.get_json()
    assert payload.get('success') is True
    assert payload.get('total') == 300 and payload.get('total_records') == 300
    assert len(payload.get('data') or []) == 15
    assert elapsed < 1500, 'dynatable records too slow: %.0fms' % elapsed
