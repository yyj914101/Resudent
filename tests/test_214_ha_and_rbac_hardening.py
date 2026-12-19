# -*- coding: utf-8 -*-
"""Patch 214 专项回归测试：权限 Schema 自愈、独立 500 页、四态主备状态机与防空库/缩水熔断。"""
import gzip
import json
import os
import sqlite3
from pathlib import Path
from unittest import mock

import pytest

import launcher
import sync_agent
from models import Role, User, db
from utils.permissions import normalize_role_permissions, sanitize_role_permissions_for_save


# ------------------------------------------------------------------ 1. 权限自愈与保存强校验

def test_normalize_role_permissions_heals_boolean_special():
    corrupted = {"resident.view": True, "special": True, "__schema_version__": True}
    healed = normalize_role_permissions(corrupted, role_name="自定义角色")
    assert isinstance(healed["special"], dict)
    assert healed["special"]["view_sensitive"] is False
    assert healed["__schema_version__"] == 3

    healed_mz = normalize_role_permissions(corrupted, role_name="民政主任")
    assert healed_mz["special"]["view_sensitive"] is True
    assert healed_mz["special"]["death_confirm"] is True


def test_sanitize_role_permissions_preserves_existing_special_dict():
    existing = {"resident.view": True, "special": {"view_sensitive": True, "death_confirm": False}}
    incoming_corrupted = {"resident.view": True, "care.view": True, "special": True}
    saved = sanitize_role_permissions_for_save(incoming_corrupted, existing_permissions=existing, role_name="民政专干")
    assert isinstance(saved["special"], dict)
    assert saved["special"]["view_sensitive"] is True
    assert saved["care.view"] is True



def _login_admin(client):
    with client.session_transaction() as sess:
        sess["user_id"] = 1
        sess["username"] = "admin"


def test_corrupted_role_does_not_crash_role_list_or_non_admin_dashboard(isolated_app_factory):
    app = isolated_app_factory()
    client = app.test_client()
    _login_admin(client)
    with app.app_context():
        mz = Role.query.filter_by(name="民政主任").first()
        assert mz is not None
        mz.permissions = json.dumps({"resident.view": True, "special": True, "__schema_version__": True})
        u = User(username="yangliu_214", real_name="杨柳", role_id=mz.id, is_active=True, must_change_password=False)
        u.set_password("Yangliu123")
        db.session.add(u)
        db.session.commit()

    # 1) admin 访问角色列表不 500，且返回已自愈的 special 字典
    r = client.get("/role-mgmt/api/list?page=1&limit=100")
    assert r.status_code == 200
    body = r.get_json()
    assert body["success"] is True
    mz_row = next(x for x in body["data"] if x["name"] == "民政主任")
    assert isinstance(mz_row["permissions"]["special"], dict)
    assert mz_row["permissions"]["special"]["view_sensitive"] is True

    # 2) admin 重新保存带损坏 special:true 的表单，落库后仍是合法 dict
    r2 = client.post("/role-mgmt/api/save", data={
        "id": mz_row["id"],
        "name": "民政主任",
        "description": "民政主管",
        "permissions": json.dumps({"resident.view": True, "care.view": True, "special": True}),
    })
    assert r2.status_code == 200
    assert r2.get_json()["success"] is True
    with app.app_context():
        mz_after = Role.query.filter_by(name="民政主任").first()
        saved_obj = json.loads(mz_after.permissions)
        assert isinstance(saved_obj["special"], dict)
        assert saved_obj["special"]["view_sensitive"] is True

    # 3) 非超管 yangliu 登录并访问 /dashboard/ 返回 200（不再双崩溃变 Waitress 500）
    client.get("/auth/logout")
    login_r = client.post("/auth/login", data={"username": "yangliu_214", "password": "Yangliu123"}, follow_redirects=True)
    assert login_r.status_code == 200
    assert "Internal Server Error" not in login_r.get_data(as_text=True)


