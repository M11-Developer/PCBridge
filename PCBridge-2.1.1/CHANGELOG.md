# Changelog

## 2.1.1 — إصلاحات الصيانة والمستودع
- Fix `desktop_watch_changes`: it raised `NameError` because `time` was never imported in `desktop.py`.
- Generate correct MCP schemas for bare `dict` / `list` parameter annotations.
- Strengthen the shell guard: refuse any `Remove-Item -Recurse`, not only a narrow shape.
- Remove unused imports flagged by static analysis.
- Remove committed PCBBrowser Eye secrets from the repository; `setup.py` regenerates them locally and `.gitignore` keeps them out.
- Add the repository test suite under `tests/` (129 passed, 1 skipped) and document the real test command.

## 2.1.1 — TLS and Windows-output hotfix
- Build a verified SSL context using bundled certifi, explicitly trusted Windows ROOT certificates, and optional `tls_ca_bundle`.
- On certificate-chain failure, fall back to Windows `curl.exe` while retaining normal TLS validation; never use `--insecure`.
- Validate cloudflared size and `MZ` PE signature; remove invalid cached binaries.
- Update network diagnosis to use the same TLS context and identify `CERTIFICATE_VERIFY_FAILED` directly.
- Force worker stdout/stderr to UTF-8 for Arabic output and MCP JSON-RPC.
- Add PE version metadata and TLS regression tests.

## 2.1.0 — MCP and visual feature release
- Local MCP stdio server for MCP-compatible AI clients; screen observation, desktop tools, and a 10-image feature center.
- Portable Windows x64 GUI and companion worker executables.

## 1.1.0 — Original uploaded project
- Original Arena browser extension, local bridge, and desktop console from the supplied attachment.
