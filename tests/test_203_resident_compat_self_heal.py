# -*- coding: utf-8 -*-
"""203：旧库 residents 基础兼容列启动自愈回归。"""
from __future__ import annotations

import importlib.util
import os
import sqlite3

from sqlalchemy import text


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_m053():
    path = os.path.join(
        ROOT, 'scripts', 'migrations', 'm053_resident_compat_columns.py')
    spec = importlib.util.spec_from_file_location('m053_resident_compat', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_m053_is_idempotent(tmp_path):
    db_path = tmp_path / 'legacy_residents.db'
    conn = sqlite3.connect(db_path)
    conn.execute(
        'CREATE TABLE residents (id INTEGER PRIMARY KEY, name VARCHAR(50) NOT NULL)')
    conn.execute("INSERT INTO residents (name) VALUES ('旧库居民')")
    conn.commit()
    conn.close()

    m053 = _load_m053()
    first = m053.run(str(db_path))
    assert first['added_columns'] == ['flow_status', 'ext_data', 'source']
    assert first['skipped_columns'] == []

    second = m053.run(str(db_path))
    assert second['added_columns'] == []
    assert second['skipped_columns'] == ['flow_status', 'ext_data', 'source']

    conn = sqlite3.connect(db_path)
    try:
        cols = {row[1] for row in conn.execute('PRAGMA table_info(residents)')}
        row = conn.execute(
            'SELECT flow_status, ext_data, source FROM residents').fetchone()
    finally:
        conn.close()
    assert {'flow_status', 'ext_data', 'source'} <= cols
    assert row == ('常住', None, '手工')


def test_app_startup_heals_missing_resident_columns(isolated_app_factory):
    from models import Resident, db

    first_app = isolated_app_factory()
    with first_app.app_context():
        db.session.add(Resident(
            name='旧库居民', source='导入', ext_data='{"legacy": true}'))
        db.session.commit()
        db.session.execute(text('ALTER TABLE residents DROP COLUMN ext_data'))
        db.session.execute(text('ALTER TABLE residents DROP COLUMN source'))
        db.session.commit()
        db.session.remove()

    from app import create_app
    second_app = create_app()
    from app import _ensure_resident_runtime_columns

    with second_app.app_context():
        cols = {
            row[1] for row in db.session.execute(
                text('PRAGMA table_info(residents)')).fetchall()
        }
        assert {'flow_status', 'ext_data', 'source'} <= cols
        row = Resident.query.filter_by(name='旧库居民').one()
        assert row.ext_data is None
        assert row.source == '手工'
        stats = _ensure_resident_runtime_columns()
        assert stats['added_columns'] == 0


def test_resident_missing_column_hints_are_specific():
    from app import _migration_script_for_error

    assert _migration_script_for_error(
        'no such column: residents.ext_data'
    ) == 'scripts/migrations/m053_resident_compat_columns.py'
    assert _migration_script_for_error(
        'no such column: residents.source'
    ) == 'scripts/migrations/m053_resident_compat_columns.py'
    assert _migration_script_for_error(
        'no such column: medical_insurance_payments.ext_data'
    ) == 'scripts/migrations/m021_medical_insurance_type.py'
