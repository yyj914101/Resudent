#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Create the encrypted-fingerprint resident fragment search index tables."""
from __future__ import annotations

import argparse
import os
import sqlite3


DDL = """
CREATE TABLE IF NOT EXISTS resident_search_tokens (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  resident_id INTEGER NOT NULL REFERENCES residents(id) ON DELETE CASCADE,
  field VARCHAR(16) NOT NULL,
  token_hash VARCHAR(64) NOT NULL,
  CONSTRAINT uq_resident_search_token UNIQUE (resident_id, field, token_hash)
);

CREATE INDEX IF NOT EXISTS ix_resident_search_tokens_resident_id
  ON resident_search_tokens (resident_id);
CREATE INDEX IF NOT EXISTS ix_resident_search_token_lookup
  ON resident_search_tokens (token_hash, resident_id);

CREATE TABLE IF NOT EXISTS resident_search_index_state (
  id INTEGER PRIMARY KEY,
  key_fingerprint VARCHAR(64) NOT NULL DEFAULT '',
  complete BOOLEAN NOT NULL DEFAULT 0,
  indexed_count INTEGER NOT NULL DEFAULT 0,
  updated_at DATETIME NOT NULL
);
"""


def migrate(db_path: str) -> None:
    connection = sqlite3.connect(db_path)
    try:
        connection.executescript(DDL)
        connection.commit()
    finally:
        connection.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--db', default=os.environ.get('SHUCUN_DB_PATH', 'shucun.db'))
    args = parser.parse_args()
    migrate(args.db)
    print('[m054] resident search index tables ready in %s' % args.db)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
