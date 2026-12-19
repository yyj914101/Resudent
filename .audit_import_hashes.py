# -*- coding: utf-8 -*-
"""Temporary read-only audit for import-batch source hashes."""
import hashlib
import os
import sqlite3
import sys


def sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    db_path = sys.argv[1] if len(sys.argv) > 1 else 'backups/shucun.pre-delivery-20261123.db'
    con = sqlite3.connect('file:%s?mode=ro' % db_path.replace('\\', '/'), uri=True)
    rows = con.execute(
        'SELECT batch_id, source_file, source_hash, status '
        'FROM import_batch ORDER BY id').fetchall()
    con.close()
    expected = {row[2]: row for row in rows}
    print('EXPECTED')
    for batch_id, source_file, source_hash, status in rows:
        print('%s|%s|%s|%s' % (batch_id, source_hash, status, source_file))
    print('MATCHES')
    roots = ('uploads', 'temp/imports', 'backups', 'instance')
    found = 0
    for root in roots:
        if not os.path.isdir(root):
            continue
        for base, _dirs, files in os.walk(root):
            for name in files:
                path = os.path.join(base, name)
                if not name.lower().endswith(('.xlsx', '.xls', '.csv')):
                    continue
                try:
                    digest = sha256(path)
                except OSError:
                    continue
                row = expected.get(digest)
                if row:
                    found += 1
                    print('%s|%s|%s' % (digest, os.path.abspath(path), row[1]))
    print('FOUND', found)


if __name__ == '__main__':
    main()
