from __future__ import annotations

import io
import json
from pathlib import Path

import mcp_server


def run(state, message: dict) -> dict:
    old = mcp_server.sys.stdout
    buf = io.StringIO()
    mcp_server.sys.stdout = buf
    try:
        mcp_server.handle(state, message)
    finally:
        mcp_server.sys.stdout = old
    lines = [l for l in buf.getvalue().splitlines() if l.strip()]
    assert lines, "no JSON-RPC reply"
    return json.loads(lines[-1])


def test_initialize(state):
    reply = run(state, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                        "params": {"protocolVersion": "2025-03-26"}})
    assert reply["result"]["serverInfo"]["name"] == "pcbridge"
    assert reply["result"]["protocolVersion"] == "2025-03-26"
    assert "instructions" in reply["result"]


def test_initialize_unknown_protocol_falls_back(state):
    reply = run(state, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                        "params": {"protocolVersion": "1999-01-01"}})
    assert reply["result"]["protocolVersion"] == mcp_server.PROTOCOL


def test_ping(state):
    assert run(state, {"jsonrpc": "2.0", "id": 2, "method": "ping"})["result"] == {}


def test_invalid_request(state):
    reply = run(state, {"jsonrpc": "1.0", "id": 3, "method": "ping"})
    assert reply["error"]["code"] == -32600


def test_method_not_found(state):
    reply = run(state, {"jsonrpc": "2.0", "id": 4, "method": "nope"})
    assert reply["error"]["code"] == -32601


def test_notifications_have_no_reply(state):
    old = mcp_server.sys.stdout
    buf = io.StringIO()
    mcp_server.sys.stdout = buf
    try:
        mcp_server.handle(state, {"jsonrpc": "2.0", "method": "notifications/initialized"})
    finally:
        mcp_server.sys.stdout = old
    assert buf.getvalue() == ""


def test_tools_list_schemas_are_clean(state):
    tools = run(state, {"jsonrpc": "2.0", "id": 5, "method": "tools/list"})["result"]["tools"]
    names = {t["name"] for t in tools}
    assert {"list_projects", "read_file", "run_command", "desktop_screenshot",
            "desktop_click", "run_shell"} <= names
    for tool in tools:
        schema = tool["inputSchema"]
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
        assert "_n" not in schema["properties"], tool["name"]
        assert set(schema["properties"]) == set(schema.get("required", [])) | {
            k for k, v in schema["properties"].items() if "default" in v}
        read_only = {"list_projects", "list_dir", "read_file", "job_status",
                     "list_windows", "list_processes"}
        assert tool["annotations"]["readOnlyHint"] == (tool["name"] in read_only)
        assert tool["annotations"]["destructiveHint"] == (tool["name"] in {
            "desktop_click", "desktop_type", "desktop_hotkey", "kill_process", "run_shell"})


def test_tool_call_list_projects(state):
    reply = run(state, {"jsonrpc": "2.0", "id": 6, "method": "tools/call",
                        "params": {"name": "list_projects", "arguments": {}}})
    assert reply["result"]["isError"] is False
    assert reply["result"]["structuredContent"]["projects"] == []


def test_tool_call_read_file_refused(state):
    reply = run(state, {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                        "params": {"name": "read_file", "arguments": {"path": "/etc/hostname"}}})
    assert reply["result"]["isError"] is True
    assert "outside" in reply["result"]["content"][0]["text"]


def test_tool_call_bad_arguments_type(state):
    reply = run(state, {"jsonrpc": "2.0", "id": 8, "method": "tools/call",
                        "params": {"name": "list_projects", "arguments": "nope"}})
    assert reply["result"]["isError"] is True


def test_tool_call_unknown_tool(state):
    reply = run(state, {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                        "params": {"name": "nope", "arguments": {}}})
    assert reply["result"]["isError"] is True


def test_tool_call_image_branch(state, monkeypatch):
    monkeypatch.setattr(mcp_server, "dispatch",
                        lambda tools, name, args: {"image_base64": "QUJD", "mime": "image/jpeg",
                                                   "screen": [800, 600]})
    reply = run(state, {"jsonrpc": "2.0", "id": 10, "method": "tools/call",
                        "params": {"name": "desktop_screenshot", "arguments": {}}})
    content = reply["result"]["content"]
    assert content[0]["type"] == "text" and content[1]["type"] == "image"
    assert content[1]["data"] == "QUJD"
    assert reply["result"]["structuredContent"] == {"mime": "image/jpeg", "screen": [800, 600]}


def test_killed_state_blocks_calls(state, tmp_path):
    state.kill()
    reply = run(state, {"jsonrpc": "2.0", "id": 11, "method": "tools/call",
                        "params": {"name": "list_projects", "arguments": {}}})
    assert reply["result"]["isError"] is True
    assert "paused" in reply["result"]["content"][0]["text"]


def test_audit_records_call(state):
    run(state, {"jsonrpc": "2.0", "id": 12, "method": "tools/call",
                "params": {"name": "list_projects", "arguments": {}}})
    lines = Path(state.audit_file).read_text(encoding="utf-8").splitlines()
    assert any('"event": "mcp_call"' in line for line in lines)


def test_schema_type_mapping(state):
    assert mcp_server._schema_type(str) == {"type": "string"}
    assert mcp_server._schema_type(int) == {"type": "integer"}
    assert mcp_server._schema_type(bool) == {"type": "boolean"}
    assert mcp_server._schema_type(list[str]) == {"type": "array", "items": {"type": "string"}}
    assert mcp_server._schema_type(dict) == {"type": "object", "additionalProperties": True}
    optional = mcp_server._schema_type(str | None)
    assert {"type": "null"} in optional["anyOf"]
