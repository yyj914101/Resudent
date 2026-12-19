# -*- coding: utf-8 -*-
"""Patch 193A 回归测试：混合桌面服务化部署 + 零硬件双机增量同步 + 多口令信封 + 打包脚本。"""
import json
import os
import socket
import sqlite3
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


class TestMultiPassphraseEnvelope:
    def test_host1_and_host2_independent_passphrases_decrypt_same_data(self):
        from utils.crypto import KeyHolder

        kh = KeyHolder()
        meta = kh.initialize("OfficePass123", iterations=5000)
        cipher = kh.encrypt("511324199001011234")

        # 为服务大厅备用机添加独立启动口令
        meta = kh.add_passphrase_envelope(meta, "HallPass456", label="服务大厅备用机", iterations=5000)
        assert len(meta["envelopes"]) == 1
        assert meta["envelopes"][0]["label"] == "服务大厅备用机"

        # 锁定后用服务大厅独立口令解锁，仍可无损解密办公楼加密数据
        kh.lock()
        salt = bytes.fromhex(meta["salt_hex"])
        assert not kh.unlock("WrongPass999", salt, 5000, check_token=meta["check_token"], envelopes=meta["envelopes"])
        assert kh.unlock("HallPass456", salt, 5000, check_token=meta["check_token"], envelopes=meta["envelopes"])
        assert kh.decrypt(cipher) == "511324199001011234"

        # 办公楼原口令依然可用
        kh.lock()
        assert kh.unlock("OfficePass123", salt, 5000, check_token=meta["check_token"], envelopes=meta["envelopes"])
        assert kh.decrypt(cipher) == "511324199001011234"

    def test_auth_key_status_and_passphrase_slot_endpoints(self, tmp_path, monkeypatch):
        import config
        from utils import crypto

        db_file = tmp_path / "test_193a_auth.db"
        monkeypatch.setattr(config.Config, "SQLALCHEMY_DATABASE_URI", f"sqlite:///{db_file}")
        monkeypatch.setenv("SHUCUN_DATA_DIR", str(tmp_path))
        crypto.key_holder.lock()

        from app import create_app
        app = create_app()
        app.config["TESTING"] = True
        client = app.test_client()

        r0 = client.get("/auth/key-status")
        assert r0.status_code == 200
        assert r0.get_json()["unlocked"] is False

        tok = client.get("/auth/bootstrap-token").get_json()["token"]
        r1 = client.get(f"/auth/bootstrap-key?token={tok}&password=OfficePass123")
        assert r1.status_code == 200

        r2 = client.post("/auth/passphrase-slot", json={"password": "HallPass456", "label": "服务大厅备用机"})
        assert r2.status_code == 200
        assert r2.get_json()["success"] is True

        r3 = client.get("/auth/key-status")
        j3 = r3.get_json()
        assert j3["unlocked"] is True
        assert "服务大厅备用机" in j3["envelope_labels"]

        # 信封写盘后应可被重新读回（重启不丢独立口令）
        from utils.crypto import load_key_meta
        meta = load_key_meta()
        assert [e["label"] for e in meta["envelopes"]] == ["服务大厅备用机"]
        assert meta["envelopes"][0]["wrapped_key"]

    def test_startup_passphrase_page_and_hub_entry(self, isolated_app_factory):
        from models import User, db
        from werkzeug.security import generate_password_hash

        app = isolated_app_factory()
        client = app.test_client()
        with app.app_context():
            user = User.query.filter_by(username='admin').first()
            user.must_change_password = False
            user.password_hash = generate_password_hash('AdminPass123')
            db.session.commit()
        client.post('/auth/login', data={'username': 'admin', 'password': 'AdminPass123'})

        page = client.get('/settings/startup-passphrase')
        assert page.status_code == 200
        assert '本机启动口令' in page.get_data(as_text=True)

        hub = client.get('/settings/center')
        assert '/settings/startup-passphrase' in hub.get_data(as_text=True)


