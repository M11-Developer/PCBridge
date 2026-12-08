from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

import pcbridge
from pcbridge import Handler, State


@pytest.fixture()
def server(state: State):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.state = state  # type: ignore[attr-defined]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()
    thread.join(timeout=5)


def base(server) -> str:
    return f"http://127.0.0.1:{server.server_address[1]}"


def call(server, method: str, path: str, body: dict | None = None,
         headers: dict | None = None, timeout: float = 5) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base(server) + path, data=data, method=method,
                                 headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def test_health(server):
    code, body = call(server, "GET", "/health")
    assert code == 200 and body["ok"] is True


def test_unknown_route(server):
    code, body = call(server, "GET", "/nope")
    assert code == 404 and body["ok"] is False


def test_v1_status_requires_session(server):
    code, body = call(server, "GET", "/v1/status")
    assert code == 401 and body["ok"] is False


def test_v1_call_requires_session(server):
    code, body = call(server, "POST", "/v1/call", {"tool": "list_projects", "args": {}})
    assert code == 401 and body["ok"] is False


def test_local_status_is_local_only(server):
    code, body = call(server, "GET", "/local/status")
    assert code == 200 and body["ok"] is True
    code, body = call(server, "GET", "/local/status", headers={"Host": "example.com"})
    assert code == 403
    code, body = call(server, "GET", "/local/status", headers={"Cf-RAY": "abc"})
    assert code == 403


def test_extension_routes_require_extension_origin(server):
    code, _ = call(server, "POST", "/local/hello")
    assert code == 403
    code, body = call(server, "POST", "/local/hello",
                      headers={"Origin": "chrome-extension://abc"})
    assert code == 200 and body["ok"] is True


def test_extension_info_returns_token_and_bootstrap(server, state: State):
    state.public_url = "https://test.trycloudflare.com"
    code, body = call(server, "POST", "/local/info",
                      headers={"Origin": "chrome-extension://abc"})
    assert code == 200 and body["ok"] is True
    assert body["token"] and body["bootstrap"].startswith("You can operate")
    assert "RELAY=https://test.trycloudflare.com" in body["bootstrap"]


def test_agent_call_with_session_token(server, state: State):
    state.public_url = "https://test.trycloudflare.com"
    _, info = call(server, "POST", "/local/info", headers={"Origin": "chrome-extension://abc"})
    token = info["token"]
    code, status = call(server, "GET", "/v1/status", headers={"Authorization": f"Bearer {token}"})
    assert code == 200 and status["device_online"] is True
    code, body = call(server, "POST", "/v1/call",
                      {"tool": "list_projects", "args": {}},
                      {"Authorization": f"Bearer {token}"})
    assert code == 200 and body["ok"] is True
    assert body["result"]["projects"] == []


def test_agent_call_unknown_tool(server, state: State):
    state.public_url = "https://test.trycloudflare.com"
    _, info = call(server, "POST", "/local/info", headers={"Origin": "chrome-extension://abc"})
    code, body = call(server, "POST", "/v1/call",
                      {"tool": "does_not_exist", "args": {}},
                      {"Authorization": f"Bearer {info['token']}"})
    assert code == 200 and body["ok"] is False


def test_agent_call_refused_by_policy(server, state: State):
    state.public_url = "https://test.trycloudflare.com"
    _, info = call(server, "POST", "/local/info", headers={"Origin": "chrome-extension://abc"})
    code, body = call(server, "POST", "/v1/call",
                      {"tool": "read_file", "args": {"path": "/etc/hostname"}},
                      {"Authorization": f"Bearer {info['token']}"})
    assert code == 200 and body["ok"] is False and "outside" in body["error"]


