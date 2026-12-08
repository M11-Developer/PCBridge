"""PC Bridge MCP server (stdio transport) for any MCP-compatible desktop AI client.

Run as: python mcp_server.py
MCP messages are newline-delimited JSON-RPC on stdin/stdout. Diagnostics go to stderr only.
"""
from __future__ import annotations

import inspect
import os
import json
import sys
import threading
import traceback
from pathlib import Path
from typing import Any, get_args, get_origin, get_type_hints

HERE = Path(os.environ.get("PCBRIDGE_HOME") or (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent))
sys.path.insert(0, str(HERE))
from pcbridge import State, audit_args, load_config  # noqa: E402
from tools import TIERS, dispatch, preflight  # noqa: E402
import desktop  # noqa: E402
import tools as tools_module  # noqa: E402

PROTOCOL = "2025-03-26"
SERVER = {"name": "pcbridge", "title": "PC Bridge", "version": "2.1.1"}
DESCRIPTIONS = {
    "desktop_screenshot": "Capture the current Windows desktop. Returns one image plus screen dimensions. Protected credential windows are blocked.",
    "desktop_watch_changes": "Wait up to 25 seconds for a visible desktop change (polling, not zero-latency video), then return the changed frame. Call repeatedly for near-live observation.",
    "desktop_click": "Click a visible desktop coordinate. Check the screenshot first; clicking changes the user's active session.",
    "desktop_type": "Type text into the foreground window. Check the target window first; sensitive windows are blocked.",
    "desktop_hotkey": "Press a keyboard shortcut in the foreground window.",
    "desktop_move": "Move the mouse pointer to a screen coordinate.",
    "desktop_scroll": "Scroll the active window.",
    "list_windows": "List visible windows and identify the foreground window.",
    "focus_window": "Focus a visible window by a distinctive title fragment.",
    "open_app": "Open an application by PATH name or approved executable path.",
    "clipboard_get": "Read the current clipboard text. Clipboard contents may be sensitive; use only when needed.",
    "clipboard_set": "Replace clipboard text.",
    "list_processes": "List running processes.",
    "kill_process": "Stop a process; protected system and PC Bridge processes cannot be stopped.",
    "list_projects": "List project folders.", "list_dir": "List files in an allowed folder.",
    "read_file": "Read a text file in the configured allowed roots. Protected credentials are refused.",
    "write_file": "Write a UTF-8 text file in the configured allowed roots.",
    "run_command": "Run an allowlisted command with arguments and a timeout.",
    "start_job": "Start a long-running process and return a job identifier.",
    "job_status": "Get running state and recent output for a job.",
    "stop_job": "Stop a process started as a PC Bridge job.",
    "run_shell": "Run a shell command if enabled in config.json. Review shell_enabled and policy before enabling.",
}


def _schema_type(annotation: Any) -> dict[str, Any]:
    if annotation is dict:
        return {"type": "object", "additionalProperties": True}
    if annotation is list:
        return {"type": "array", "items": {"type": "string"}}
    origin = get_origin(annotation)
    if origin is list:
        item = get_args(annotation)[0] if get_args(annotation) else str
        return {"type": "array", "items": _schema_type(item)}
    if origin in (dict,):
        return {"type": "object", "additionalProperties": True}
    if origin is not None and type(None) in get_args(annotation):
        non_null = next((x for x in get_args(annotation) if x is not type(None)), str)
        return {"anyOf": [_schema_type(non_null), {"type": "null"}]}
    if annotation is bool:
        return {"type": "boolean"}
    if annotation is int:
        return {"type": "integer"}
    if annotation is float:
        return {"type": "number"}
    if annotation is str:
        return {"type": "string"}
    return {"type": "string"}


def tool_specs() -> list[dict[str, Any]]:
    specs = []
    for name, tier in TIERS.items():
        method = desktop.TOOLS.get(name) or getattr(tools_module.Tools, name, None)
        if method is None:
            continue
        sig = inspect.signature(method)
        try:
            hints = get_type_hints(method)
        except Exception:
            hints = {}
        props: dict[str, Any] = {}
        required: list[str] = []
        for key, param in sig.parameters.items():
            if key == "self" or param.kind in (param.VAR_KEYWORD, param.VAR_POSITIONAL):
                continue
            annotation = hints.get(key, str)
            prop = _schema_type(annotation)
            if param.default is not inspect.Parameter.empty:
                prop["default"] = param.default
            props[key] = prop
            if param.default is inspect.Parameter.empty:
                required.append(key)
        specs.append({
            "name": name,
            "title": name.replace("_", " ").title(),
            "description": f"{DESCRIPTIONS.get(name, name)} (safety tier {tier}).",
            "inputSchema": {"type": "object", "properties": props, "required": required, "additionalProperties": False},
            "annotations": {"readOnlyHint": tier == "T0", "destructiveHint": tier == "T3", "openWorldHint": tier in ("T2", "T3")},
        })
    return specs


