@echo off
chcp 65001 >nul
set PYTHONUTF8=1
set NESTOR_ROOT=%~dp0
if "%NESTOR_ROOT:~-1%"=="\" set NESTOR_ROOT=%NESTOR_ROOT:~0,-1%

cd /d "%NESTOR_ROOT%"

if exist "%NESTOR_ROOT%\Nestor.exe" (
    start "" "%NESTOR_ROOT%\Nestor.exe"
    exit /b 0
)

if exist "%NESTOR_ROOT%\desktop\node_modules\electron\dist\electron.exe" (
    start "" "%NESTOR_ROOT%\desktop\node_modules\electron\dist\electron.exe" "%NESTOR_ROOT%\desktop"
    exit /b 0
)

if not exist "%NESTOR_ROOT%\backend\.venv\Scripts\python.exe" (
    echo [Nestor] Dang tao moi truong ao Python lan dau...
    python -m venv "%NESTOR_ROOT%\backend\.venv"
    "%NESTOR_ROOT%\backend\.venv\Scripts\python.exe" -m pip install -r "%NESTOR_ROOT%\backend\requirements.txt"
)

echo [Nestor] Dang khoi dong may chu web cuc bo tai http://localhost:8775 ...
cd /d "%NESTOR_ROOT%\backend"
"%NESTOR_ROOT%\backend\.venv\Scripts\python.exe" run_server.py --open-browser
pause
