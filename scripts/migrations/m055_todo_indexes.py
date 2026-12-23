#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""m055_todo_indexes.py — todo_items 自动巡检/列表性能索引幂等迁移。

背景：待办自动巡检按 (todo_type, related_id) 查重、列表按 (status, remind_time)
与 created_at 排序；todo_items 此前无任何索引，20k 居民规模下逐人查重退化为
全表扫描。本脚本幂等创建三个索引，可手工执行；模型 TodoItem.__table_args__
同步声明，全新库由 db.create_all() 直接建齐。
"""
from __future__ import annotations

import argparse
import os
import sqlite3

TABLE = 'todo_items'
INDEXES = (
    ('ix_todo_items_type_related', 'todo_type, related_id'),
    ('ix_todo_items_status_remind', 'status, remind_time'),
    ('ix_todo_items_created_at', 'created_at'),
)


def _db_path(explicit=None) -> str:
    if explicit:
        return explicit
    if os.environ.get('SHUCUN_DB_PATH'):
        return os.environ['SHUCUN_DB_PATH']
    from config import DB_PATH
    return DB_PATH


def migrate(db_path=None) -> dict:
    conn = sqlite3.connect(_db_path(db_path))
    stats = {'created': [], 'skipped': []}
    try:
        cols = {row[1] for row in conn.execute(f'PRAGMA table_info({TABLE})')}
        if not cols:
            raise RuntimeError(f'{TABLE} 表不存在：请先启动应用 create_all 或执行建表迁移')
        existing = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name=?", (TABLE,)
            )
        }
        for name, cols_sql in INDEXES:
            if name in existing:
                stats['skipped'].append(name)
                continue
            conn.execute(f'CREATE INDEX IF NOT EXISTS {name} ON {TABLE} ({cols_sql})')
            stats['created'].append(name)
        conn.commit()
    finally:
        conn.close()
    return stats


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--db', default=None, help='目标 SQLite 路径（默认 SHUCUN_DB_PATH / config.DB_PATH）')
    args = parser.parse_args()
    stats = migrate(args.db)
    print('[m055] 新建索引：%s' % (', '.join(stats['created']) or '无'))
    print('[m055] 已有索引跳过：%s' % (', '.join(stats['skipped']) or '无'))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