class TestSyncHardening:
    def test_peer_request_rejects_public_or_dns_peer_before_network(self, monkeypatch):
        import sync_agent

        called = []
        monkeypatch.setattr(
            sync_agent,
            "_open_direct_request",
            lambda *args, **kwargs: called.append((args, kwargs)),
        )
        for peer_ip in ("8.8.8.8", "example.com", "0.0.0.0", "2001:4860:4860::8888"):
            with pytest.raises(ValueError, match="局域网"):
                sync_agent.peer_request(peer_ip, 5001, "TEST_TOKEN_193A", "/sync/status")
        assert called == []

    def test_peer_request_allows_private_lan_addresses(self, monkeypatch):
        import sync_agent

        opened = []

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def read(self):
                return b"{}"

        def fake_open_direct(req, timeout=0):
            opened.append(req.full_url)
            return FakeResponse()

        monkeypatch.setattr(sync_agent, "_open_direct_request", fake_open_direct)
        for peer_ip in ("127.0.0.1", "10.1.2.3", "172.16.0.8", "192.168.1.101", "100.64.1.2"):
            assert sync_agent.peer_request(
                peer_ip, 5001, "TEST_TOKEN_193A", "/sync/status"
            ) == b"{}"
        assert sync_agent.peer_request(
            "::1", 5001, "TEST_TOKEN_193A", "/sync/status"
        ) == b"{}"
        assert opened[-1] == "http://[::1]:5001/sync/status"

    def test_peer_request_forces_direct_connection_without_system_proxy(
        self, monkeypatch
    ):
        import sync_agent

        captured = {}

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def read(self):
                return b"{}"

        class FakeOpener:
            def open(self, req, timeout=0):
                captured["url"] = req.full_url
                captured["timeout"] = timeout
                return FakeResponse()

        def fake_build_opener(*handlers):
            captured["handlers"] = handlers
            return FakeOpener()

        monkeypatch.setattr(
            sync_agent.urllib.request,
            "build_opener",
            fake_build_opener,
        )
        assert sync_agent.peer_request(
            "192.168.1.101",
            5001,
            "TEST_TOKEN_193A",
            "/sync/status",
            timeout=7,
        ) == b"{}"
        assert captured["url"] == "http://192.168.1.101:5001/sync/status"
        assert captured["timeout"] == 7
        assert len(captured["handlers"]) == 1
        assert captured["handlers"][0].proxies == {}

    def test_empty_sync_token_refuses_sync_and_http(self, tmp_path):
        import sync_agent

        (tmp_path / "data").mkdir()
        cfg = {
            "data_dir": str(tmp_path),
            "role": "primary",
            "peer_ip": "127.0.0.1",
            "sync_port": 0,
            "biz_port": 59999,
            "sync_token": "",
            "interval_sec": 900,
        }
        ok, msg = sync_agent.sync_once_to_peer(cfg)
        assert ok is False
        assert "同步密钥" in msg

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), sync_agent.make_handler(cfg))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            import urllib.request
            with pytest.raises(urllib.error.HTTPError) as exc:
                urllib.request.urlopen(f"http://127.0.0.1:{httpd.server_address[1]}/sync/status", timeout=5)
            assert exc.value.code == 403
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_uploads_path_traversal_rejected(self, tmp_path):
        import sync_agent

        (tmp_path / "uploads").mkdir()
        for bad in ("../escape.txt", "..\\escape.txt", "C:/windows/win.ini", "/abs.txt", "a/../../b.txt"):
            with pytest.raises(ValueError):
                sync_agent.apply_uploads_file(str(tmp_path), bad, b"x")
        assert not (tmp_path.parent / "escape.txt").exists()

    def test_corrupt_snapshot_does_not_destroy_existing_db(self, tmp_path):
        import sync_agent

        (tmp_path / "data").mkdir()
        db_path = tmp_path / "data" / "shucun.db"
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE keep (v TEXT)")
        conn.execute("INSERT INTO keep VALUES ('survive')")
        conn.commit()
        conn.close()

        with pytest.raises(RuntimeError):
            sync_agent.apply_db_snapshot_gz(str(tmp_path), b"not-a-gzip", biz_port=59999, check_biz=True)
        conn = sqlite3.connect(db_path)
        assert conn.execute("SELECT v FROM keep").fetchone()[0] == "survive"
        conn.close()

    def test_pullback_stops_local_biz_before_apply(self, tmp_path, monkeypatch):
        import sync_agent

        calls = []
        monkeypatch.setattr(sync_agent, "is_port_open", lambda host, port, timeout=1.0: True)
        monkeypatch.setattr(sync_agent, "stop_local_biz_service", lambda port: (calls.append("stop") or (True, "stopped")))
        monkeypatch.setattr(sync_agent, "pull_from_peer", lambda cfg: (calls.append("pull") or (True, "pulled")))
        monkeypatch.setattr(sync_agent, "restart_local_biz_service", lambda: (calls.append("start") or True))
        cfg = {"data_dir": str(tmp_path), "biz_port": 59999}
        ok, msg = sync_agent.perform_pullback(cfg, stop_local=True)
        assert ok and msg == "pulled"
        assert calls == ["stop", "pull", "start"]


