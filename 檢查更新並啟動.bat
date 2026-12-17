@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem NOTE: auto-update may replace this file while it runs. Every line that starts
rem launcher.py must end with the exit /b clause on that same line (see below),
rem so cmd never reads the replaced file again. Keep comments ASCII: lines after
rem chcp 65001 that hold Chinese text in a rem can be misread and run as commands.
set "GALAXY_BAT=%~f0"
set "SELF_NAME=%~nx0"
set "MAIN_BAT=檢查更新並啟動.bat"
if exist "launcher.py" goto have_files
echo [compilor p] 第一次使用,正在從 GitHub 下載編譯器 (需要網路)...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $ok=@($env:SELF_NAME,$env:MAIN_BAT,'desktop.ini','Thumbs.db','compilor_data.json','static','templates','.gitattributes','.gitignore','.galaxy_files','README.md','VERSION','install_record.py','launcher.py','run.sh','server.py','uninstall.py','移除編譯器.bat','給別人使用前請看.txt'); if (Get-ChildItem -Force | Where-Object { $ok -notcontains $_.Name }) { exit 3 }; [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; $dst=(Get-Location).Path; $t=Join-Path $env:TEMP ('galaxy_'+[guid]::NewGuid()); New-Item -ItemType Directory $t | Out-Null; $z=$t+'\z.zip'; Invoke-WebRequest 'https://github.com/archie-30/galaxy-compiler/archive/refs/heads/main.zip' -OutFile $z -UseBasicParsing; Expand-Archive $z -DestinationPath $t; $src=Join-Path $t 'galaxy-compiler-main'; Push-Location $src; $list=@(Get-ChildItem -Recurse -File -Force | Resolve-Path -Relative | ForEach-Object { $_.Substring(2).Replace('\','/') }); Pop-Location; Get-ChildItem $src -Force | Where-Object { $_.Name -ne $env:SELF_NAME -and $_.Name -ne $env:MAIN_BAT } | Copy-Item -Destination $dst -Recurse -Force; [IO.File]::WriteAllLines((Join-Path $dst '.galaxy_files'), [string[]]$list, (New-Object Text.UTF8Encoding $false)); Remove-Item $t -Recurse -Force"
if errorlevel 3 (
    echo [compilor p] 這個資料夾裡已經有其他檔案。為了不弄亂你的檔案,
    echo [compilor p] 請建立一個新的空資料夾,只把這個檔案放進去,再雙擊一次。
    pause
    exit /b 1
)
if not exist "launcher.py" (
    echo [compilor p] 錯誤:下載失敗,請檢查網路後再雙擊一次
    pause
    exit /b 1
)
echo [compilor p] 下載完成
:have_files
call :find_python
if not defined PYEXE goto install_python
"%PYEXE%" launcher.py start || pause & exit /b

:install_python
echo [compilor p] 這台電腦還沒有安裝 Python (編譯器必須要有 Python 才能執行)
where winget >nul 2>&1 || goto manual_python
choice /m "[compilor p] 要現在自動下載安裝 Python 3.12 嗎"
if errorlevel 2 exit /b 1
set "PYL=launcher_new"
where py >nul 2>&1 && set "PYL="
winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements --override "/quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1"
if not errorlevel 1 >".galaxy_python_installed" echo Python.Python.3.12 %PYL%
call :find_python
if not defined PYEXE (
    echo [compilor p] Python 安裝完成,請關閉這個視窗後再雙擊一次 %SELF_NAME%
    pause
    exit /b 1
)
"%PYEXE%" launcher.py start || pause & exit /b

:manual_python
echo [compilor p] 請到 https://www.python.org/downloads/ 下載並安裝 Python,
echo [compilor p] 安裝時記得勾選 "Add python.exe to PATH",裝好後再雙擊一次 %SELF_NAME%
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