def test_kill_and_resume(server, state: State):
    state.public_url = "https://test.trycloudflare.com"
    _, info = call(server, "POST", "/local/info", headers={"Origin": "chrome-extension://abc"})
    old_token = info["token"]
    code, body = call(server, "POST", "/local/kill")
    assert code == 200 and body["killed"] is True
    code, _ = call(server, "GET", "/v1/status", headers={"Authorization": f"Bearer {old_token}"})
    assert code == 423
    code, body = call(server, "POST", "/local/resume")
    assert code == 200 and body["killed"] is False
    _, info2 = call(server, "POST", "/local/info", headers={"Origin": "chrome-extension://abc"})
    assert info2["token"] != old_token


def test_bad_json_body(server, state: State):
    state.public_url = "https://test.trycloudflare.com"
    _, info = call(server, "POST", "/local/info", headers={"Origin": "chrome-extension://abc"})
    req = urllib.request.Request(base(server) + "/v1/call", data=b"not json", method="POST",
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {info['token']}"})
    try:
        urllib.request.urlopen(req, timeout=5)
        pytest.fail("expected an error")
    except urllib.error.HTTPError as exc:
        assert exc.code == 400


def test_oversize_body_rejected(server, state: State):
    state.public_url = "https://test.trycloudflare.com"
    _, info = call(server, "POST", "/local/info", headers={"Origin": "chrome-extension://abc"})
    req = urllib.request.Request(base(server) + "/v1/call", data=b"x" * (pcbridge.MAX_BODY + 1),
                                 method="POST",
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {info['token']}"})
    try:
        urllib.request.urlopen(req, timeout=5)
        pytest.fail("expected an error")
    except urllib.error.HTTPError as exc:
        assert exc.code == 400


def test_audit_log_written(server, state: State):
    state.public_url = "https://test.trycloudflare.com"
    _, info = call(server, "POST", "/local/info", headers={"Origin": "chrome-extension://abc"})
    call(server, "POST", "/v1/call", {"tool": "list_projects", "args": {}},
         {"Authorization": f"Bearer {info['token']}"})
    lines = Path(state.audit_file).read_text(encoding="utf-8").splitlines()
    assert any('"tool": "list_projects"' in line for line in lines)


def test_session_budget_enforced(server, state: State):
    state.public_url = "https://test.trycloudflare.com"
    state.session["max_calls"] = 1
    _, info = call(server, "POST", "/local/info", headers={"Origin": "chrome-extension://abc"})
    token = info["token"]
    code, _ = call(server, "GET", "/v1/status", headers={"Authorization": f"Bearer {token}"})
    assert code == 200
    code, _ = call(server, "GET", "/v1/status", headers={"Authorization": f"Bearer {token}"})
    assert code == 429


def test_expired_session_rejected(server, state: State):
    from datetime import datetime, timedelta
    state.public_url = "https://test.trycloudflare.com"
    state.session["expires"] = datetime.now() - timedelta(seconds=1)
    _, info = call(server, "POST", "/local/info", headers={"Origin": "chrome-extension://abc"})
    code, _ = call(server, "GET", "/v1/status", headers={"Authorization": f"Bearer {info['token']}"})
    assert code == 403


def test_shutdown_route(state: State):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.state = state  # type: ignore[attr-defined]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    code, body = call(httpd, "POST", "/local/shutdown")
    assert code == 200 and body["shutting_down"] is True
    thread.join(timeout=5)
    assert not thread.is_alive()


def test_bootstrap_lists_core_tools():
    text = pcbridge.bootstrap_text("https://x.trycloudflare.com", "tok", "now")
    for tool in ["list_projects", "read_file", "write_file", "run_command", "start_job",
                 "desktop_screenshot", "desktop_watch_changes", "desktop_click", "run_shell"]:
        assert tool in text
    assert pcbridge.bootstrap_text("", "tok", "now") == ""


def test_audit_args_redacts_secrets():
    safe = pcbridge.audit_args({"text": "abc", "path": "p", "argv": ["python", "-c", "x"]})
    assert safe["text"].startswith("[REDACTED")
    assert safe["path"] == "p"
    assert safe["argv"][0] == "python" and "omitted" in safe["argv"][1]
