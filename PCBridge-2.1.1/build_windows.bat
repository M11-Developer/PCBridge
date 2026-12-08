@echo off
setlocal EnableExtensions
cd /d "%~dp0"
echo Building PC Bridge 2.0 Windows x64 application.
py -3 -m pip install --upgrade pyinstaller pillow certifi
if errorlevel 1 goto fail
rem Worker first: the desktop app uses this companion executable for setup, server and MCP.
py -3 -m PyInstaller --noconfirm --clean --onefile --console --name PCBridgeWorker --version-file version_info_worker.txt --icon assets\icon.ico --hidden-import PIL --hidden-import PIL.Image --hidden-import PIL.ImageGrab --hidden-import PIL.ImageChops --hidden-import certifi --collect-data certifi --add-data "vendor;vendor" worker.py
if errorlevel 1 goto fail
py -3 -m PyInstaller --noconfirm --clean --onefile --windowed --name PCBridge --version-file version_info.txt --icon assets\icon.ico --hidden-import desktop --hidden-import PIL --hidden-import PIL.Image --hidden-import PIL.ImageTk --hidden-import PIL.ImageGrab --hidden-import PIL.ImageChops --add-data "assets;assets" --add-data "extension;extension" --add-data "vendor;vendor" --add-data "config.json;." console_app.py
if errorlevel 1 goto fail
if exist dist\PCBridge rmdir /s /q dist\PCBridge
mkdir dist\PCBridge
copy /y dist\PCBridge.exe dist\PCBridge\PCBridge.exe >nul
copy /y dist\PCBridgeWorker.exe dist\PCBridge\PCBridgeWorker.exe >nul
xcopy /e /i /y assets dist\PCBridge\assets >nul
xcopy /e /i /y extension dist\PCBridge\extension >nul
xcopy /e /i /y vendor dist\PCBridge\vendor >nul
copy /y config.json dist\PCBridge\config.json >nul
for %%F in (*.py) do copy /y "%%F" "dist\PCBridge\%%F" >nul
for %%F in (*.bat) do copy /y "%%F" "dist\PCBridge\%%F" >nul
copy /y README.md dist\PCBridge\README.md >nul
copy /y mcp-client-config.example.json dist\PCBridge\mcp-client-config.example.json >nul
copy /y mcp-client-config-source.example.json dist\PCBridge\mcp-client-config-source.example.json >nul
echo.
echo Build complete: dist\PCBridge\PCBridge.exe
echo Keep the complete dist\PCBridge folder together. PCBridge.exe is the main Windows app.
pause
exit /b 0
:fail
echo Build failed. Read the error above.
pause
exit /b 1
