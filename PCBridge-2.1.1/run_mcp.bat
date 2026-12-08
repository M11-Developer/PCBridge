@echo off
setlocal
cd /d "%~dp0"
if exist "%~dp0PCBridgeWorker.exe" (
  "%~dp0PCBridgeWorker.exe" mcp
  exit /b %errorlevel%
)
where py >nul 2>&1
if not errorlevel 1 (
  py -3 "%~dp0mcp_server.py"
  exit /b %errorlevel%
)
python "%~dp0mcp_server.py"
