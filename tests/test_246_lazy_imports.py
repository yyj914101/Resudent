# -*- coding: utf-8 -*-
"""tests/test_246_lazy_imports.py - Patch 246 lazy layout imports + migration progress logs."""
import os


def test_dynatable_does_not_import_layout_modules_at_module_import_time():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(os.path.join(root, 'routes', 'dynatable.py'), encoding='utf-8').read()
    head = src[:src.index('def _load_softtable_layout')]
    assert 'softtable_layout' not in head
    assert 'softtable_v2_parser' not in head
    assert 'def SoftTableLayoutStore(' in src
    assert 'def export_styled_table_xlsx(' in src
    assert 'def parse_workbook_v2(' in src
    assert 'from utils.softtable_layout import LayoutConflictError' in src


def test_legacy_migration_has_progress_log_stages():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(os.path.join(root, 'run_server.py'), encoding='utf-8').read()
    for stage in ('legacy_migrate_begin', 'legacy_migrate_dir',
                  'legacy_migrate_db', 'legacy_migrate_done'):
        assert stage in src


def test_softtable_export_still_uses_lazy_wrappers():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(os.path.join(root, 'routes', 'dynatable.py'), encoding='utf-8').read()
    assert 'def export_workbook_group_xlsx(' in src
    assert 'def map_resident_to_softtable_row(' in src
    assert 'def is_masked_placeholder(' in src
