@echo off
cd /d "%~dp0"
REM Datenordner (Claude_Arbeit, Fertig, _tresor mit den Echtdaten). Default: die Sandbox im App-Ordner.
REM Aendern: vor dem Start LABOR_BASIS setzen, z.B. set "LABOR_BASIS=C:\Labor" (lokaler Ordner, NICHT OneDrive/Dropbox).
REM Den Tresor getrennt legen: LABOR_TRESOR setzen.
if not defined LABOR_BASIS set "LABOR_BASIS=%~dp0.sandbox"
where uv >nul 2>nul
if not errorlevel 1 goto start
if exist "%APPDATA%\Python\Python312\Scripts\uv.exe" set "PATH=%APPDATA%\Python\Python312\Scripts;%PATH%" & goto start
echo uv wurde nicht gefunden. Bitte uv installieren (https://docs.astral.sh/uv/) und erneut starten.
pause
exit /b 1
:start
uv run labor-app
if errorlevel 1 pause
