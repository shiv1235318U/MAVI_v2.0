@echo off
setlocal
cd /d "%~dp0"
if exist .venv\Scripts\python.exe (
  set "PY=.venv\Scripts\python.exe"
) else (
  where python >nul 2>nul
  if errorlevel 1 (
    echo Python was not found. Run install_windows.bat first.
    pause
    exit /b 1
  )
  set "PY=python"
)
%PY% -m pip install --upgrade pip
%PY% -m pip install "opencv-python>=4.8" "mediapipe>=0.10.14"
if errorlevel 1 (
  echo Gesture dependencies could not be installed. Check your Python version and internet connection.
  pause
  exit /b 1
)
echo.
echo Gesture control dependencies installed. Start MAVI and choose Enable Orb Pinch Control from its system-tray menu.
pause
