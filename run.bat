@echo off
rem Windows launcher: first run creates .venv and installs requirements, then starts Crabville Generator.
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo First run: setting up, this takes a few minutes...
  py -3 -m venv .venv 2>nul || python -m venv .venv
  if not exist .venv\Scripts\python.exe (
    echo Could not find Python. Install it from python.org and tick "Add python.exe to PATH".
    pause
    exit /b 1
  )
  .venv\Scripts\python -m pip install -r requirements.txt
  if errorlevel 1 ( echo Install failed, see the messages above. & pause & exit /b 1 )
)
echo.
echo Crabville Generator is starting. Open http://127.0.0.1:8096 in your browser. Close this window to stop it.
.venv\Scripts\python -m crabville
pause
