@echo off
setlocal
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo Python 3.10 or newer is required. Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
  pause
  exit /b 1
)
if not exist .venv\Scripts\python.exe python -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt
if errorlevel 1 (
  echo.
  echo Some packages failed to install. Read the message above, fix it, and run this file again.
  pause
  exit /b 1
)
echo.
echo ---- Environment check ----
python mavi_app.py --diagnose
echo.
echo Optional but recommended:
echo   * Tesseract OCR (for "what's on my screen"): https://github.com/UB-Mannheim/tesseract/wiki
echo   * Google Chrome or Microsoft Edge (for YouTube/Instagram automation)
echo   * Visual Studio Code (for "open it in VS Code")
echo Start MAVI with run_mavi.bat
pause
