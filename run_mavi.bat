@echo off
cd /d "%~dp0"
if exist .venv\Scripts\pythonw.exe (
  start "" ".venv\Scripts\pythonw.exe" mavi_app.py %*
) else (
  start "" pythonw mavi_app.py %*
)
