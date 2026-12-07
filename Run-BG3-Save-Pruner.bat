@echo off
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 bg3_save_pruner.py
  goto end
)
where python >nul 2>nul
if %errorlevel%==0 (
  python bg3_save_pruner.py
  goto end
)
echo Python 3 was not found. Install it from https://www.python.org/downloads/
echo (tick "Add python.exe to PATH" in the installer), then run this file again.
:end
pause
