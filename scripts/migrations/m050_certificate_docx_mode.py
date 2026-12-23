# -*- coding: utf-8 -*-
"""m050_certificate_docx_mode.py — 证明开具双模融合（HTML + DOCX）增量补列迁移。

增量列：
- certificate_templates: engine_type, word_tpl_id
- certificate_issues:    engine_type, archived_docx_path, archived_docx_sha256
幂等可重入（复用 utils.schema_ensure.ensure_columns）。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def upgrade():
    from utils.schema_ensure import ensure_columns
    n1 = ensure_columns('certificate_templates', {
        'engine_type': "VARCHAR(16) DEFAULT 'html'",
        'word_tpl_id': 'VARCHAR(64)',
    })
    n2 = ensure_columns('certificate_issues', {
        'engine_type': "VARCHAR(16) DEFAULT 'html'",
        'archived_docx_path': 'VARCHAR(255)',
        'archived_docx_sha256': 'VARCHAR(64)',
    })
    return n1 + n2


if __name__ == '__main__':
    from app import create_app
    app = create_app()
    with app.app_context():
        added = upgrade()
        print(f'm050_certificate_docx_mode done, added columns: {added}')