def test_role_delete_with_users_and_copy_null_desc_and_user_role_required(isolated_app_factory):
    app = isolated_app_factory()
    client = app.test_client()
    _login_admin(client)
    with app.app_context():
        r_null = Role(name="空描述角色214", description=None, permissions='{"resident.view": true}', is_system=False)
        db.session.add(r_null)
        db.session.flush()
        u = User(username="u_role_214", real_name="测试员", role_id=r_null.id, is_active=True)
        u.set_password("Test12345")
        db.session.add(u)
        db.session.commit()
        rid = r_null.id

    # 删除有用户的角色：不再抛 list.count() TypeError 500
    del_r = client.post(f"/role-mgmt/api/delete/{rid}")
    assert del_r.status_code == 200
    del_j = del_r.get_json()
    assert del_j["success"] is False
    assert "1个用户" in del_j["msg"]

    # 复制 description=None 的角色：不再抛 None + str TypeError 500
    copy_r = client.post(f"/role-mgmt/api/copy/{rid}", data={"name": "复制角色214"})
    assert copy_r.status_code == 200
    assert copy_r.get_json()["success"] is True

    # 用户管理保存缺失/无效 role_id 时拒绝，不再静默落到 role_id=2
    bad_u1 = client.post("/user-mgmt/api/save", data={"username": "no_role_214", "real_name": "无角色", "role_id": ""})
    assert bad_u1.status_code == 200
    assert bad_u1.get_json()["success"] is False

    bad_u2 = client.post("/user-mgmt/api/save", data={"username": "bad_role_214", "real_name": "坏角色", "role_id": "99999"})
    assert bad_u2.status_code == 200
    assert bad_u2.get_json()["success"] is False


# ------------------------------------------------------------------ 2. 独立 500 页与前端静态检查

def test_500_template_is_standalone_without_base_html(isolated_app_factory):
    app = isolated_app_factory()
    tpl_text = Path("templates/errors/500.html").read_text(encoding="utf-8")
    assert 'extends "base.html"' not in tpl_text
    assert "has_perm(" not in tpl_text
    assert "current_user" not in tpl_text
    # 即使在无请求/无用户上下文中直接渲染也不报错
    with app.app_context():
        rendered = app.jinja_env.get_template("errors/500.html").render(detail="模拟底层异常")
    assert "HTTP 500" in rendered
    assert "模拟底层异常" in rendered


def test_role_mgmt_js_separates_special_from_flat_perms():
    js_text = Path("static/js/pages/role_mgmt_list.js").read_text(encoding="utf-8")
    assert "var currentSpecial = {};" in js_text
    assert "clean.special = $.extend({}, currentSpecial);" in js_text
    assert "if (k === 'special' || k === '__schema_version__') return;" in js_text


# ------------------------------------------------------------------ 3. 四态主备状态机与防空库/缩水硬门禁

def _make_sqlite_db(data_dir, residents=0, users=1, roles=2, op_logs=0, last_login="2026-12-18 10:00:00"):
    db_path = sync_agent.get_db_path(str(data_dir))
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute("CREATE TABLE roles (id INTEGER PRIMARY KEY, name TEXT, description TEXT, permissions TEXT, is_system INTEGER)")
    cur.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, real_name TEXT, role_id INTEGER, is_active INTEGER, last_login TEXT)")
    cur.execute("CREATE TABLE residents (id INTEGER PRIMARY KEY, name TEXT)")
    cur.execute("CREATE TABLE operation_logs (id INTEGER PRIMARY KEY, action TEXT)")
    for i in range(1, roles + 1):
        cur.execute("INSERT INTO roles VALUES (?, ?, '', '{}', 1)", (i, f"role_{i}"))
    for i in range(1, users + 1):
        cur.execute("INSERT INTO users VALUES (?, ?, ?, 1, 1, ?)", (i, f"user_{i}", f"姓名{i}", last_login))
    for i in range(1, residents + 1):
        cur.execute("INSERT INTO residents VALUES (?, ?)", (i, f"居民{i}"))
    for i in range(1, op_logs + 1):
        cur.execute("INSERT INTO operation_logs VALUES (?, 'op')", (i,))
    conn.commit()
    conn.close()
    return db_path


