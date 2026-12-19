# -*- coding: utf-8 -*-
"""m051_death_report_16col.py — 死亡上报 16 列整合表增量补列。

增量列（death_reports）：
- social_security_type, report_to, guardian_name
- guardian_id_card (+ _enc/_hash), guardian_phone (+ _enc/_hash)
- burial_method, burial_address

report_time / report_unit / person_type 为既有列，无需重复创建。
幂等可重入（复用 utils.schema_ensure.ensure_columns）。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def upgrade():
    from utils.schema_ensure import ensure_columns
    return ensure_columns('death_reports', {
        'social_security_type': "VARCHAR(50) DEFAULT ''",
        'report_to': "VARCHAR(50) DEFAULT ''",
        'guardian_name': "VARCHAR(50) DEFAULT ''",
        'guardian_id_card': 'VARCHAR(18)',
        'guardian_id_card_enc': 'TEXT',
        'guardian_id_card_hash': 'VARCHAR(64)',
        'guardian_phone': 'VARCHAR(30)',
        'guardian_phone_enc': 'TEXT',
        'guardian_phone_hash': 'VARCHAR(64)',
        'burial_method': "VARCHAR(50) DEFAULT ''",
        'burial_address': "VARCHAR(200) DEFAULT ''",
    })


if __name__ == '__main__':
    from app import create_app
    application = create_app()
    with application.app_context():
        added = upgrade()
        print(f'm051_death_report_16col done, added columns: {added}')
