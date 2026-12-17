@echo off
chcp 65001 >nul
cd /d "%~dp0"
call :find_python
if not defined PYEXE goto install_python
"%PYEXE%" launcher.py start || pause & exit /b

:install_python
echo [compilor p] 這台電腦還沒有安裝 Python (編譯器必須要有 Python 才能執行)
where winget >nul 2>&1 || goto manual_python
choice /m "[compilor p] 要現在自動下載安裝 Python 3.12 嗎"
if errorlevel 2 exit /b 1
winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements --override "/quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1"
call :find_python
if not defined PYEXE (
    echo [compilor p] Python 安裝完成,請關閉這個視窗後再雙擊一次 start_compiler.bat
    pause
    exit /b 1
)
"%PYEXE%" launcher.py start || pause & exit /b

:manual_python
echo [compilor p] 請到 https://www.python.org/downloads/ 下載並安裝 Python,
echo [compilor p] 安裝時記得勾選 "Add python.exe to PATH",裝好後再雙擊一次 start_compiler.bat
pause
exit /b 1

:find_python
set "PYEXE="
for /f "delims=" %%i in ('py -3 -c "import sys;print(sys.executable)" 2^>nul') do set "PYEXE=%%i"
if defined PYEXE if not exist "%PYEXE%" set "PYEXE="
if not defined PYEXE for /f "delims=" %%i in ('python -c "import sys;print(sys.executable)" 2^>nul') do set "PYEXE=%%i"
if defined PYEXE if not exist "%PYEXE%" set "PYEXE="
if not defined PYEXE if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
exit /b