def test_db_summary_uses_real_data_subdir_and_ignores_last_login_noise(tmp_path):
    d1 = tmp_path / "host1"
    db_path = _make_sqlite_db(d1, residents=20, users=2, roles=3, op_logs=5, last_login="2026-12-18 10:00:00")
    assert db_path.endswith(os.path.join("data", "shucun.db"))

    s1 = sync_agent.collect_db_summary(str(d1))
    assert s1["exists"] is True
    assert s1["db_mtime"] > 0
    assert s1["counts"]["residents"] == 20
    assert s1["counts"]["users"] == 2
    assert s1["max_op_log_id"] == 5

    # 仅修改 last_login 不应改变业务指纹
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE users SET last_login = '2026-12-18 23:59:59' WHERE id = 1")
    conn.commit()
    conn.close()
    s2 = sync_agent.collect_db_summary(str(d1))
    assert s2["biz_fingerprint"] == s1["biz_fingerprint"]


def test_four_state_pullback_decision_matrix(tmp_path):
    primary_dir = tmp_path / "primary"
    standby_dir = tmp_path / "standby"
    _make_sqlite_db(primary_dir, residents=30, users=2, roles=3, op_logs=10)
    loc_sum = sync_agent.collect_db_summary(str(primary_dir))

    # 态 A：备机 5000 被误启（emergency_active=False）且为空库 -> 只能远程停服，禁止拉库
    _make_sqlite_db(standby_dir, residents=0, users=1, roles=2, op_logs=0)
    st_a = {
        "biz_running": True,
        "emergency_active": False,
        "epoch": 0,
        "db_summary": sync_agent.collect_db_summary(str(standby_dir)),
    }
    dec_a = sync_agent.evaluate_pullback_decision(loc_sum, st_a)
    assert dec_a["state"] == "A_stop_only"
    assert dec_a["allow_pullback"] is False
    assert dec_a["allow_stop_only"] is True

    # 态 C：备机正规应急但未写入任何业务数据（指纹 == last_synced_fingerprint） -> 仅停服清标记
    st_c = {
        "biz_running": True,
        "emergency_active": True,
        "epoch": 5,
        "last_synced_fingerprint": loc_sum["biz_fingerprint"],
        "db_summary": loc_sum,
    }
    dec_c = sync_agent.evaluate_pullback_decision(loc_sum, st_c)
    assert dec_c["state"] == "C_stop_clear"
    assert dec_c["allow_pullback"] is False
    assert dec_c["allow_stop_only"] is True

    # 态 B：备机正规应急且新增了业务数据 -> 允许安全回迁
    standby_b = tmp_path / "standby_b"
    _make_sqlite_db(standby_b, residents=32, users=2, roles=3, op_logs=12)
    st_b = {
        "biz_running": False,
        "emergency_active": True,
        "epoch": 5,
        "last_synced_fingerprint": loc_sum["biz_fingerprint"],
        "db_summary": sync_agent.collect_db_summary(str(standby_b)),
    }
    dec_b = sync_agent.evaluate_pullback_decision(loc_sum, st_b)
    assert dec_b["state"] == "B_pullback"
    assert dec_b["allow_pullback"] is True

    # 态 D：即使标了 emergency_active=True，但备机居民为空（0 vs 30） -> 红灯熔断禁止覆盖
    st_d = {
        "biz_running": False,
        "emergency_active": True,
        "epoch": 1,
        "last_synced_fingerprint": loc_sum["biz_fingerprint"],
        "db_summary": sync_agent.collect_db_summary(str(standby_dir)),
    }
    dec_d = sync_agent.evaluate_pullback_decision(loc_sum, st_d)
    assert dec_d["state"] == "D_conflict_block"
    assert dec_d["allow_pullback"] is False


