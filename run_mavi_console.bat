@echo off
rem Same as run_mavi.bat but keeps a console window so you can see start-up errors.
cd /d "%~dp0"
if exist .venv\Scripts\python.exe (
  .venv\Scripts\python.exe mavi_app.py %*
) else (
  python mavi_app.py %*
)
pause
