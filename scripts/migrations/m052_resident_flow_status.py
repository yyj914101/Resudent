#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""m052_resident_flow_status.py — residents 补 flow_status 列（幂等迁移）。

历史数据库可能没有 m002 的 flow_status，居民查询/仪表盘会在 ORM 查询阶段
触发 ``no such column: residents.flow_status``。本迁移可手工执行；应用启动期
也会调用同一口径的安全补列逻辑，避免旧库因未迁移而无法进入系统。
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
sys.path.insert(0, _ROOT)

TABLE = 'residents'
COLUMNS = [
    ('flow_status', "VARCHAR(10) NOT NULL DEFAULT '常住'"),
]


def _db_path(explicit=None) -> str:
    if explicit:
        return explicit
    if os.environ.get('SHUCUN_DB_PATH'):
        return os.environ['SHUCUN_DB_PATH']
    from config import DB_PATH
    return DB_PATH


def run(db_path=None) -> dict:
    conn = sqlite3.connect(_db_path(db_path))
    stats = {'added_columns': [], 'skipped_columns': [], 'index_created': False}
    try:
        cols = {row[1] for row in conn.execute(f'PRAGMA table_info({TABLE})')}
        if not cols:
            raise RuntimeError(f'{TABLE} 表不存在：请先在目标库 create_all')
        for name, ddl in COLUMNS:
            if name in cols:
                stats['skipped_columns'].append(name)
                continue
            conn.execute(f'ALTER TABLE {TABLE} ADD COLUMN {name} {ddl}')
            stats['added_columns'].append(name)
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_residents_flow_status '
            'ON residents(flow_status)'
        )
        stats['index_created'] = True
        conn.commit()
    finally:
        conn.close()
    return stats


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--db', help='目标 SQLite 路径（默认 SHUCUN_DB_PATH / config.DB_PATH）')
    args = parser.parse_args()
    stats = run(args.db)
    print('[m052] 加列：%s' % (', '.join(stats['added_columns']) or '无'))
    print('[m052] 已有列跳过：%s' % (', '.join(stats['skipped_columns']) or '无'))


if __name__ == '__main__':
    main()