def test_apply_db_snapshot_blocks_empty_overwrite_when_guarded(tmp_path):
    primary_dir = tmp_path / "p"
    empty_dir = tmp_path / "e"
    _make_sqlite_db(primary_dir, residents=25, users=2, roles=3, op_logs=8)
    _make_sqlite_db(empty_dir, residents=0, users=1, roles=2, op_logs=0)

    empty_gz = sync_agent.create_db_snapshot_gz(str(empty_dir))
    with pytest.raises(RuntimeError, match="防覆盖熔断"):
        sync_agent.apply_db_snapshot_gz(
            str(primary_dir), empty_gz, biz_port=59999, check_biz=False, guard_against_shrink=True
        )
    # 主库完好无损
    assert sync_agent.collect_db_summary(str(primary_dir))["counts"]["residents"] == 25


def test_launcher_probe_misstarted_standby_offers_stop_only_not_pullback(tmp_path):
    primary_dir = tmp_path / "p"
    standby_dir = tmp_path / "s"
    _make_sqlite_db(primary_dir, residents=20, users=2, roles=3, op_logs=5)
    _make_sqlite_db(standby_dir, residents=0, users=1, roles=2, op_logs=0)

    bridge = launcher.LauncherWebBridge()
    bridge.sync_cfg = {
        "role": "primary",
        "peer_ip": "192.168.1.101",
        "sync_port": 5001,
        "biz_port": 5000,
        "sync_token": "tok_12345678",
        "data_dir": str(primary_dir),
    }
    fake_peer_st = {
        "role": "standby",
        "biz_running": True,
        "emergency_active": False,
        "epoch": 0,
        "db_summary": sync_agent.collect_db_summary(str(standby_dir)),
    }
    with mock.patch.object(launcher, "query_peer_status", return_value=fake_peer_st):
        res = bridge.probe_startup_state()

    assert res["pullback_action"] == "stop_only"
    assert res["need_pullback"] is False
    assert res["need_stop_peer"] is True


def test_launcher_webview_standby_unlock_marks_emergency_active(tmp_path):
    bridge = launcher.LauncherWebBridge()
    bridge.sync_cfg = {
        "role": "standby",
        "peer_ip": "192.168.1.100",
        "sync_port": 5001,
        "biz_port": 5000,
        "sync_token": "tok_12345678",
        "data_dir": str(tmp_path),
    }
    called = {}

    def fake_set_emg(cfg, active=True):
        called["active"] = active
        return True, "ok"

    # 本地 5000 首次未开，主机 1 也离线，随后假装服务启动并已解锁
    port_seq = [False, False, False, True, True]

    with mock.patch.object(launcher, "is_port_open", side_effect=port_seq), \
         mock.patch.object(sync_agent, "set_emergency_local", side_effect=fake_set_emg), \
         mock.patch.object(launcher, "try_start_windows_service", return_value=True), \
         mock.patch.object(launcher, "request_key_status", return_value={"unlocked": True}), \
         mock.patch.object(bridge, "_navigate_in_window"):
        res = bridge.unlock_and_start("Admin12345")

    assert res["ok"] is True
    assert called.get("active") is True


# ------------------------------------------------------------------ 4. 核验脚本防尾部空格误判与 CRLF

def test_verify_bat_uses_crlf_and_pure_cmd_ini_parser_and_unknown_role_guard():
    gitattr = Path(".gitattributes").read_text(encoding="utf-8")
    assert "*.bat text eol=crlf" in gitattr

    raw = Path("deploy/verify_server_deploy.bat").read_bytes()
    assert b"\r\n" in raw
    assert raw.count(b"\n") == raw.count(b"\r\n")

    txt = raw.decode("utf-8")
    assert "usebackq tokens=1,* delims==" in txt
    assert 'set "K=!K: =!"' in txt
    assert 'set "V=!V: =!"' in txt
    assert "echo Host: %COMPUTERNAME%" in txt
    assert "echo 主机名:" not in txt
    assert 'powershell -NoProfile -Command "$p=' not in txt
    assert 'set "ROLE=UNKNOWN"' in txt
    assert 'if /i "!ROLE!"=="UNKNOWN"' in txt
