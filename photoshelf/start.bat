@echo off
rem photoshelf launcher - starts the local photo review server in background
setlocal
set "PYW=pythonw.exe"
set "PY=python.exe"

rem Prefer py launcher, then PATH pythonw, then local .venv
where %PYW% >nul 2>nul && goto have_pyw
where %PY%  >nul 2>nul && goto have_py
if exist "%~dp0..\.venv\Scripts\pythonw.exe" set "PYW=%~dp0..\.venv\Scripts\pythonw.exe" & goto have_pyw
echo [ERROR] Python not found on PATH. Install Python 3.10+ and retry.
exit /b 2

:have_pyw
cd /d "%~dp0"
start "" "%PYW%" serve.py --open
exit /b 0

:have_py
cd /d "%~dp0"
start "" "%PY%" serve.py --open
exit /b 0
