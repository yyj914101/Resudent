# -*- coding: utf-8 -*-
"""Patch 224: 系统品牌与界面文案全面更名为「社区综合管理系统」+ 覆盖升级红线保护回归测试。"""
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_t15_cascade import _admin_client, _make_app

ROOT = Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_fresh_install_defaults_and_web_branding(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch)
    client = app.test_client()
    login_html = client.get('/auth/login').get_data(as_text=True)
    assert '社区综合管理系统' in login_html
    assert '村级村务综合管理系统' not in login_html

    admin = _admin_client(app)
    branding_html = admin.get('/settings/branding').get_data(as_text=True)
    assert '社区综合管理系统' in branding_html
    assert '社区名称' in branding_html
    assert '村级村务综合管理系统' not in branding_html


def test_legacy_default_system_title_auto_migrates_without_overwriting_custom(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch)
    from app import create_app
    from models import DictCategory, DictItem, db

    # 1) 存量库若为旧默认标题「村级村务综合管理系统」，启动时自动升级为「社区综合管理系统」
    with app.app_context():
        sys_cat = DictCategory.query.filter_by(name='系统设置').first()
        item = DictItem.query.filter_by(category_id=sys_cat.id, label='system_title').first()
        item.value = '村级村务综合管理系统'
        db.session.commit()

    create_app()
    with app.app_context():
        sys_cat = DictCategory.query.filter_by(name='系统设置').first()
        item = DictItem.query.filter_by(category_id=sys_cat.id, label='system_title').first()
        assert item.value == '社区综合管理系统'

    # 2) 客户已自定义标题时，绝不覆盖
    with app.app_context():
        sys_cat = DictCategory.query.filter_by(name='系统设置').first()
        item = DictItem.query.filter_by(category_id=sys_cat.id, label='system_title').first()
        item.value = '翠湖花园社区服务中心'
        db.session.commit()

    create_app()
    with app.app_context():
        sys_cat = DictCategory.query.filter_by(name='系统设置').first()
        item = DictItem.query.filter_by(category_id=sys_cat.id, label='system_title').first()
        assert item.value == '翠湖花园社区服务中心'


def test_screen_defaults_and_legacy_title_migrate_without_overwriting_custom(tmp_path, monkeypatch):
    from app import create_app
    from models import DictCategory, DictItem, db
    from routes.screen import DEFAULTS

    app = _make_app(tmp_path, monkeypatch)
    assert DEFAULTS['screen_title'] == '社区综合数据大屏'

    admin = _admin_client(app)
    screen_html = admin.get('/screen-admin/').get_data(as_text=True)
    assert '社区综合数据大屏' in screen_html
    assert '村居智慧管理' not in screen_html

    with app.app_context():
        sys_cat = DictCategory.query.filter_by(name='系统设置').first()
        item = DictItem.query.filter_by(category_id=sys_cat.id, label='screen_title').first()
        if item is None:
            item = DictItem(category_id=sys_cat.id, label='screen_title',
                            value='村居智慧管理·实时数据驾驶舱', sort_order=10)
            db.session.add(item)
        else:
            item.value = '村居智慧管理·实时数据驾驶舱'
        db.session.commit()

    create_app()
    with app.app_context():
        sys_cat = DictCategory.query.filter_by(name='系统设置').first()
        item = DictItem.query.filter_by(category_id=sys_cat.id, label='screen_title').first()
        assert item.value == '社区综合数据大屏'
        item.value = '翠湖街道指挥中心大屏'
        db.session.commit()

    create_app()
    with app.app_context():
        sys_cat = DictCategory.query.filter_by(name='系统设置').first()
        item = DictItem.query.filter_by(category_id=sys_cat.id, label='screen_title').first()
        assert item.value == '翠湖街道指挥中心大屏'


