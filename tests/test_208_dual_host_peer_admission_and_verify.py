# -*- coding: utf-8 -*-
"""Patch 208：备机无感准入、安装器 peer_ip 防呆与双机部署一键核验。"""
import json
import re
from pathlib import Path

import pytest


BASE = Path(__file__).resolve().parent.parent
PEER_IP = "192.168.1.101"
TOKEN = "ShucunSync2026"


@pytest.fixture()
def app(tmp_path, monkeypatch):
    db_path = str(tmp_path / "shucun.db")
    import config

    monkeypatch.setenv("SHUCUN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SHUCUN_DB_PATH", db_path)
    monkeypatch.setenv("SHUCUN_UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setenv("SHUCUN_BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setenv("SHUCUN_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("SHUCUN_TEMP_DIR", str(tmp_path / "temp"))
    monkeypatch.setenv("SHUCUN_DEVICE_ADMISSION", "1")
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(
        config.Config,
        "SQLALCHEMY_DATABASE_URI",
        f"sqlite:///{db_path}?check_same_thread=False",
    )
    for name in ("uploads", "backups", "logs", "temp", "data"):
        (tmp_path / name).mkdir(parents=True, exist_ok=True)

    from utils import device_auth
    from app import create_app

    device_auth.reset_cache()
    application = create_app()
    application.config["TESTING"] = True
    return application


def _peer_config(*, role="primary", peer_ip=PEER_IP, token=TOKEN):
    return {
        "role": role,
        "peer_ip": peer_ip,
        "sync_token": token,
        "sync_port": 5001,
        "biz_port": 5000,
    }


def _mock_sync_config(monkeypatch, cfg):
    import sync_agent

    monkeypatch.setattr(sync_agent, "load_sync_config", lambda data_dir=None: dict(cfg))


def _post_peer(client, remote, token=TOKEN):
    return client.post(
        "/device/peer-handshake",
        json={"sync_token": token},
        environ_base={"REMOTE_ADDR": remote},
    )


def test_peer_handshake_public_endpoint_listed():
    from utils.permissions import PUBLIC_ENDPOINTS

    assert "device_handshake.peer_handshake" in PUBLIC_ENDPOINTS


def test_peer_handshake_issues_token_and_cookie_for_exact_peer(app, monkeypatch):
    _mock_sync_config(monkeypatch, _peer_config())
    client = app.test_client()
    peer_env = {"REMOTE_ADDR": PEER_IP}

    assert client.get("/", environ_base=peer_env).status_code == 403

    response = _post_peer(client, PEER_IP)
    assert response.status_code == 200
    body = response.get_json()
    assert body["success"] is True
    assert body["data"]["status"] == "approved"
    token = body["data"]["token"]
    assert token

    login = client.get(f"/auth/login?device_token={token}", environ_base=peer_env)
    assert login.status_code == 200
    assert client.get("/", environ_base=peer_env).status_code != 403


@pytest.mark.parametrize("remote", ["192.168.1.222", "127.0.0.1", "::1"])
def test_peer_handshake_rejects_wrong_or_loopback_source(app, monkeypatch, remote):
    _mock_sync_config(monkeypatch, _peer_config())
    response = _post_peer(app.test_client(), remote)

    assert response.status_code == 403
    assert response.get_json()["success"] is False
    assert "来源地址" in response.get_json()["msg"]


def test_peer_handshake_rejects_bad_token(app, monkeypatch):
    _mock_sync_config(monkeypatch, _peer_config())
    response = _post_peer(app.test_client(), PEER_IP, token="WrongSync2026")

    assert response.status_code == 403
    assert response.get_json()["success"] is False


@pytest.mark.parametrize(
    "cfg, message",
    [
        (_peer_config(role="standby"), "非双机主用机"),
        (_peer_config(peer_ip=""), "未配置备机固定 IP"),
        (_peer_config(token="short"), "未配置有效同步密钥"),
    ],
)
def test_peer_handshake_rejects_invalid_primary_config(app, monkeypatch, cfg, message):
    _mock_sync_config(monkeypatch, cfg)
    response = _post_peer(app.test_client(), PEER_IP, token=str(cfg.get("sync_token") or ""))

    assert response.status_code == 403
    assert response.get_json()["success"] is False
    assert message in response.get_json()["msg"]


def test_build_peer_entry_url_uses_direct_handshake(monkeypatch):
    import launcher

    captured = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def read(self):
            return json.dumps(
                {"success": True, "data": {"status": "approved", "token": "peer-token"}}
            ).encode("utf-8")

    def fake_open_direct(request, timeout=0):
        captured["url"] = request.full_url
        captured["body"] = json.loads(request.data.decode("utf-8"))
        captured["timeout"] = timeout
        return FakeResponse()

    import sync_agent

    monkeypatch.setattr(sync_agent, "_open_direct_request", fake_open_direct)
    url = launcher.build_peer_entry_url(_peer_config(role="standby"), 5000)

    assert captured["url"] == f"http://{PEER_IP}:5000/device/peer-handshake"
    assert captured["body"] == {"sync_token": TOKEN}
    assert url == f"http://{PEER_IP}:5000/auth/login?device_token=peer-token"


@pytest.mark.parametrize("peer_ip", ["", "8.8.8.8", "example.com"])
def test_build_peer_entry_url_rejects_missing_or_non_lan_peer(monkeypatch, peer_ip):
    import launcher
    import sync_agent

    called = []
    monkeypatch.setattr(sync_agent, "_open_direct_request", lambda *a, **k: called.append(True))
    assert launcher.build_peer_entry_url(_peer_config(role="standby", peer_ip=peer_ip), 5000) == ""
    assert called == []


def test_launcher_warns_when_standby_and_primary_both_listen(tmp_path, monkeypatch):
    import launcher
    import sync_agent

    cfg = _peer_config(role="standby")
    cfg["data_dir"] = str(tmp_path)
    monkeypatch.setattr(sync_agent, "load_sync_config", lambda: cfg)
    monkeypatch.setattr(launcher, "is_port_open", lambda port, host="127.0.0.1", timeout=0.8: True)
    monkeypatch.setattr(launcher, "request_key_status", lambda port: {"unlocked": True})

    result = launcher.LauncherWebBridge().probe_startup_state()
    assert result["auto_action"] == "already_unlocked"
    assert "主备同步已暂停" in result["status_hint"]


def test_server_iss_peer_ip_and_service_registration_guardrails():
    iss = (BASE / "deploy" / "server_setup.iss").read_text(encoding="utf-8")

    for token in (
        "function IsValidIPv4(",
        "function IsLocalMachineIp(",
        "if not IsValidIPv4(PeerIp) then",
        "if IsLocalMachineIp(PeerIp) then",
        "if Length(SyncTok) < 8 then",
        "后台业务服务注册返回码异常",
        "主备同步服务注册返回码异常",
        "Source: \"verify_server_deploy.bat\"",
        "双机部署一键核验",
    ):
        assert token in iss, f"server_setup.iss missing {token}"
    assert "skipifsilent" in iss
    assert "postinstall" in iss


def test_verify_script_requires_admin_and_checks_repair_results():
    script = (BASE / "deploy" / "verify_server_deploy.bat").read_text(encoding="utf-8")

    for token in (
        "fltmc >nul 2>&1",
        "当前未以管理员身份运行",
        "FIX_FAILED=0",
        "if errorlevel 1",
        "修复未全部成功",
        "所有核验项全部通过，系统部署正常",
        "emergency_active",
        "严禁自动停服",
        "remoteip=!PEER_IP!",
    ):
        assert token in script, f"verify script missing {token}"
    assert not re.search(r"(?m)[ \t]+$", script)
