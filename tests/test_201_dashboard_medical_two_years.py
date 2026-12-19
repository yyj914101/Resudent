# -*- coding: utf-8 -*-
"""tests/test_201_dashboard_medical_two_years.py — 首页业务进度医保双年度对比（201）回归测试。

覆盖：
  1) 库内两个年度 → medical_years 升序两项 + 差值（medical_delta）、旧字段取最新年；
  2) 库内三年 → 只返回最新两年；
  3) 已缴口径对齐医保查询页（是/已缴/已缴费/已交），排除农保 rural_pension；
  4) 单年 → 长度 1、delta=None；无数据 → 空列表、率 0；
  5) 模板/JS 双圆环锚点守卫。
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADMIN_USER = "admin"
ADMIN_PASS = "admin123"


def _login(app):
    client = app.test_client()
    r = client.get('/auth/login')
    m = re.search(r'name="csrf_token"[^>]*value="([^"]*)"', r.get_data(as_text=True))
    token = m.group(1) if m else ''
    client.post('/auth/login', data={
        'csrf_token': token, 'username': ADMIN_USER, 'password': ADMIN_PASS,
    })
    return client


def _add_med_rows(app, rows):
    """rows: list of (payment_year, is_paid, insurance_type[, is_state_paid])"""
    with app.app_context():
        from models import db, MedicalInsurance
        for row in rows:
            year, is_paid, itype = row[0], row[1], row[2]
            kwargs = {
                'name': '测试居民',
                'payment_year': year,
                'is_paid': is_paid,
                'insurance_type': itype,
                'village_group': '一组',
            }
            if len(row) > 3:
                kwargs['is_state_paid'] = row[3]
            db.session.add(MedicalInsurance(**kwargs))
        db.session.commit()


def test_two_years_stats_and_delta(isolated_app_factory):
    app = isolated_app_factory()
    _add_med_rows(app, [
        # 2026：4 条非农保，2 条已缴（'是' + '已缴'）→ 50.0%；1 条农保应排除
        (2026, '是', 'resident'), (2026, '已缴', 'resident'),
        (2026, '否', 'resident'), (2026, '否', 'employee'),
        (2026, '是', 'rural_pension'),
        # 2027：4 条非农保，3 条已缴（'是' + '已缴费' + '已交'）→ 75.0%
        (2027, '是', 'resident'), (2027, '已缴费', 'resident'),
        (2027, '已交', 'other'), (2027, '否', 'resident'),
    ])
    client = _login(app)
    resp = client.get('/dashboard/api/dashboard/stats')
    assert resp.status_code == 200
    d = resp.get_json()['data']

    years = d['medical_years']
    assert [y['year'] for y in years] == [2026, 2027]
    assert years[0]['total'] == 4 and years[0]['paid'] == 2 and years[0]['rate'] == 50.0
    assert years[1]['total'] == 4 and years[1]['paid'] == 3 and years[1]['rate'] == 75.0
    assert d['medical_delta'] == 25.0

    # 旧字段取最新年度（大屏/既有回归契约）
    assert d['medical_year'] == 2027
    assert d['medical_total'] == 4
    assert d['medical_paid'] == 3
    assert d['medical_paid_rate'] == 75.0


def test_three_years_only_latest_two(isolated_app_factory):
    app = isolated_app_factory()
    _add_med_rows(app, [
        (2025, '是', 'resident'),
        (2026, '是', 'resident'), (2026, '否', 'resident'),
        (2027, '是', 'resident'),
    ])
    client = _login(app)
    d = client.get('/dashboard/api/dashboard/stats').get_json()['data']
    assert [y['year'] for y in d['medical_years']] == [2026, 2027]
    assert d['medical_year'] == 2027


def test_single_year_delta_none(isolated_app_factory):
    app = isolated_app_factory()
    _add_med_rows(app, [
        (2027, '是', 'resident'),
        (2027, '否', 'resident'),
    ])
    client = _login(app)
    d = client.get('/dashboard/api/dashboard/stats').get_json()['data']
    assert len(d['medical_years']) == 1
    assert d['medical_years'][0]['year'] == 2027
    assert d['medical_years'][0]['rate'] == 50.0
    assert d['medical_delta'] is None
    assert d['medical_paid_rate'] == 50.0


def test_no_data_returns_empty_years(isolated_app_factory):
    app = isolated_app_factory()
    client = _login(app)
    resp = client.get('/dashboard/api/dashboard/stats')
    assert resp.status_code == 200
    d = resp.get_json()['data']
    assert d['medical_years'] == []
    assert d['medical_delta'] is None
    assert d['medical_paid_rate'] == 0
    assert d['medical_total'] == 0


def test_template_and_js_guards():
    html = open(os.path.join(ROOT, 'templates', 'dashboard', 'dashboard.html'), encoding='utf-8').read()
    js = open(os.path.join(ROOT, 'static', 'js', 'pages', 'dashboard.js'), encoding='utf-8').read()
    for node in ('medicalPrevBox', 'medicalPrevChart', 'medicalPrevText',
                 'medicalLatestYear', 'medicalDeltaText', 'medicalRateChart', 'medicalRateText'):
        assert 'id="%s"' % node in html, node
    assert 'medical_years' in js and 'medical_delta' in js
    assert "destroyChart('medicalPrev')" in js
