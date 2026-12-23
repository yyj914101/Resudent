# -*- coding: utf-8 -*-
"""Patch 192I 回归测试：角色管理一键勾选全权 + 数据库管理面板全中文字段与极简/高级分层。"""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _read(rel):
    return (ROOT / rel).read_text(encoding='utf-8')


class TestRoleMgmtOneClickUX:
    def test_role_template_has_master_checkbox_presets_and_fine_toggle(self):
        html = _read('templates/role_mgmt/list.html')
        for marker in [
            'id="chkGrantAllPerms"',
            'id="rolePermCounter"',
            'data-role-preset="cadre"',
            'data-role-preset="livelihood"',
            'data-role-preset="party"',
            'data-role-preset="readonly"',
            'id="roleModSearch"',
            'id="toggleFinePerms"',
            'id="roleFineColBar"',
        ]:
            assert marker in html, f'角色模板缺少 {marker}'

    def test_role_js_groups_business_modules_and_catalog_settings(self):
        js = _read('static/js/pages/role_mgmt_list.js')
        for fn in [
            'permissionGroups',
            'buildPresetPerms',
            'handleGrantAllToggle',
            'handleRolePreset',
            'handleFineToggle',
            'grp-master-cb',
            'mod-master-cb',
            "$('#saveForm [name=\"id\"]')",
            'esc(item.name)',
        ]:
            assert fn in js, f'role_mgmt_list.js 缺少 {fn}'
        # 确认 4 大业务域覆盖既有 28 个模块；Patch 219 设置项由服务端目录动态追加
        for mod in [
            'resident', 'medical_insurance', 'dibao', 'disabled', 'care',
            'organization', 'party', 'veteran', 'subsidy', 'welfare',
            'mediation', 'todo', 'certificate', 'notice', 'shop',
            'death_report', 'dict', 'dynatable', 'report', 'reconcile',
            'safety', 'visit', 'warn', 'pension', 'election', 'demand',
            'sanitation', 'civilization',
        ]:
            assert f"'{mod}'" in js, f'模块 {mod} 缺失'
        import re
        mods_block = re.search(r'var permissionModules = \{(.*?)\};', js, re.S).group(1)
        declared = set(re.findall(r"'([a-z_]+)':", mods_block))
        groups_block = js[js.index('var permissionGroups'):js.index('var allModuleKeys')]
        grouped = set()
        for arr in re.findall(r'modules:\s*\[(.*?)\]', groups_block, re.S):
            grouped |= set(re.findall(r"'([a-z_]+)'", arr))
        assert grouped == declared - {'dict'}, (
            f'4 大业务域与既有模块清单不一致：{sorted((declared - {"dict"}) ^ grouped)}'
        )
        assert 'modules: settingsModuleKeys' in groups_block
        assert 'settingsModuleKeys.forEach' in js


class TestDbAdminChineseAndTieredUX:
    def test_db_admin_template_defaults_to_simple_chinese_mode(self):
        html = _read('templates/db_admin/index.html')
        for marker in [
            'id="toggleTechMode"',
            'id="tabBtnOps"',
            'is-tech-hidden',
            'db-en-hidden',
            'id="toggleShowEnNames"',
            'id="modalToggleEn"',
            '中文字段名',
            '底层英文名',
        ]:
            assert marker in html, f'db_admin 模板缺少 {marker}'

    def test_db_admin_js_has_zh_slug_and_chinese_column_rendering(self):
        js = _read('static/js/pages/db_admin.js')
        for marker in [
            'function zhToIdentifier(',
            'c.label || c.name',
            'x.origin_zh || x.origin',
            'x.columns_zh',
            "$('#toggleTechMode').on('change'",
            "$('#toggleShowEnNames').on('change'",
            "$('#modalToggleEn').on('change'",
            "zhToIdentifier(payload.name, 'custom')",
            "$('#opBody').on('input', '#addColName'",
        ]:
            assert marker in js, f'db_admin.js 缺少 {marker}'

    def test_resolve_column_zh_covers_core_and_encrypted_fields(self):
        from utils.ddl_guard import resolve_column_zh

        assert resolve_column_zh('residents', 'name') == '姓名 / 名称'
        assert resolve_column_zh('residents', 'id_card') == '身份证号'
        assert resolve_column_zh('medical_insurance_payments', 'is_paid') == '是否已缴费'
        assert resolve_column_zh('medical_insurance_payments', 'village_group') == '所在社（组）'
        assert '加密' in resolve_column_zh('residents', 'id_card_enc')
        assert '摘要' in resolve_column_zh('residents', 'id_card_hash')
        # 目录字段 + 词元回退：非核心表也必须给出中文名
        assert resolve_column_zh('medical_insurance_payments', 'benefit_cert_status') == '待遇认证状态'
        assert resolve_column_zh('veteran', 'service_years') == '服役年限'
        assert '加密' in resolve_column_zh('care_targets', 'guardian_phone_enc')

    def test_all_model_columns_resolve_to_chinese_labels(self):
        import models  # noqa: F401  确保全部模型注册到 metadata
        from models import db
        from utils.ddl_guard import resolve_column_zh

        missing = []
        for table_name, table in db.metadata.tables.items():
            for col in table.columns:
                if resolve_column_zh(table_name, col.name) == col.name:
                    missing.append(f'{table_name}.{col.name}')
        assert not missing, f'仍有未中文化字段：{missing[:20]}'

    def test_table_detail_api_returns_chinese_column_labels_and_index_origin(self, tmp_path, monkeypatch):
        import config
        db_file = tmp_path / 'test_192i.db'
        monkeypatch.setattr(config.Config, 'SQLALCHEMY_DATABASE_URI', f'sqlite:///{db_file}')

        from app import create_app
        app = create_app()
        app.config['TESTING'] = True
        with app.app_context():
            from utils import ddl_guard
            detail = ddl_guard.table_detail('medical_insurance_payments')
            assert detail['columns'], '医保表应有字段'
            col_map = {c['name']: c for c in detail['columns']}
            assert col_map['is_paid']['label'] == '是否已缴费'
            assert col_map['id_card']['label'] == '身份证号'
            assert col_map['name']['label'] != 'name'
            for idx in detail['indexes']:
                assert 'origin_zh' in idx
                assert 'columns_zh' in idx
