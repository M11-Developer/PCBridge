"""Child-process entry point for the portable Windows build."""
from __future__ import annotations
import os, runpy, sys
from pathlib import Path
ROOT = Path(os.environ.get("PCBRIDGE_HOME") or Path(sys.executable).resolve().parent)
os.environ["PCBRIDGE_HOME"] = str(ROOT)
# Ensure Arabic log output and MCP JSON-RPC bytes are UTF-8 even when Windows uses a legacy code page.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError, ValueError):
        pass
sys.path.insert(0, str(ROOT))

def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: PCBridgeWorker.exe setup|start|stop|bridge|mcp|script [args]")
        return 2
    command, rest = sys.argv[1], sys.argv[2:]
    if command in ("setup", "start", "stop"):
        import launcher
        return {"setup": launcher.cmd_setup, "start": launcher.cmd_start, "stop": launcher.cmd_stop}[command]()
    if command == "bridge":
        import pcbridge
        sys.argv = [str(ROOT / "pcbridge.py"), *rest]
        pcbridge.main()
        return 0
    if command == "mcp":
        import mcp_server
        return mcp_server.main()
    if command == "script" and rest:
        target = Path(rest[0]).resolve()
        if ROOT.resolve() not in target.parents:
            print("Refused: script must be inside PC Bridge folder")
            return 3
        sys.argv = [str(target), *rest[1:]]
        runpy.run_path(str(target), run_name="__main__")
        return 0
    print(f"Unknown worker command: {command}")
    return 2

if __name__ == "__main__":
    raise SystemExit(main())
