# -*- coding: utf-8 -*-
"""tests/test_247_startup_perf_indexes.py — D-04 启动幂等自愈并入 m055/m056 性能索引。

覆盖：
1) 全新库 create_app：user_version == SCHEMA_COMPAT_VERSION，7 个性能索引齐备、无重复索引；
2) 存量旧库（缺 7 索引 + 残留 2 个重复索引 + user_version=1）→ create_app 自动补齐/清理，
   业务数据不受影响；
3) 幂等：版本一致后再次 create_app 不再触发 DDL 自愈（ensure_columns / ensure_perf_indexes 均不调用）；
4) ensure_perf_indexes 直接调用幂等（第二次全 skipped）。
"""
from sqlalchemy import text

from models import db, Resident

PERF_INDEXES = {
    'ix_todo_items_type_related',
    'ix_todo_items_status_remind',
    'ix_todo_items_created_at',
    'ix_residents_household_rel',
    'ix_residents_status_flow',
    'ix_residents_id_card_prefix_hash',
    'ix_residents_phone_prefix_hash',
}
REDUNDANT_INDEXES = {'ix_residents_id_card', 'ix_residents_name'}


def _index_names():
    rows = db.session.execute(
        text("SELECT name FROM sqlite_master WHERE type='index'")
    ).fetchall()
    return {row[0] for row in rows}


def _schema_version():
    return int(db.session.execute(text("PRAGMA user_version")).scalar() or 0)


def test_fresh_db_has_perf_indexes_and_schema_version(isolated_app_factory):
    from app import SCHEMA_COMPAT_VERSION
    app = isolated_app_factory()
    with app.app_context():
        names = _index_names()
        assert PERF_INDEXES <= names
        assert not (REDUNDANT_INDEXES & names)
        assert _schema_version() == SCHEMA_COMPAT_VERSION


def test_legacy_db_self_heals_perf_indexes_on_startup(
        isolated_app_factory, monkeypatch):
    from app import SCHEMA_COMPAT_VERSION, create_app
    import utils.schema_ensure as se

    app = isolated_app_factory()
    with app.app_context():
        db.session.add(Resident(name='留存居民', status='normal', flow_status='常住'))
        db.session.commit()
        # 模拟升级前旧库：删 7 个性能索引、恢复 2 个重复索引、user_version 回退到 1
        for name in sorted(PERF_INDEXES):
            db.session.execute(text(f"DROP INDEX IF EXISTS {name}"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS ix_residents_id_card ON residents(id_card)"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS ix_residents_name ON residents(name)"))
        db.session.execute(text("PRAGMA user_version = 1"))
        db.session.commit()
        assert not (PERF_INDEXES & _index_names())

    calls = []
    orig = se.ensure_perf_indexes

    def spy():
        stats = orig()
        calls.append(stats)
        return stats

    monkeypatch.setattr(se, 'ensure_perf_indexes', spy)

    app2 = create_app()
    with app2.app_context():
        names = _index_names()
        assert PERF_INDEXES <= names, names
        assert not (REDUNDANT_INDEXES & names), names
        assert _schema_version() == SCHEMA_COMPAT_VERSION
        assert db.session.query(Resident).filter_by(name='留存居民').count() == 1

    assert len(calls) == 1
    assert set(calls[0]['created']) == PERF_INDEXES
    assert set(calls[0]['dropped']) == REDUNDANT_INDEXES


def test_second_create_app_skips_ddl_and_heal(isolated_app_factory, monkeypatch):
    from app import SCHEMA_COMPAT_VERSION, create_app
    import utils.schema_ensure as se

    app = isolated_app_factory()
    with app.app_context():
        assert _schema_version() == SCHEMA_COMPAT_VERSION

    calls = {'columns': [], 'perf': []}
    orig_cols = se.ensure_columns
    orig_perf = se.ensure_perf_indexes

    def spy_cols(*a, **kw):
        calls['columns'].append(a[0] if a else '?')
        return orig_cols(*a, **kw)

    def spy_perf():
        calls['perf'].append(1)
        return orig_perf()

    monkeypatch.setattr(se, 'ensure_columns', spy_cols)
    monkeypatch.setattr(se, 'ensure_perf_indexes', spy_perf)

    create_app()
    assert calls['columns'] == [], calls
    assert calls['perf'] == [], calls


def test_ensure_perf_indexes_idempotent(isolated_app_factory):
    from utils.schema_ensure import ensure_perf_indexes
    app = isolated_app_factory()
    with app.app_context():
        first = ensure_perf_indexes()
        assert not first['created'] and not first['dropped']
        assert set(first['skipped']) == PERF_INDEXES

        # 删一个再补：只建缺失的 1 个
        db.session.execute(text("DROP INDEX IF EXISTS ix_todo_items_created_at"))
        db.session.commit()
        second = ensure_perf_indexes()
        assert second['created'] == ['ix_todo_items_created_at']
        assert second['dropped'] == []
        third = ensure_perf_indexes()
        assert not third['created'] and not third['dropped']