def test_system_certificate_templates_migrate_branding_without_touching_custom(tmp_path, monkeypatch):
    from models import CertificateTemplate, db
    from utils.certificate_catalog import (
        DEFAULT_TEMPLATE_DEFINITIONS,
        ensure_certificate_seed,
    )

    residence = next(
        item for item in DEFAULT_TEMPLATE_DEFINITIONS if item['cert_type'] == '居住证明'
    )
    assert '兹有本社区居民' in residence['content']
    assert '长期居住在本社区生活' in residence['content']
    assert '兹有我村村民' not in residence['content']
    assert '长期居住在本村生活' not in residence['content']

    app = _make_app(tmp_path, monkeypatch)
    custom_content = '<p>自定义保留：兹有我村村民 {{姓名}}，长期居住在本村生活。</p>'
    with app.app_context():
        tpl = CertificateTemplate.query.filter_by(
            cert_type='居住证明', is_custom=False).first()
        tpl.template_content = '<p>兹有我村村民 {{姓名}}，长期居住在本村生活。</p>'
        custom = CertificateTemplate(
            name='客户自定义证明',
            cert_type='自定义证明',
            template_content=custom_content,
            field_schema='[]',
            page_settings='{}',
            is_custom=True,
            is_active=True,
            version=1,
        )
        db.session.add(custom)
        db.session.commit()
        custom_id = custom.id

        assert ensure_certificate_seed() is True
        db.session.expire_all()

        tpl = CertificateTemplate.query.get(tpl.id)
        custom = CertificateTemplate.query.get(custom_id)
        assert '兹有本社区居民' in tpl.template_content
        assert '长期居住在本社区生活' in tpl.template_content
        assert '兹有我村村民' not in tpl.template_content
        assert '长期居住在本村生活' not in tpl.template_content
        assert custom.template_content == custom_content


def test_installers_rebranded_while_preserving_upgrade_redlines():
    from utils.version import APP_VERSION

    srv_iss = (ROOT / 'deploy' / 'server_setup.iss').read_text(encoding='utf-8')
    cli_iss = (ROOT / 'deploy' / 'client_setup.iss').read_text(encoding='utf-8')

    # 品牌名与安装包名已更新为「社区综合管理系统」
    assert '#define MyAppName "社区综合管理系统"' in srv_iss
    assert 'VersionInfoDescription=社区综合管理系统（服务端）安装程序' in srv_iss
    assert 'VersionInfoProductName=社区综合管理系统（服务端）' in srv_iss
    assert 'OutputBaseFilename=社区综合管理系统服务端_Setup_V{#MyAppVersion}' in srv_iss
    assert '[InstallDelete]' in srv_iss
    assert '村务综合管理系统.lnk' in srv_iss
    assert 'Type: files; Name: "{autodesktop}\\村务综合管理系统.lnk"' in srv_iss
    assert 'Type: filesandordirs; Name: "{commonprograms}\\村务综合管理系统"' in srv_iss

    assert '#define MyClientName "社区综合管理系统客户端"' in cli_iss
    assert 'VersionInfoDescription=社区综合管理系统客户端安装程序' in cli_iss
    assert 'VersionInfoProductName=社区综合管理系统客户端' in cli_iss
    assert 'OutputBaseFilename=社区综合管理系统客户端_Setup_V{#MyAppVersion}' in cli_iss
    assert '[InstallDelete]' in cli_iss
    assert '村务综合管理系统客户端.lnk' in cli_iss
    assert 'Type: files; Name: "{userdesktop}\\村务综合管理系统客户端.lnk"' in cli_iss
    assert 'Type: filesandordirs; Name: "{userprograms}\\村务综合管理系统客户端"' in cli_iss

    # 本轮只改品牌，不升级版本；安装器兜底版本仍与版本真源一致
    assert f'#define MyAppVersion "{APP_VERSION}"' in srv_iss
    assert f'#define MyAppVersion "{APP_VERSION}"' in cli_iss

    # 覆盖升级红线：AppId、安装目录、数据目录、Windows 服务内部名严禁改变
    assert 'AppId={{7B6F1E2A-4F8C-4D32-9C21-5192A3F8E901}' in srv_iss
    assert r'DefaultDirName={autopf}\ShucunManagement' in srv_iss
    assert 'ShucunManagementData' in srv_iss
    assert 'ShuCunManagementService' in srv_iss
    assert 'ShuCunSyncAgent' in srv_iss

    assert 'AppId={{9E3A4C10-5B21-48F7-A211-8892C7A1F402}' in cli_iss
    assert r'DefaultDirName={autopf}\ShucunManagementClient' in cli_iss
    assert '#define MyClientExe "ShuCunClient.exe"' in cli_iss


