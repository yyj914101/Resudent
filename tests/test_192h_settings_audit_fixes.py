# -*- coding: utf-8 -*-
"""Patch 192H 回归测试：设置中心排查修复（Logo 移除清空 / 自动备份真实回显 / 字典与用户角色表单作用域 / 日志实时导出）。"""
from pathlib import Path
from app import create_app
from models import db, User

ROOT = Path(__file__).resolve().parent.parent


def _make_admin_client(tmp_path):
    db_file = tmp_path / "test_192h.db"

    class _Cfg:
        SECRET_KEY = "test-192h"
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{db_file}"
        SQLALCHEMY_TRACK_MODIFICATIONS = False
        WTF_CSRF_ENABLED = False
        TESTING = True

    app = create_app(_Cfg)
    client = app.test_client()
    with app.app_context():
        admin = User.query.filter_by(role_id=1).first()
        assert admin is not None
        with client.session_transaction() as sess:
            sess["user_id"] = admin.id
            sess["username"] = admin.username
            sess["role_id"] = admin.role_id
    return app, client


def test_branding_remove_logo_clears_stored_logo_url(tmp_path):
    _, client = _make_admin_client(tmp_path)

    r1 = client.post(
        "/settings/api/branding",
        data={"system_title": "测试村务系统", "village_name": "测试村", "logo_url": "/uploads/logos/demo.png"},
    )
    assert r1.get_json()["success"] is True

    d1 = client.get("/settings/api/branding/data").get_json()["data"]
    assert d1["logo_url"] == "/uploads/logos/demo.png"

    # 模拟点击「移除 Logo」后提交空 logo_url
    r2 = client.post(
        "/settings/api/branding",
        data={"system_title": "测试村务系统", "village_name": "测试村", "logo_url": ""},
    )
    assert r2.get_json()["success"] is True

    d2 = client.get("/settings/api/branding/data").get_json()["data"]
    assert d2["logo_url"] == ""


def test_backup_settings_roundtrip_get_and_post(tmp_path):
    _, client = _make_admin_client(tmp_path)

    r_save = client.post(
        "/backup/api/settings",
        data={"enable_auto": "1", "backup_time": "03:45", "retention_days": "60"},
    )
    assert r_save.get_json()["success"] is True

    r_get = client.get("/backup/api/settings").get_json()
    assert r_get["success"] is True
    assert r_get["data"]["enable_auto"] == "1"
    assert r_get["data"]["backup_time"] == "03:45"
    assert r_get["data"]["retention_days"] == "60"


def test_backup_partial_save_preserves_hidden_retention_settings(tmp_path):
    _, client = _make_admin_client(tmp_path)

    r1 = client.post(
        "/backup/api/settings",
        data={
            "enable_auto": "1",
            "backup_time": "01:15",
            "retention_days": "45",
            "retention_count": "21",
            "reminder_days": "3",
        },
    )
    assert r1.get_json()["success"] is True

    # 页面精简表单只提交 3 项，未提交的滚动份数/提醒周期必须保持原值
    r2 = client.post(
        "/backup/api/settings",
        data={"enable_auto": "0", "backup_time": "04:20", "retention_days": "90"},
    )
    assert r2.get_json()["success"] is True

    d = client.get("/backup/api/settings").get_json()["data"]
    assert d["backup_time"] == "04:20"
    assert d["retention_days"] == "90"
    assert d["retention_count"] == "21"
    assert d["reminder_days"] == "3"


def test_settings_js_fixes_contract():
    backup_js = (ROOT / "static/js/pages/backup_list.js").read_text(encoding="utf-8")
    assert "/backup/api/settings" in backup_js
    assert "/settings/api/notification/data" not in backup_js

    dict_js = (ROOT / "static/js/pages/dict_mgmt_list.js").read_text(encoding="utf-8")
    assert "escapeHtml(item.label)" in dict_js
    assert "escapeHtml(item.value)" in dict_js
    assert '#itemForm [name="sort_order"]' in dict_js
    assert '#categoryForm [name="sort_order"]' in dict_js

    user_js = (ROOT / "static/js/pages/user_mgmt_list.js").read_text(encoding="utf-8")
    assert '#saveForm [name="username"]' in user_js

    role_js = (ROOT / "static/js/pages/role_mgmt_list.js").read_text(encoding="utf-8")
    assert '#saveForm [name="name"]' in role_js

    log_js = (ROOT / "static/js/pages/log_list.js").read_text(encoding="utf-8")
    assert "$('#exportBtn').on('click', syncExportHref)" in log_js