class TestSyncAgentEndToEnd:
    def test_incremental_sync_excludes_license_cleans_wal_and_supports_pullback(self, tmp_path):
        import sync_agent

        host1_dir = tmp_path / "host1"
        host2_dir = tmp_path / "host2"
        (host1_dir / "data").mkdir(parents=True)
        (host1_dir / "uploads" / "cert").mkdir(parents=True)
        (host2_dir / "data").mkdir(parents=True)

        # 主机1 准备数据库、附件、secret.key、key_meta.json 和自己的 license.key
        db1 = host1_dir / "data" / "shucun.db"
        conn = sqlite3.connect(db1)
        conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, val TEXT)")
        conn.execute("INSERT INTO items (val) VALUES ('from_host1')")
        conn.commit()
        conn.close()

        (host1_dir / "uploads" / "cert" / "doc1.txt").write_text("hello-cert", encoding="utf-8")
        (host1_dir / "secret.key").write_text("SHARED_SECRET_KEY", encoding="utf-8")
        (host1_dir / "key_meta.json").write_text(json.dumps({"version": 1, "envelopes": [{"label": "hall"}]}), encoding="utf-8")
        (host1_dir / "license.key").write_text("HOST1_LICENSE_ONLY", encoding="utf-8")

        # 主机2 保留自己的硬件绑定 license.key 与旧 WAL 残留
        (host2_dir / "license.key").write_text("HOST2_LICENSE_KEEP", encoding="utf-8")
        (host2_dir / "data" / "shucun.db-wal").write_bytes(b"stale-wal-garbage")

        # 启动主机2同步 HTTP 服务（随机空闲端口）
        cfg2 = {
            "data_dir": str(host2_dir),
            "role": "standby",
            "peer_ip": "127.0.0.1",
            "sync_port": 0,
            "biz_port": 59999,  # 未运行
            "sync_token": "TEST_TOKEN_193A",
            "interval_sec": 900,
        }
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), sync_agent.make_handler(cfg2))
        port2 = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()

        try:
            cfg1 = {
                "data_dir": str(host1_dir),
                "role": "primary",
                "peer_ip": "127.0.0.1",
                "sync_port": port2,
                "biz_port": 59998,
                "sync_token": "TEST_TOKEN_193A",
                "interval_sec": 900,
            }
            ok, msg = sync_agent.sync_once_to_peer(cfg1)
            assert ok, msg
            assert "增量附件 1 个" in msg

            # 校验主机2数据与隔离规则
            assert (host2_dir / "license.key").read_text(encoding="utf-8") == "HOST2_LICENSE_KEEP"
            assert (host2_dir / "secret.key").read_text(encoding="utf-8") == "SHARED_SECRET_KEY"
            assert (host2_dir / "key_meta.json").exists()
            assert not (host2_dir / "data" / "shucun.db-wal").exists()
            assert (host2_dir / "uploads" / "cert" / "doc1.txt").read_text(encoding="utf-8") == "hello-cert"

            # 二次同步增量附件数应为 0
            ok2, msg2 = sync_agent.sync_once_to_peer(cfg1)
            assert ok2 and "增量附件 0 个" in msg2

            # 模拟主机2应急写入
            st2 = sync_agent.load_state(str(host2_dir))
            st2["emergency_active"] = True
            sync_agent.save_state(st2, str(host2_dir))
            conn2 = sqlite3.connect(host2_dir / "data" / "shucun.db")
            conn2.execute("INSERT INTO items (val) VALUES ('from_host2_emergency')")
            conn2.commit()
            conn2.close()
            (host2_dir / "uploads" / "cert" / "hall_new.txt").write_text("hall-file", encoding="utf-8")

            # 主机1此时推送必须被防覆盖拦截
            ok_blocked, msg_blocked = sync_agent.sync_once_to_peer(cfg1)
            assert not ok_blocked
            assert "未回迁" in msg_blocked

            # 主机1执行一键回迁
            ok_pull, msg_pull = sync_agent.pull_from_peer(cfg1)
            assert ok_pull, msg_pull
            conn1 = sqlite3.connect(db1)
            vals = [r[0] for r in conn1.execute("SELECT val FROM items ORDER BY id").fetchall()]
            conn1.close()
            assert vals == ["from_host1", "from_host2_emergency"]
            assert (host1_dir / "uploads" / "cert" / "hall_new.txt").read_text(encoding="utf-8") == "hall-file"
            assert sync_agent.load_state(str(host2_dir))["emergency_active"] is False
            # 主机1自己的 license.key 也绝不能被污染
            assert (host1_dir / "license.key").read_text(encoding="utf-8") == "HOST1_LICENSE_ONLY"
        finally:
            httpd.shutdown()
            httpd.server_close()


