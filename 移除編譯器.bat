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
    echo [移除] 找不到 Python,這台電腦上應該已經沒有編譯器安裝的東西了。
    echo [移除] 不需要的話,直接刪除這個資料夾即可。
    pause
    exit /b 1
)
del "%TEMP%\galaxy_uninstall_followup.cmd" 2>nul
"%PYEXE%" uninstall.py "%~f0"
if exist "%TEMP%\galaxy_uninstall_followup.cmd" call "%TEMP%\galaxy_uninstall_followup.cmd"
del "%TEMP%\galaxy_uninstall_followup.cmd" 2>nul
echo.
pause
