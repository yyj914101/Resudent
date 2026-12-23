# -*- coding: utf-8 -*-
"""Temporary read-only delivery data audit."""
import argparse
import sqlite3


def count(cur, table):
    try:
        return cur.execute('SELECT COUNT(*) FROM "%s"' % table).fetchone()[0]
    except sqlite3.Error as exc:
        return "ERR:%s" % exc


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('db')
    args = parser.parse_args()
    con = sqlite3.connect('file:%s?mode=ro' % args.db.replace('\\', '/'), uri=True)
    cur = con.cursor()
    tables = [r[0] for r in cur.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    print('DB', args.db)
    print('TABLES', len(tables))
    print('TABLE_NAMES', ','.join(tables))
    for table in ('users', 'roles', 'residents', 'import_batch',
                  'dynamic_table', 'dynamic_field', 'dynamic_record',
                  'operation_logs'):
        print('COUNT', table, count(cur, table))
    if 'users' in tables:
        print('USERS')
        for row in cur.execute(
                'SELECT id, username, role_id, is_active FROM users ORDER BY id'):
            print('USER', '|'.join(str(value) for value in row))
    if 'residents' in tables:
        print('RESIDENT_SAMPLE')
        for row in cur.execute(
                'SELECT id, name, village_group, status FROM residents ORDER BY id LIMIT 10'):
            print('RESIDENT', '|'.join(str(value) for value in row))
    if 'import_batch' in tables:
        cols = {r[1] for r in cur.execute('PRAGMA table_info(import_batch)')}
        wanted = [x for x in ('id', 'batch_id', 'source_file', 'source_hash',
                              'status', 'created_at', 'operator')
                  if x in cols]
        print('IMPORT_BATCH_COLUMNS', ','.join(wanted))
        query = 'SELECT %s FROM import_batch ORDER BY id DESC LIMIT 30' % ','.join(wanted)
        for row in cur.execute(query):
            print('BATCH', '|'.join(str(v) for v in row))
    con.close()


if __name__ == '__main__':
    main()