class TestRunServerAndClientAndDeploy:
    def test_run_server_resolves_data_dir_and_seeds_import_profiles(self, tmp_path, monkeypatch):
        import run_server

        monkeypatch.delenv("SHUCUN_DATA_DIR", raising=False)
        monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "ProgramData"))
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LocalAppData"))
        # Patch 204：Windows 自动探测优先非 C 固定盘，单分区才回退 ProgramData。
        resolved = run_server.get_user_data_dir()
        assert resolved.endswith("ShucunManagementData") or resolved.endswith(
            os.path.join("ProgramData", "ShucunManagement")
        )

        db_path = tmp_path / "fresh.db"
        import config
        monkeypatch.setattr(config.Config, "SQLALCHEMY_DATABASE_URI", f"sqlite:///{db_path}")
        monkeypatch.setenv("SHUCUN_DATA_DIR", str(tmp_path / "app_data"))
        from app import create_app
        from models import db
        app = create_app()
        with app.app_context():
            db.create_all()
        conn = sqlite3.connect(db_path)
        conn.execute("DELETE FROM import_profiles")
        conn.commit()
        conn.close()

        seeded = run_server.ensure_import_profiles_seeded(str(db_path))
        assert seeded is True
        conn = sqlite3.connect(db_path)
        cnt = conn.execute("SELECT COUNT(*) FROM import_profiles").fetchone()[0]
        conn.close()
        assert cnt > 0

    def test_client_dual_ip_failover_selects_backup_when_primary_down(self):
        import shucun_client

        # 启动一个临时监听 socket 模拟备用机端口在线
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        backup_port = srv.getsockname()[1]
        try:
            # 用不可达的回环端口模拟主用机离线（测试 resolve_active_host 降级逻辑）
            orig_check = shucun_client.check_server
            shucun_client.check_server = lambda h, p: (h == "127.0.0.1" and int(p) == backup_port)
            try:
                host, used_backup = shucun_client.resolve_active_host("192.0.2.1", "127.0.0.1", backup_port)
                assert host == "127.0.0.1"
                assert used_backup is True
            finally:
                shucun_client.check_server = orig_check
        finally:
            srv.close()

    def test_deploy_specs_and_inno_scripts_exist_with_required_contracts(self):
        server_spec = (ROOT / "deploy" / "server.spec").read_text(encoding="utf-8")
        client_spec = (ROOT / "deploy" / "client.spec").read_text(encoding="utf-8")
        server_iss = (ROOT / "deploy" / "server_setup.iss").read_text(encoding="utf-8")
        client_iss = (ROOT / "deploy" / "client_setup.iss").read_text(encoding="utf-8")
        build_bat = (ROOT / "deploy" / "build_windows.bat").read_text(encoding="utf-8")

        # 共享运行时靠 COLLECT 合并三份 binaries/datas；MERGE() 要求
        # (analysis, identifier, path_to_exe) 三元组，且会让非首个 exe 退化为
        # onefile 语义（每次启动解压到临时目录），对常驻服务是负优化。
        assert "MERGE(a_service" not in server_spec
        assert "a_service.binaries + a_sync.binaries + a_desktop.binaries" in server_spec
        assert "import collect_submodules" not in server_spec
        assert "webview.platforms.edgechromium" in server_spec
        assert "webview.platforms.winforms" in server_spec
        assert "ShuCunManagementService" in server_spec
        assert "ShuCunSyncAgent" in server_spec
        assert "ShuCunDesktop" in server_spec
        # 运行期按需读取的迁移脚本不止 m014（m011 审计表 / m012 安全档案树 /
        # m028 应急检查种子），必须整目录打包，否则冻结态直接 FileNotFoundError。
        assert 'os.path.join(ROOT, "scripts", "migrations"), os.path.join("scripts", "migrations")' in server_spec
        for runtime_sql in (
            "m011_ddl_audit.sql",
            "m012_safety_nodes.sql",
            "m014_import_profiles.sql",
            "m028_emergency_safety_check.sql",
        ):
            assert (ROOT / "scripts" / "migrations" / runtime_sql).is_file()
        # tkinter 是桌面壳自身依赖（launcher.py 用 tk 画启动壳），excludes 拦不住
        # hook-_tkinter.py 注入的 _tcl_data/_tk_data；体积裁剪改在 Analysis 之后。
        assert "prune_tcl_tk_datas" not in server_spec
        assert "prune_tcl_tk_datas" not in client_spec
        assert "import collect_submodules" not in client_spec
        assert "webview.platforms.edgechromium" in client_spec
        assert "ShuCunClient" in client_spec

        for token in [
            "192.168.1.100",
            "192.168.1.101",
            "interval_sec = 900",
            "--startup manual install",
            "--startup auto install",
            "onlyifdoesntexist",
            "remoteip=",
            "ShuCunBiz5000",
            "ShuCunSync5001",
            "{commonappdata}\\ShucunManagement",
        ]:
            assert token in server_iss, f"server_setup.iss 缺少 {token}"

        assert "192.168.1.100" in client_iss
        assert "192.168.1.101" in client_iss
        assert "deploy\\server.spec" in build_bat
        assert "deploy\\client.spec" in build_bat

        # Inno Setup 6 官方包不带简体中文，也不把 ISCC 加进 PATH；两者都必须在仓库内兜底，
        # 否则干净打包机上第 3/4 步会静默跳过或直接编译失败。
        for iss in (server_iss, client_iss):
            assert "languages\\ChineseSimplified.isl" in iss
            assert "compiler:Languages\\ChineseSimplified.isl" not in iss
        assert (ROOT / "deploy" / "languages" / "ChineseSimplified.isl").is_file()
        assert "ISCC" in build_bat
        assert "%LocalAppData%\\Programs\\Inno Setup 6\\ISCC.exe" in build_bat
        assert '"%ISCC%" /DMyAppVersion=%APP_VER% deploy\\server_setup.iss' in build_bat
        assert '"%ISCC%" /DMyAppVersion=%APP_VER% deploy\\client_setup.iss' in build_bat

    def test_legacy_localappdata_data_is_migrated_once(self, tmp_path, monkeypatch):
        import run_server

        legacy = tmp_path / "LocalAppData" / "ShucunManagement"
        (legacy / "data").mkdir(parents=True)
        (legacy / "uploads" / "cert").mkdir(parents=True)
        conn = sqlite3.connect(legacy / "data" / "shucun.db")
        conn.execute("CREATE TABLE marker (v TEXT)")
        conn.execute("INSERT INTO marker VALUES ('legacy-db')")
        conn.commit()
        conn.close()
        (legacy / "uploads" / "cert" / "old.txt").write_text("old-file", encoding="utf-8")
        (legacy / "secret.key").write_text("legacy-secret", encoding="utf-8")
        (legacy / "key_meta.json").write_text('{"version": 1}', encoding="utf-8")

        monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "NoProgramData"))
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LocalAppData"))
        monkeypatch.setenv("SHUCUN_DATA_DIR", str(tmp_path / "ProgramData" / "ShucunManagement"))
        paths = run_server.ensure_user_dirs()
        assert run_server.migrate_legacy_data_dir(paths) is True
        conn = sqlite3.connect(tmp_path / "ProgramData" / "ShucunManagement" / "data" / "shucun.db")
        assert conn.execute("SELECT v FROM marker").fetchone()[0] == "legacy-db"
        conn.close()
        assert (tmp_path / "ProgramData" / "ShucunManagement" / "uploads" / "cert" / "old.txt").read_text(encoding="utf-8") == "old-file"
        assert (tmp_path / "ProgramData" / "ShucunManagement" / "key_meta.json").exists()
        assert legacy.exists()  # 旧目录保留，可回滚

        # 目标库已存在时绝不覆盖
        (tmp_path / "ProgramData" / "ShucunManagement" / "data" / "shucun.db").write_bytes(b"new-db")
        assert run_server.migrate_legacy_data_dir(paths) is False
        assert (tmp_path / "ProgramData" / "ShucunManagement" / "data" / "shucun.db").read_bytes() == b"new-db"

    def test_import_profiles_seed_is_idempotent(self, tmp_path, monkeypatch):
        import run_server

        db_path = tmp_path / "seed.db"
        conn = sqlite3.connect(db_path)
        conn.execute(
            "CREATE TABLE import_profiles (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "profile_key VARCHAR(40) NOT NULL UNIQUE, name VARCHAR(120) NOT NULL, "
            "is_builtin BOOLEAN NOT NULL DEFAULT 0, catalog_version VARCHAR(20), "
            "mapping_json TEXT NOT NULL, default_policy VARCHAR(20), "
            "required_permission VARCHAR(60), created_by VARCHAR(50), "
            "created_at DATETIME, updated_at DATETIME)"
        )
        conn.commit()
        conn.close()

        assert run_server.ensure_import_profiles_seeded(str(db_path)) is True
        assert run_server.ensure_import_profiles_seeded(str(db_path)) is False
        conn = sqlite3.connect(db_path)
        keys = [r[0] for r in conn.execute("SELECT profile_key FROM import_profiles").fetchall()]
        conn.close()
        assert keys.count("standard_v1") == 1

    def test_import_profiles_seed_finds_sql_under_internal_in_onedir(self, tmp_path, monkeypatch):
        """onedir 打包后 datas 在 exe 同级 _internal，m014 必须能被找到并执行。"""
        import run_server

        app_dir = tmp_path / "app"
        migrations = app_dir / "_internal" / "scripts" / "migrations"
        migrations.mkdir(parents=True)
        sql_src = ROOT / "scripts" / "migrations" / "m014_import_profiles.sql"
        (migrations / "m014_import_profiles.sql").write_text(
            sql_src.read_text(encoding="utf-8"), encoding="utf-8"
        )

        db_path = tmp_path / "fresh.db"
        conn = sqlite3.connect(db_path)
        conn.execute(
            "CREATE TABLE import_profiles (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "profile_key VARCHAR(40) NOT NULL UNIQUE, name VARCHAR(120) NOT NULL, "
            "is_builtin BOOLEAN NOT NULL DEFAULT 0, catalog_version VARCHAR(20), "
            "mapping_json TEXT NOT NULL, default_policy VARCHAR(20), "
            "required_permission VARCHAR(60), created_by VARCHAR(50), "
            "created_at DATETIME, updated_at DATETIME)"
        )
        conn.commit()
        conn.close()

        monkeypatch.setattr(run_server, "APP_DIR", str(app_dir))
        monkeypatch.delattr(sys, "_MEIPASS", raising=False)

        assert run_server.ensure_import_profiles_seeded(str(db_path)) is True

    def test_load_config_survives_read_only_install_dir(self, tmp_path, monkeypatch):
        """安装目录在 Program Files 时 config.ini 回写失败，不能让服务起不来。"""
        import run_server

        cfg = tmp_path / "config.ini"
        cfg.write_text("[server]\nhost = 0.0.0.0\nport = 5000\n", encoding="utf-8")
        monkeypatch.setattr(run_server, "CONFIG_FILE", str(cfg))

        def _deny(*args, **kwargs):
            raise PermissionError(13, "Permission denied", str(cfg))

        monkeypatch.setattr(run_server, "open", _deny, raising=False)
        result = run_server.load_config()

        assert result.get("server", "port") == "5000"
        assert result.get("server", "host") == "0.0.0.0"

    def test_sync_config_written_by_installer_is_readable(self, tmp_path):
        import sync_agent

        (tmp_path / "sync_config.ini").write_text(
            "[sync]\nrole = standby\npeer_ip = 192.168.1.100\nsync_port = 5001\n"
            "biz_port = 5000\nsync_token = ShucunSync2026\ninterval_sec = 900\n",
            encoding="utf-8",
        )
        cfg = sync_agent.load_sync_config(str(tmp_path))
        assert cfg["role"] == "standby"
        assert cfg["peer_ip"] == "192.168.1.100"
        assert cfg["interval_sec"] == 900
        assert cfg["sync_token"] == "ShucunSync2026"