def test_server_installer_refreshes_existing_service_display_name():
    srv_iss = (ROOT / 'deploy' / 'server_setup.iss').read_text(encoding='utf-8')

    biz_install = "Exec(ExpandConstant('{app}\\ShuCunManagementService.exe')"
    biz_config = "config ShuCunManagementService DisplayName= \"社区综合管理系统后台服务\""
    sync_install = "Exec(ExpandConstant('{app}\\ShuCunSyncAgent.exe')"
    sync_config = "config ShuCunSyncAgent DisplayName= \"社区综合管理系统主备同步服务\""
    assert biz_config in srv_iss
    assert 'config ShuCunManagementService Description= "社区综合管理系统后台服务' in srv_iss
    assert sync_config in srv_iss
    assert 'config ShuCunSyncAgent Description= "社区综合管理系统主备同步服务' in srv_iss
    assert srv_iss.index(biz_install) < srv_iss.index(biz_config)
    assert srv_iss.index(sync_install) < srv_iss.index(sync_config)


def test_desktop_shell_badge_and_service_display_names():
    desktop = (ROOT / 'desktop_ui.py').read_text(encoding='utf-8')
    launcher = (ROOT / 'launcher.py').read_text(encoding='utf-8')
    client_py = (ROOT / 'shucun_client.py').read_text(encoding='utf-8')
    svc = (ROOT / 'service_wrapper.py').read_text(encoding='utf-8')
    ver = (ROOT / 'utils' / 'version_info.py').read_text(encoding='utf-8')

    assert 'APP_NAME = "社区综合管理系统"' in launcher
    assert 'APP_NAME = "社区综合管理系统"' in client_py
    assert 'PRODUCT_NAME = "社区综合管理系统"' in ver
    assert '<title>社区综合管理系统</title>' in desktop
    assert '<div class="hero-icon">社</div>' in desktop
    assert '<div class="logo-box">社</div>' in desktop
    assert 'text="社"' in desktop
    assert '村务综合管理系统' not in desktop
    assert '"ShuCunManagementService", "社区综合管理系统后台服务"' in svc
    assert '"ShuCunSyncAgent", "社区综合管理系统主备同步服务"' in svc
    # 旧服务 EXE 文件名保留兼容回退，避免旧安装目录无法拉起
    assert '村务综合管理系统后台服务.exe' in launcher


def test_remaining_ui_copy_and_backup_patch223_contracts():
    branding = (ROOT / 'templates' / 'settings' / 'branding.html').read_text(encoding='utf-8')
    manage = (ROOT / 'templates' / 'screen' / 'manage.html').read_text(encoding='utf-8')
    screen = (ROOT / 'templates' / 'screen' / 'screen.html').read_text(encoding='utf-8')
    backup = (ROOT / 'templates' / 'backup' / 'list.html').read_text(encoding='utf-8')
    db_admin = (ROOT / 'static' / 'js' / 'pages' / 'db_admin.js').read_text(encoding='utf-8')
    intro = (ROOT / 'scripts' / 'build_customer_intro_doc.py').read_text(encoding='utf-8')

    assert '河湾村' not in branding
    assert 'XX镇XX村' not in manage
    assert '村居智慧管理' not in screen
    assert '村级人口、民生与乡村治理' not in screen
    assert '社区智慧治理' in screen
    assert '社区人口、民生与基层治理实时汇总' in screen

    for stale in ('村党支部', '村规民约与精神文明', '村域内', '村内底库', '村内消防'):
        assert stale not in db_admin
    for stale in ('村级工作人员', '村委会日常', '村级多岗位'):
        assert stale not in intro

    # Patch 223 的本机账号保留默认勾选与本机原口令输入不得在品牌合并时丢失
    assert '数据库备份 - 社区综合管理系统' in backup
    assert 'id="restorePreserveAccounts" checked' in backup
    assert 'id="restoreLocalPassword"' in backup


def test_business_fields_and_import_aliases_untouched():
    aliases = (ROOT / 'utils' / 'header_aliases.py').read_text(encoding='utf-8')
    imp = (ROOT / 'utils' / 'import_engine.py').read_text(encoding='utf-8')
    assert "'村组'" in aliases
    assert "('village_group', '所在组'" in imp
