@echo off
setlocal

set "ROOT=%~dp0"
pushd "%ROOT%"

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" app.py
    goto :eof
)

if exist "venv\Scripts\python.exe" (
    "venv\Scripts\python.exe" app.py
    goto :eof
)

where py >nul 2>nul
if %ERRORLEVEL%==0 (
    py app.py
    goto :eof
)

where python >nul 2>nul
if %ERRORLEVEL%==0 (
    python app.py
    goto :eof
)

echo Python executable was not found.
echo Install Python or create a virtual environment, then run again.
exit /b 1
