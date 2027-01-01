"""Security and lifecycle tests for Phase 11 desktop backend, grant model, and Tauri hardening."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from localcode.ui import create_app, validate_safe_project_folder


def _desktop_headers(token: str, port: int = 8765) -> dict[str, str]:
    return {
        "Host": f"127.0.0.1:{port}",
        "Origin": f"http://127.0.0.1:{port}",
        "X-Localcode-Token": token,
    }


def test_desktop_token_host_origin_and_no_cors_enforcement(tmp_path: Path) -> None:
    token = "secret-one-time-token-123456"
    app = create_app(None, desktop_mode=True, auth_token=token, bound_port=8765)
    client = TestClient(app, base_url="http://127.0.0.1:8765")

    # 1. Missing token rejected on every endpoint (including / and /api/project)
    r_root_no_tok = client.get("/", headers={"Host": "127.0.0.1:8765"})
    assert r_root_no_tok.status_code == 401
    r_api_no_tok = client.get("/api/project", headers={"Host": "127.0.0.1:8765"})
    assert r_api_no_tok.status_code == 401

    # 2. Wrong token rejected
    r_bad_tok = client.get("/api/project", headers=_desktop_headers("wrong-token"))
    assert r_bad_tok.status_code == 401

    # 3. Wrong Host rejected
    r_bad_host = client.get(
        "/api/project",
        headers={"Host": "evil.com:8765", "X-Localcode-Token": token},
    )
    assert r_bad_host.status_code == 403

    # 4. Wrong Origin rejected (external site & wrong local port)
    r_evil_orig = client.get(
        "/api/project",
        headers={
            "Host": "127.0.0.1:8765",
            "Origin": "https://evil.example.com",
            "X-Localcode-Token": token,
        },
    )
    assert r_evil_orig.status_code == 403

    r_other_port = client.get(
        "/api/project",
        headers={
            "Host": "127.0.0.1:8765",
            "Origin": "http://localhost:3000",
            "X-Localcode-Token": token,
        },
    )
    assert r_other_port.status_code == 403

    # 5. Sec-Fetch-Site: cross-site rejected
    r_cross_site = client.get(
        "/api/project",
        headers={
            **_desktop_headers(token),
            "Sec-Fetch-Site": "cross-site",
        },
    )
    assert r_cross_site.status_code == 403

    # 6. Valid token + Origin succeeds with NO CORS headers
    r_ok = client.get("/api/project", headers=_desktop_headers(token))
    assert r_ok.status_code == 200
    assert r_ok.json()["granted"] is False
    assert "access-control-allow-origin" not in {k.lower() for k in r_ok.headers}


def test_refuses_all_dangerous_folders() -> None:
    from fastapi import HTTPException

    repo_root = Path(__file__).resolve().parent.parent
    dangerous_candidates: list[Path] = [
        Path("C:/"),
        Path.home(),
        repo_root,
        repo_root / "src" / "localcode",
    ]
    for candidate in [
        Path("C:/Windows"),
        Path("C:/Windows/System32"),
        Path("C:/Program Files"),
        Path("C:/ProgramData"),
        Path.home() / "AppData",
        Path.home() / "AppData" / "Local" / "Temp",
    ]:
        if candidate.exists():
            dangerous_candidates.append(candidate)

    for folder in dangerous_candidates:
        with pytest.raises(HTTPException) as exc_info:
            validate_safe_project_folder(folder)
        assert exc_info.value.status_code == 403
        assert "Refused dangerous folder" in exc_info.value.detail


def test_desktop_grant_lifecycle_enforced_by_backend_and_revoked_on_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Isolate protected AppData env vars only for this synthetic valid-project test
    fake_appdata = tmp_path / "fake_appdata"
    fake_appdata.mkdir()
    monkeypatch.setenv("APPDATA", str(fake_appdata / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(fake_appdata / "Local"))

    from localcode import ui as ui_mod

    monkeypatch.setattr(
        ui_mod,
        "_protected_system_dirs",
        lambda: [("FakeAppData", fake_appdata.resolve())],
    )
    fake_repo = tmp_path / "fake_localcode_repo"
    fake_repo.mkdir()
    monkeypatch.setattr(ui_mod, "_LOCALCODE_REPO_ROOT", fake_repo.resolve())

    proj = tmp_path / "user_project"
    proj.mkdir()
    other = tmp_path / "other_project"
    other.mkdir()

    token = "session-tok-abc"
    headers = _desktop_headers(token)
    app = create_app(None, desktop_mode=True, auth_token=token, bound_port=8765)
    client = TestClient(app, base_url="http://127.0.0.1:8765")

    # Starts ungranted -> backend rejects project/spec/run endpoints with 403
    assert client.get("/api/modules", headers=headers).status_code == 403
    assert client.get("/api/results", headers=headers).status_code == 403
    assert client.post("/api/specs/validate", headers=headers, json={"module_id": "01_a", "markdown": "x"}).status_code == 403

    # Unconfirmed grant rejected
    assert client.post("/api/grant", headers=headers, json={"path": str(proj), "confirmed": False}).status_code == 400

    # Confirmed grant grants access without auto-initializing .agent/
    g_res = client.post("/api/grant", headers=headers, json={"path": str(proj), "confirmed": True})
    assert g_res.status_code == 200
    assert g_res.json()["granted"] is True
    assert g_res.json()["initialized"] is False
    assert not (proj / ".agent" / "config.yaml").exists()

    # Separate confirmed init initializes .agent/ with sandbox: docker by default in desktop mode
    i_res = client.post("/api/project/init", headers=headers, json={"confirmed": True, "init_git": False})
    assert i_res.status_code == 200
    assert i_res.json()["initialized"] is True
    assert i_res.json()["sandbox"] == "docker"
    cfg_raw = yaml.safe_load((proj / ".agent" / "config.yaml").read_text(encoding="utf-8"))
    assert cfg_raw["sandbox"] == "docker"

    # Backend rejects operations targeting another folder outside granted_root
    r_mismatch = client.post(
        "/api/specs/validate",
        headers=headers,
        json={"module_id": "01_x", "markdown": "# x", "project_root": str(other)},
    )
    assert r_mismatch.status_code == 403
    assert "outside the granted folder" in r_mismatch.json()["detail"]
    assert client.get("/api/results", headers=headers, params={"file": "../other_project/secret.txt"}).status_code == 400

    # Revoke immediately blocks backend endpoints again
    rev = client.post("/api/grant/revoke", headers=headers)
    assert rev.status_code == 200
    assert rev.json()["revoked"] is True
    assert client.get("/api/modules", headers=headers).status_code == 403

    # Simulated app restart (new app instance) also starts ungranted
    restarted = create_app(None, desktop_mode=True, auth_token="new-tok", bound_port=8765)
    c2 = TestClient(restarted, base_url="http://127.0.0.1:8765")
    assert c2.get("/api/project", headers=_desktop_headers("new-tok")).json()["granted"] is False
    assert c2.get("/api/modules", headers=_desktop_headers("new-tok")).status_code == 403


def test_desktop_child_process_random_port_and_token_enforcement() -> None:
    import socket

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    cli = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        cli.settimeout(0.5)
        cli.connect(srv.getsockname())
    except OSError:
        pytest.skip("Loopback TCP sockets are blocked in this sandbox.")
    finally:
        cli.close()
        srv.close()

    token = "live-child-proc-token-98765"
    env = os.environ.copy()
    env["LOCALCODE_UI_TOKEN"] = token
    env["LOCALCODE_DESKTOP_MODE"] = "1"
    env["PYTHONUNBUFFERED"] = "1"

    proc = subprocess.Popen(
        [sys.executable, "-m", "localcode.cli", "ui", "--desktop", "--port", "0"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdout is not None
        url = ""
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            line = proc.stdout.readline()
            if not line and proc.poll() is not None:
                err_out = proc.stderr.read() if proc.stderr else ""
                raise AssertionError(f"Backend exited early ({proc.returncode}): {err_out}")
            if line.startswith("LOCALCODE_UI_URL="):
                url = line.split("=", 1)[1].strip()
                break
        assert url.startswith("http://127.0.0.1:")

        with httpx.Client(timeout=5.0) as http:
            assert http.get(f"{url}/api/project").status_code == 401
            assert http.get(
                f"{url}/api/project",
                headers={"X-Localcode-Token": "bad"},
            ).status_code == 401
            assert http.get(
                f"{url}/api/project",
                headers={"X-Localcode-Token": token, "Origin": "https://evil.example"},
            ).status_code == 403
            ok = http.get(f"{url}/api/project", headers={"X-Localcode-Token": token, "Origin": url})
            assert ok.status_code == 200
            assert ok.json()["granted"] is False
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def test_tauri_config_and_capabilities_are_hardened() -> None:
    repo = Path(__file__).resolve().parent.parent
    conf = json.loads((repo / "desktop" / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    caps = json.loads((repo / "desktop" / "src-tauri" / "capabilities" / "default.json").read_text(encoding="utf-8"))

    csp = conf["app"]["security"]["csp"]
    assert "connect-src 'none'" in csp
    assert "object-src 'none'" in csp
    assert "https://" not in csp
    assert "updater" not in conf.get("plugins", {})

    perms = set(caps["permissions"])
    assert "dialog:allow-open" in perms
    assert not any(p.startswith(("shell:", "fs:", "http:", "process:")) for p in perms)

    # build_windows.ps1 must keep Start Menu shortcut strictly opt-in (-CreateShortcut) with explicit confirmation
    build_script = (repo / "desktop" / "build_windows.ps1").read_text(encoding="utf-8")
    assert "[switch]$CreateShortcut" in build_script
    assert "[switch]$NoShortcut" not in build_script
    assert 'Read-Host "Type YES to confirm creating this Start Menu shortcut"' in build_script
    assert "Shortcut path to write outside" in build_script
