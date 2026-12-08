@echo off
rem PC Bridge. Opens the PC Bridge window (no console text). Optional: PCBridge.bat setup|start|stop
rem The window runs the action itself and shows all output inside it.
setlocal
cd /d "%~dp0"
if exist "%~dp0PCBridge.exe" (
  start "" "%~dp0PCBridge.exe" %*
  exit /b 0
)
set "ACTION=%~1"

set "PY="
where py >nul 2>&1 && set "PY=py -3"
if not defined PY where python >nul 2>&1 && set "PY=python"
if not defined PY goto nopy
%PY% -c "import sys" >nul 2>&1
if errorlevel 1 goto nopy

%PY% -c "import tkinter" >nul 2>&1
if errorlevel 1 goto notk

where pythonw >nul 2>&1
if not errorlevel 1 (
  start "" pythonw "%~dp0console_app.py" %ACTION%
  exit /b 0
)
start "" py -3w "%~dp0console_app.py" %ACTION%
exit /b 0

:nopy
echo Python 3 was not found. Trying to install Python 3.12 with winget...
winget install -e --id Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements
if errorlevel 1 goto nopy_manual
echo.
echo Python was installed. Close this window and open PCBridge.bat again.
pause
exit /b 0

:nopy_manual
echo Could not install Python automatically.
echo Download it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
echo Then open PCBridge.bat again.
pause
exit /b 1

:notk
echo This Python does not include tkinter (the window library).
echo Reinstall Python from https://www.python.org/downloads/ and keep "tcl/tk and IDLE" ticked.
pause
exit /b 1
