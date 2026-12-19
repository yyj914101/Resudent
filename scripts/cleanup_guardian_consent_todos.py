#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""202：清理已下线的「监护人同意待补录」待办（todo_type='care_guardian_consent'）。

背景：该提醒属业务不存在的提醒，已移除生成逻辑（routes/care.py）。
本脚本用于清理存量库中历史生成的同类待办，幂等可重跑。

用法：
    python scripts/cleanup_guardian_consent_todos.py --dry-run
    python scripts/cleanup_guardian_consent_todos.py
    python scripts/cleanup_guardian_consent_todos.py --db path/to/shucun.db
"""
import argparse
import os
import sqlite3
import sys

TODO_TYPE = 'care_guardian_consent'


def default_db_path():
    env_path = os.environ.get('SHUCUN_DB_PATH', '').strip()
    if env_path:
        return env_path
    base = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~')
    return os.path.join(base, 'ShucunManagement', 'data', 'shucun.db')


def cleanup_guardian_consent_todos(db_path, dry_run=False):
    """删除 todo_items 中 todo_type='care_guardian_consent' 的记录，返回影响条数。"""
    if not os.path.exists(db_path):
        raise FileNotFoundError(db_path)
    conn = sqlite3.connect(db_path)
    try:
        count = conn.execute(
            "SELECT COUNT(*) FROM todo_items WHERE todo_type = ?", (TODO_TYPE,)
        ).fetchone()[0]
        if dry_run:
            return int(count)
        cur = conn.execute("DELETE FROM todo_items WHERE todo_type = ?", (TODO_TYPE,))
        conn.commit()
        return int(cur.rowcount)
    finally:
        conn.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description='清理「监护人同意待补录」存量待办（幂等）')
    parser.add_argument('--db', default=default_db_path(), help='SQLite 数据库路径')
    parser.add_argument('--dry-run', action='store_true', help='只统计不删除')
    args = parser.parse_args(argv)
    if not os.path.exists(args.db):
        print(f'[cleanup] 数据库不存在: {args.db}', file=sys.stderr)
        return 2
    affected = cleanup_guardian_consent_todos(args.db, dry_run=args.dry_run)
    if args.dry_run:
        print(f'[cleanup] dry-run：匹配 {affected} 条 care_guardian_consent 待办（未删除）')
    else:
        print(f'[cleanup] 已删除 {affected} 条 care_guardian_consent 待办')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
