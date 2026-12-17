@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PYEXE="
for /f "delims=" %%i in ('py -3 -c "import sys;print(sys.executable)" 2^>nul') do set "PYEXE=%%i"
if defined PYEXE if not exist "%PYEXE%" set "PYEXE="
if not defined PYEXE for /f "delims=" %%i in ('python -c "import sys;print(sys.executable)" 2^>nul') do set "PYEXE=%%i"
if defined PYEXE if not exist "%PYEXE%" set "PYEXE="
if not defined PYEXE if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PYEXE (
    echo [推送更新] 找不到 Python。請先雙擊一次「檢查更新並啟動.bat」讓它安裝 Python。
    pause
    exit /b 1
)
"%PYEXE%" push_update.py %*
echo.
pause
