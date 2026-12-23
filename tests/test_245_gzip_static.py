# -*- coding: utf-8 -*-
"""tests/test_245_gzip_static.py - Patch 245 gzip middleware guards."""
import gzip
import os


def test_static_asset_gzip_and_identity(isolated_app_factory):
    app = isolated_app_factory()
    c = app.test_client()
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(root, 'static', 'lib', 'bootstrap.min.css')
    raw = open(path, 'rb').read()
    r = c.get('/static/lib/bootstrap.min.css', headers={'Accept-Encoding': 'gzip'})
    assert r.status_code == 200
    assert r.headers.get('Content-Encoding') == 'gzip'
    assert 'Accept-Encoding' in (r.headers.get('Vary') or '')
    assert int(r.headers.get('Content-Length') or 0) < len(raw)
    assert gzip.decompress(r.get_data()) == raw
    r2 = c.get('/static/lib/bootstrap.min.css')
    assert r2.headers.get('Content-Encoding') is None
    assert r2.get_data() == raw


def test_html_fragment_gzip_preserves_vary_and_head_skipped(isolated_app_factory):
    app = isolated_app_factory()
    c = app.test_client()
    with c.session_transaction() as s:
        s['user_id'] = 1
    r = c.get('/todo/', headers={'Accept-Encoding': 'gzip', 'X-SPA-Fragment': '1'})
    assert r.status_code == 200
    assert r.headers.get('Content-Encoding') == 'gzip'
    vary = r.headers.get('Vary') or ''
    assert 'X-SPA-Fragment' in vary and 'Accept-Encoding' in vary
    html = gzip.decompress(r.get_data()).decode('utf-8')
    assert 'id="contentArea"' in html
    hr = c.head('/static/lib/bootstrap.min.css', headers={'Accept-Encoding': 'gzip'})
    assert hr.status_code == 200
    assert hr.headers.get('Content-Encoding') is None
