#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""m049_retired_persons.py — 退休人员独立物理表建表（幂等迁移，Patch 171）。

执行（先备份库）：
    python scripts/migrations/m049_retired_persons.py --db shucun.db
或依赖 SHUCUN_DB_PATH（默认 config.DB_PATH）。
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
sys.path.insert(0, _ROOT)

TABLE = 'retired_persons'

DDL = """
CREATE TABLE IF NOT EXISTS retired_persons (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name VARCHAR(50) NOT NULL,
  gender VARCHAR(10),
  id_card VARCHAR(18),
  id_card_enc TEXT,
  id_card_hash VARCHAR(64) UNIQUE,
  phone VARCHAR(120),
  phone_enc TEXT,
  phone_hash VARCHAR(64),
  retire_nature VARCHAR(100),
  unit_type VARCHAR(50),
  home_address VARCHAR(255),
  hukou_address VARCHAR(255),
  village_group VARCHAR(30),
  household_type VARCHAR(40),
  snap_in_resident VARCHAR(16) DEFAULT '',
  snap_in_medical VARCHAR(16) DEFAULT '',
  resident_id INTEGER,
  link_status VARCHAR(30) DEFAULT '未关联居民',
  in_medical_insurance VARCHAR(20) DEFAULT '未核验',
  verify_status VARCHAR(30) DEFAULT '正常',
  remark TEXT,
  ext_data TEXT,
  import_batch VARCHAR(100),
  created_at DATETIME,
  updated_at DATETIME
);

CREATE INDEX IF NOT EXISTS ix_retired_persons_name ON retired_persons (name);
CREATE UNIQUE INDEX IF NOT EXISTS ix_retired_persons_id_card_hash ON retired_persons (id_card_hash);
CREATE INDEX IF NOT EXISTS ix_retired_persons_unit_type ON retired_persons (unit_type);
CREATE INDEX IF NOT EXISTS ix_retired_persons_village_group ON retired_persons (village_group);
CREATE INDEX IF NOT EXISTS ix_retired_persons_resident_id ON retired_persons (resident_id);
CREATE INDEX IF NOT EXISTS ix_retired_persons_link_status ON retired_persons (link_status);
CREATE INDEX IF NOT EXISTS ix_retired_persons_verify_status ON retired_persons (verify_status);
"""


def migrate(db_path: str) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(DDL)
        conn.commit()
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description='创建 retired_persons 物理表（幂等）')
    parser.add_argument('--db', default=os.environ.get('SHUCUN_DB_PATH', 'shucun.db'))
    args = parser.parse_args()
    migrate(args.db)
    print(f'[m049] {TABLE} ready in {args.db}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