def _reply(message_id: Any, result: Any = None, error: dict[str, Any] | None = None) -> None:
    obj: dict[str, Any] = {"jsonrpc": "2.0", "id": message_id}
    obj["error" if error else "result"] = error if error else result
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def _tool_call(state: State, params: dict[str, Any]) -> dict[str, Any]:
    name = params.get("name", "")
    args = params.get("arguments") or {}
    # MCP may be a separate process from the GUI/Arena bridge. Re-read the shared stop flag so
    # Stop All takes effect across every locally connected AI client, not only one process.
    state.killed = state.kill_flag.exists()
    if state.killed:
        state.jobs.stop_all()
        text = "PC Bridge is paused by the owner. Resume it from the desktop app first."
        return {"content": [{"type": "text", "text": text}], "isError": True}
    if not isinstance(args, dict):
        return {"content": [{"type": "text", "text": "arguments must be a JSON object"}], "isError": True}
    try:
        preflight(state.tools, name, args)
        result = dispatch(state.tools, name, args)
        state.audit(event="mcp_call", tool=name, ok=True, args=audit_args(args))
        if isinstance(result, dict) and result.get("image_base64"):
            image_data = result["image_base64"]
            clean = {k: v for k, v in result.items() if k != "image_base64"}
            return {"content": [
                {"type": "text", "text": json.dumps(clean, ensure_ascii=False)},
                {"type": "image", "data": image_data, "mimeType": result.get("mime", "image/jpeg")},
            ], "structuredContent": clean, "isError": False}
        return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, default=str)}],
                "structuredContent": result, "isError": False}
    except Exception as exc:
        state.audit(event="mcp_call", tool=name, ok=False, error=str(exc), args=audit_args(args))
        return {"content": [{"type": "text", "text": str(exc)}], "isError": True}


def handle(state: State, message: dict[str, Any]) -> None:
    if message.get("jsonrpc") != "2.0":
        _reply(message.get("id"), error={"code": -32600, "message": "Invalid Request"})
        return
    method = message.get("method", "")
    msg_id = message.get("id")
    params = message.get("params") or {}
    if method == "notifications/initialized":
        return
    if msg_id is None:
        return
    if method == "initialize":
        requested = params.get("protocolVersion", PROTOCOL)
        version = requested if requested in ("2025-03-26", "2024-11-05") else PROTOCOL
        _reply(msg_id, {"protocolVersion": version,
                        "capabilities": {"tools": {"listChanged": False}},
                        "serverInfo": SERVER,
                        "instructions": "Local PC Bridge. Screen polling is not a zero-latency stream. Desktop actions affect the logged-in user's session; observe before acting. Hard policy blocks remain in force."})
    elif method == "ping":
        _reply(msg_id, {})
    elif method == "tools/list":
        _reply(msg_id, {"tools": tool_specs()})
    elif method == "tools/call":
        _reply(msg_id, _tool_call(state, params))
    else:
        _reply(msg_id, error={"code": -32601, "message": f"Method not found: {method}"})


def main() -> int:
    try:
        state = State(load_config())
    except Exception as exc:
        print(f"PC Bridge MCP failed to start: {exc}", file=sys.stderr, flush=True)
        return 1
    stop_monitor = threading.Event()

    def follow_owner_stop() -> None:
        was_stopped = state.kill_flag.exists()
        state.killed = was_stopped
        while not stop_monitor.wait(0.4):
            stopped = state.kill_flag.exists()
            if stopped and not was_stopped:
                state.jobs.stop_all()
            state.killed = stopped
            was_stopped = stopped

    monitor = threading.Thread(target=follow_owner_stop, daemon=True)
    monitor.start()
    # MCP stdio is line-delimited JSON-RPC. Never write banners or diagnostics to stdout.
    for line in sys.stdin:
        try:
            message = json.loads(line)
            if not isinstance(message, dict):
                _reply(None, error={"code": -32600, "message": "Invalid Request"})
                continue
            handle(state, message)
        except Exception as exc:
            print(f"MCP request error: {exc}\n{traceback.format_exc()}", file=sys.stderr, flush=True)
            _reply(None, error={"code": -32603, "message": "Internal error"})
    stop_monitor.set()
    state.jobs.stop_all()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
