#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""m056_resident_perf_indexes.py — residents 列表/按户/敏感检索性能索引幂等迁移。

新增：
  ix_residents_household_rel(household_code, relationship)  列表默认排序/按户汇总
  ix_residents_status_flow(status, flow_status)             状态/流动性统计
  ix_residents_id_card_prefix_hash(id_card_prefix_hash)     6 位前缀候选桶
  ix_residents_phone_prefix_hash(phone_prefix_hash)         6 位前缀候选桶
清理（N6 重复/前缀冗余，均已有等价覆盖索引）：
  DROP INDEX IF EXISTS ix_residents_id_card  （idx_resident_id_card 覆盖）
  DROP INDEX IF EXISTS ix_residents_name      （idx_resident_name_group 左前缀覆盖）
"""
from __future__ import annotations

import argparse
import os
import sqlite3

TABLE = 'residents'
CREATE_INDEXES = (
    ('ix_residents_household_rel', 'household_code, relationship'),
    ('ix_residents_status_flow', 'status, flow_status'),
    ('ix_residents_id_card_prefix_hash', 'id_card_prefix_hash'),
    ('ix_residents_phone_prefix_hash', 'phone_prefix_hash'),
)
DROP_INDEXES = ('ix_residents_id_card', 'ix_residents_name')


def _db_path(explicit=None) -> str:
    if explicit:
        return explicit
    if os.environ.get('SHUCUN_DB_PATH'):
        return os.environ['SHUCUN_DB_PATH']
    from config import DB_PATH
    return DB_PATH


def migrate(db_path=None) -> dict:
    conn = sqlite3.connect(_db_path(db_path))
    stats = {'created': [], 'skipped': [], 'dropped': []}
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
        for name, cols_sql in CREATE_INDEXES:
            if name in existing:
                stats['skipped'].append(name)
                continue
            conn.execute(f'CREATE INDEX IF NOT EXISTS {name} ON {TABLE} ({cols_sql})')
            stats['created'].append(name)
        for name in DROP_INDEXES:
            if name not in existing:
                continue
            # 仅删除与保留索引完全等价的重复索引；保留索引不存在时跳过删除（防失去索引）
            keep = 'idx_resident_id_card' if name == 'ix_residents_id_card' else 'idx_resident_name_group'
            if keep not in existing:
                stats['skipped'].append(name)
                continue
            conn.execute(f'DROP INDEX IF EXISTS {name}')
            stats['dropped'].append(name)
        conn.commit()
    finally:
        conn.close()
    return stats


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--db', default=None, help='目标 SQLite 路径（默认 SHUCUN_DB_PATH / config.DB_PATH）')
    args = parser.parse_args()
    stats = migrate(args.db)
    print('[m056] 新建索引：%s' % (', '.join(stats['created']) or '无'))
    print('[m056] 已有索引跳过：%s' % (', '.join(stats['skipped']) or '无'))
    print('[m056] 删除重复索引：%s' % (', '.join(stats['dropped']) or '无'))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
