"""Real WebView2 / desktop UI tests verifying strict CSP, buttons, tabs, and error panel."""

from __future__ import annotations

import base64
import json
import os
import socket
import struct
import subprocess
import time
import urllib.request
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from localcode.test_guard import safe_make_workspace, safe_rmtree
from localcode.ui import create_app

REPO_ROOT = Path(__file__).resolve().parents[1]
DESKTOP_EXE = REPO_ROOT / "desktop" / "dist" / "localcode-desktop" / "localcode-desktop.exe"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _cdp_eval(ws_url: str, expr: str, *, await_promise: bool = True, timeout: float = 15.0) -> object:
    host_port, path = ws_url[5:].split("/", 1)
    host, port = host_port.split(":")
    s = socket.create_connection((host, int(port)), timeout=timeout)
    try:
        key = base64.b64encode(os.urandom(16)).decode()
        s.sendall(
            f"GET /{path} HTTP/1.1\r\n"
            f"Host: {host_port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n".encode()
        )
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += s.recv(4096)

        payload = json.dumps(
            {
                "id": 1,
                "method": "Runtime.evaluate",
                "params": {
                    "expression": expr,
                    "awaitPromise": await_promise,
                    "returnByValue": True,
                },
            }
        ).encode()
        mask = os.urandom(4)
        hdr = bytearray([0x81])
        if len(payload) < 126:
            hdr.append(0x80 | len(payload))
        else:
            hdr.extend([0x80 | 126, *struct.pack("!H", len(payload))])
        hdr.extend(mask)
        s.sendall(bytes(hdr) + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

        while True:
            b1, b2 = s.recv(2)
            ln = b2 & 0x7F
            if ln == 126:
                ln = struct.unpack("!H", s.recv(2))[0]
            elif ln == 127:
                ln = struct.unpack("!Q", s.recv(8))[0]
            data = b""
            while len(data) < ln:
                data += s.recv(ln - len(data))
            msg = json.loads(data.decode("utf-8", "replace"))
            if msg.get("id") == 1:
                if "exceptionDetails" in msg.get("result", {}):
                    raise AssertionError(f"JS exception: {msg['result']['exceptionDetails']}")
                return msg.get("result", {}).get("result", {}).get("value")
    finally:
        s.close()


def test_ui_csp_no_unsafe_inline_and_app_js_served(tmp_path: Path) -> None:
    conf = json.loads((REPO_ROOT / "desktop" / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    csp = conf["app"]["security"]["csp"]
    assert "script-src 'self';" in csp
    assert "script-src 'self' 'unsafe-inline'" not in csp

    ui_html = (REPO_ROOT / "src" / "localcode" / "ui_static" / "index.html").read_text(encoding="utf-8")
    desk_html = (REPO_ROOT / "desktop" / "frontend" / "index.html").read_text(encoding="utf-8")
    ui_js = (REPO_ROOT / "src" / "localcode" / "ui_static" / "app.js").read_text(encoding="utf-8")
    desk_js = (REPO_ROOT / "desktop" / "frontend" / "app.js").read_text(encoding="utf-8")

    assert ui_html == desk_html
    assert ui_js == desk_js
    assert "onclick=" not in ui_html
    assert "oninput=" not in ui_html
    assert "onchange=" not in ui_html
    assert "<script>" not in ui_html
    assert 'src="/app.js"' in ui_html

    client = TestClient(create_app(tmp_path))
    r_js = client.get("/app.js")
    assert r_js.status_code == 200
    assert "application/javascript" in r_js.headers["content-type"]
    assert "bindListeners" in r_js.text


def test_desktop_webview2_buttons_tabs_and_error_panel() -> None:
    if not DESKTOP_EXE.is_file():
        pytest.skip(f"Desktop binary not built at {DESKTOP_EXE}")

    ws = safe_make_workspace(prefix="ui_wv2_")
    wv2_dir = ws / "wv2_data"
    wv2_dir.mkdir()
    parent_dir = ws / "projects"
    parent_dir.mkdir()
    cdp_port = _free_port()

    env = os.environ.copy()
    env["WEBVIEW2_USER_DATA_FOLDER"] = str(wv2_dir)
    env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = f"--remote-debugging-port={cdp_port}"
    env["LOCALCODE_PYTHON"] = str(REPO_ROOT / ".venv" / "Scripts" / "python.exe")

    proc = subprocess.Popen([str(DESKTOP_EXE)], env=env)
    try:
        ws_url = ""
        for _ in range(80):
            try:
                tabs = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json", timeout=1).read())
                if tabs and tabs[0].get("webSocketDebuggerUrl"):
                    ws_url = tabs[0]["webSocketDebuggerUrl"]
                    break
            except Exception:
                time.sleep(0.25)
        assert ws_url, "WebView2 CDP did not become reachable"

        # Wait for async loadHealth to finish on startup (verifies non-blocking IPC + self-check)
        ready_state = None
        for _ in range(80):
            ready_state = _cdp_eval(
                ws_url,
                """(() => ({
                  errOpen: document.getElementById('ui-error-panel')?.classList.contains('open'),
                  errText: document.getElementById('ui-error-text')?.textContent,
                  hdrProj: document.getElementById('hdr-project')?.textContent,
                  hdrDocker: document.getElementById('hdr-docker')?.textContent,
                }))()""",
                await_promise=False,
            )
            if ready_state and ready_state["hdrDocker"] != "Docker: -":
                break
            time.sleep(0.3)

        assert ready_state is not None
        assert ready_state["errOpen"] is False, f"Unexpected UI error on load: {ready_state['errText']}"
        assert ready_state["hdrProj"] == "project: (no folder granted)"
        assert ready_state["hdrDocker"] in {"Docker: PASS", "Docker: FAIL"}

        # 1. Click tab switches (Run -> Plan -> Spec)
        tab_res = _cdp_eval(
            ws_url,
            """(() => {
              document.querySelector('.tab-btn[data-tab="run"]').click();
              const runActive = document.getElementById('tab-run').classList.contains('active');
              document.querySelector('.tab-btn[data-tab="plan"]').click();
              const planActive = document.getElementById('tab-plan').classList.contains('active');
              document.querySelector('.tab-btn[data-tab="spec"]').click();
              const specActive = document.getElementById('tab-spec').classList.contains('active');
              return { runActive, planActive, specActive };
            })()""",
            await_promise=False,
        )
        assert tab_res == {"runActive": True, "planActive": True, "specActive": True}

        # 2. Click Refresh button and verify it completes cleanly
        ref_res = _cdp_eval(
            ws_url,
            """(async () => {
              document.getElementById('btn-refresh').click();
              await new Promise((r) => setTimeout(r, 800));
              return {
                errOpen: document.getElementById('ui-error-panel').classList.contains('open'),
                hdrProj: document.getElementById('hdr-project').textContent,
              };
            })()""",
        )
        assert ref_res["errOpen"] is False

        # 3. Click Load Template & Check Now in Spec Editor (exercises /api/specs/validate)
        spec_res = _cdp_eval(
            ws_url,
            """(async () => {
              document.getElementById('spec-id-input').value = '01_demo';
              document.getElementById('btn-load-template').click();
              document.getElementById('btn-spec-check').click();
              await new Promise((r) => setTimeout(r, 500));
              return {
                hasText: document.getElementById('spec-editor-text').value.includes('## Examples'),
                valText: document.getElementById('spec-validation-status').textContent,
              };
            })()""",
        )
        assert spec_res["hasText"] is True
        assert "No project folder is granted" in spec_res["valText"]

        # Verify error panel opened on HTTP 400 and Dismiss button closes it
        err_dismiss = _cdp_eval(
            ws_url,
            """(() => {
              const wasOpen = document.getElementById('ui-error-panel').classList.contains('open');
              document.getElementById('btn-dismiss-error').click();
              const nowOpen = document.getElementById('ui-error-panel').classList.contains('open');
              return { wasOpen, nowOpen };
            })()""",
            await_promise=False,
        )
        assert err_dismiss == {"wasOpen": True, "nowOpen": False}

        # 4. Click New Project... with dialog.open stubbed (verify button fires & error panel catches repo-inside refusal)
        parent_js = json.dumps(str(parent_dir))
        new_proj_res = _cdp_eval(
            ws_url,
            f"""(async () => {{
              window.alert = () => {{}};
              try {{
                Object.defineProperty(window.__TAURI__.dialog, 'open', {{ value: async () => {parent_js}, configurable: true }});
              }} catch (_e) {{
                // If frozen, test non-desktop fallback or skip dialog override
                return {{ skippedDialog: true }};
              }}
              document.getElementById('btn-desktop-new').click();
              await new Promise((r) => setTimeout(r, 500));
              return {{
                skippedDialog: false,
                errOpen: document.getElementById('ui-error-panel').classList.contains('open'),
                errText: document.getElementById('ui-error-text').textContent,
              }};
            }})()""",
        )
        if not new_proj_res.get("skippedDialog"):
            assert new_proj_res["errOpen"] is True
            assert "Folder Validation" in new_proj_res["errText"]
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        time.sleep(1.0)
        safe_rmtree(ws)
