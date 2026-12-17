"""Removes only what Galaxy Compiler installed. Used by 移除編譯器.bat.

Python itself and the compiler folder can't be removed while this script runs, so
those steps go into a small follow-up script that the bat runs after Python exits.
Set GALAXY_UNINSTALL_DRYRUN=1 to print the winget commands instead of running them.
"""
import os
import shutil
import subprocess
import sys

import install_record
import launcher

PROJECT=install_record.PROJECT
FOLLOWUP=os.path.join(os.environ.get('TEMP') or PROJECT,'galaxy_uninstall_followup.cmd')
DRYRUN=os.environ.get('GALAXY_UNINSTALL_DRYRUN')=='1'
# Everything the compiler puts in its folder. Only these are deleted, so a folder that also
# holds other things (say the bat was dropped on the Desktop) keeps them.
COMPILER_FILES={
    '.gitattributes','.gitignore','README.md','VERSION','install_record.py','launcher.py',
    'run.sh','server.py','uninstall.py','push_update.py','static','templates','__pycache__',
    'compilor_data.json','installed_by_galaxy.json','installed_by_galaxy.json.tmp',
    '.galaxy_python_installed','.stop_request','Galaxy Compiler.lnk','給別人使用前請看.txt',
    '.galaxy_files','.galaxy_files.tmp',
}
WINGET_LABELS={
    'BrechtSanders.WinLibs.POSIX.UCRT':'C++ 編譯器 g++ (WinLibs)',
    'Microsoft.OpenJDK.21':'Java JDK 21',
}

try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass


def say(msg=''):
    print(f'[移除] {msg}' if msg else '',flush=True)


def ask(question):
    try:
        return input(f'[移除] {question}').strip()
    except EOFError:
        return ''


def workspace_dir():
    home=os.environ.get('HOME') or os.environ.get('USERPROFILE') or ''
    path=os.path.join(home,'galaxy_workspace')
    return path if home and os.path.isdir(path) else None


def gcc_pch_files():
    """.gch speed-up files the server put next to g++'s own headers (also before this was recorded)."""
    found=[]
    compiler=shutil.which('g++')
    if not compiler:
        return found
    try:
        probe=subprocess.run([compiler,'-E','-x','c++','-v','-'],input='',capture_output=True,text=True,timeout=15)
    except Exception:
        return found
    collecting=False
    for line in probe.stderr.splitlines():
        if 'search starts here' in line:
            collecting=True
            continue
        if line.startswith('End of search list'):
            break
        if collecting:
            d=line.strip()
            for gch in (os.path.join(d,'iostream.gch'),os.path.join(d,'bits','stdc++.h.gch')):
                if os.path.isfile(gch):
                    found.append(os.path.normpath(gch))
    return found


def pip_installed():
    names=launcher.pip_names()
    return names if names is not None else set()


def build_plan(record):
    plan={'workspace':workspace_dir(),'gch':[],'pip':[],'winget':[],'python':None}
    gch={os.path.normpath(p) for p in record['gch'] if os.path.isfile(p)}
    gch.update(gcc_pch_files())
    plan['gch']=sorted(gch)
    present=pip_installed()
    plan['pip']=[p for p in record['pip'] if p.lower() in present]
    plan['winget']=list(record['winget'])
    plan['python']=record['python']
    keep=[]
    if not plan['python']:
        keep.append(f'Python ({sys.executable})')
    if not record['pip'] and launcher.have_packages():
        keep.append('Python 套件 flask 等 (沒有安裝紀錄,無法確定是不是這個編譯器裝的)')
    if 'BrechtSanders.WinLibs.POSIX.UCRT' not in plan['winget'] and shutil.which('g++'):
        keep.append(f'g++ ({shutil.which("g++")})')
    if 'Microsoft.OpenJDK.21' not in plan['winget'] and shutil.which('javac'):
        keep.append(f'Java ({shutil.which("javac")})')
    return plan,keep


def show_plan(plan,keep):
    say('=== 移除 Galaxy Compiler 為了執行而安裝的東西 ===')
    say()
    say('會刪除:')
    if plan['workspace']:
        say(f'  - 編譯器暫存資料夾  {plan["workspace"]}')
    if plan['gch']:
        say(f'  - 編譯加速檔 .gch {len(plan["gch"])} 個 (放在 g++ 資料夾裡)')
    if plan['pip']:
        say('  - Python 套件 (編譯器安裝的): '+', '.join(plan['pip']))
    for pkg in plan['winget']:
        say(f'  - {WINGET_LABELS.get(pkg,pkg)}')
    if plan['python']:
        say('  - Python 3.12 (編譯器安裝的)'+(' 與 Python Launcher' if plan['python'].get('launcher_new') else ''))
    say()
    if keep:
        say('會保留 (不是這個編譯器安裝的,或無法確認):')
        for k in keep:
            say('  - '+k)
        say('  想移除它們,請到 Windows「設定 → 應用程式」自行移除。')
        say()
    if plan['pip']:
        say('注意:如果你自己的其他程式也用到上面那些 Python 套件,刪除後它們會無法執行。')
    say('編譯器資料夾和你的專案 (compilor_data.json) 會在最後另外詢問,現在不會刪。')
    say()


def has_work(plan):
    return bool(plan['workspace'] or plan['gch'] or plan['pip'] or plan['winget'] or plan['python'])


def confirm_twice(what):
    if ask(f'確定要刪除{what}嗎? (y/N) ').lower() not in ('y','yes'):
        return False
    return ask('再次確認:請輸入「刪除」兩個字後按 Enter: ')=='刪除'


def run_winget_uninstall(pkg):
    cmd=['winget','uninstall','-e','--id',pkg,'--silent','--accept-source-agreements']
    if DRYRUN:
        say('  (測試模式,不執行) '+' '.join(cmd))
        return True
    return subprocess.run(cmd).returncode==0


def remove(plan,record):
    failed=[]
    if plan['workspace']:
        shutil.rmtree(plan['workspace'],ignore_errors=True)
        if os.path.exists(plan['workspace']):
            failed.append(plan['workspace'])
        else:
            say('已刪除暫存資料夾')
    for gch in plan['gch']:
        try:
            os.remove(gch)
        except OSError:
            failed.append(gch)
    if plan['gch']:
        say(f'已刪除編譯加速檔 {len(plan["gch"])-sum(1 for f in failed if f.endswith(".gch"))} 個')
    record['gch']=[]
    if plan['pip']:
        say('移除 Python 套件中...')
        subprocess.run([sys.executable,'-m','pip','uninstall','-y','--disable-pip-version-check']+plan['pip'])
        left=[p for p in plan['pip'] if p.lower() in pip_installed()]
        failed+=['Python 套件 '+p for p in left]
        record['pip']=left
    for pkg in list(plan['winget']):
        label=WINGET_LABELS.get(pkg,pkg)
        say(f'移除 {label} 中 (可能會跳出權限確認視窗,請按「是」)...')
        if run_winget_uninstall(pkg):
            record['winget'].remove(pkg)
            say(f'已移除 {label}')
        else:
            failed.append(label)
    install_record.save(record)
    return failed


def compiler_bat(path):
    """Our .bat files, also after the user renamed them (README allows that)."""
    try:
        with open(path,'rb') as f:
            body=f.read(20000)
    except OSError:
        return False
    return any(k in body for k in (b'launcher.py',b'uninstall.py',b'push_update.py'))


def folder_items(running_bat):
    """(compiler items to delete, other items to keep). The running bat is left for the
    follow-up script: cmd still reads it until it exits."""
    ours,others=[],[]
    running=os.path.normcase(os.path.abspath(running_bat)) if running_bat else ''
    for name in sorted(os.listdir(PROJECT)):
        path=os.path.join(PROJECT,name)
        if os.path.normcase(path)==running:
            continue
        if name in COMPILER_FILES or (name.lower().endswith('.bat') and compiler_bat(path)):
            ours.append(path)
        else:
            others.append(name)
    return ours,others


def delete_items(paths):
    failed=[]
    for path in paths:
        try:
            if os.path.isdir(path) and not os.path.islink(path):
                shutil.rmtree(path)
            else:
                os.remove(path)
        except OSError:
            failed.append(os.path.basename(path))
    return failed


def cmd_value(text):
    # Values go into `set "NAME=value"` lines of a .cmd file, where % would be expanded.
    return text.replace('%','%%')


def write_followup(python,delete_folder,running_bat):
    lines=['@echo off','chcp 65001 >nul','cd /d "%TEMP%"']
    if python:
        ids=[python.get('winget_id') or 'Python.Python.3.12']+(['Python.Launcher'] if python.get('launcher_new') else [])
        for pkg in ids:
            cmd=f'winget uninstall -e --id {pkg} --silent --accept-source-agreements'
            lines.append(f'echo [移除] 移除 {pkg} 中...')
            lines.append(f'echo [移除]   (測試模式,不執行) {cmd}' if DRYRUN else cmd)
    if delete_folder:
        # PowerShell reads the paths from environment variables, so no character in a
        # folder name (&, %, spaces, Chinese...) can break the command line.
        lines+=[f'set "GALAXY_DIR={cmd_value(PROJECT)}"',
                f'set "GALAXY_BAT={cmd_value(running_bat or "")}"',
                f'set "GALAXY_FOLLOWUP={cmd_value(FOLLOWUP)}"',
                'echo.',
                'echo [移除] 全部完成。按任意鍵關閉視窗。',
                'pause >nul',
                'start "" /min powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command '
                '"Start-Sleep 3; if ($env:GALAXY_BAT) { Remove-Item -LiteralPath $env:GALAXY_BAT -Force -ErrorAction SilentlyContinue }; '
                'if (-not (Get-ChildItem -LiteralPath $env:GALAXY_DIR -Force -ErrorAction SilentlyContinue)) '
                '{ Remove-Item -LiteralPath $env:GALAXY_DIR -Force -ErrorAction SilentlyContinue }; '
                'Remove-Item -LiteralPath $env:GALAXY_FOLLOWUP -Force -ErrorAction SilentlyContinue"',
                'exit']
    with open(FOLLOWUP,'w',encoding='utf-8',newline='\r\n') as f:
        f.write('\n'.join(lines)+'\n')


def main():
    running_bat=sys.argv[1] if len(sys.argv)>1 else ''
    try:
        os.remove(FOLLOWUP)
    except OSError:
        pass
    record=install_record.load()
    plan,keep=build_plan(record)
    show_plan(plan,keep)

    removed_python=False
    if has_work(plan):
        if confirm_twice('上面列出的東西'):
            launcher.stop(quiet=True)  # a running server would keep files in use
            failed=remove(plan,record)
            removed_python=bool(plan['python'])
            if failed:
                say('這些沒有刪掉 (可能需要系統管理員權限,或檔案正在使用中):')
                for f in failed:
                    say('  - '+f)
        else:
            say('好,上面這些都不刪。')
    else:
        say('沒有找到這個編譯器安裝的東西。')

    say()
    delete_folder=False
    if os.path.isdir(os.path.join(PROJECT,'.git')):
        say('這是開發用資料夾 (有 .git),不提供自動刪除資料夾。')
    else:
        ours,others=folder_items(running_bat)
        say(f'最後:要刪除編譯器資料夾裡的編譯器檔案嗎?\n[移除]   {PROJECT}')
        say('包含 compilor_data.json (你所有的專案),刪除後無法復原。')
        if others:
            say('資料夾裡這些不是編譯器的東西不會被刪,資料夾也會保留:')
            for name in others[:15]:
                say('  - '+name)
            if len(others)>15:
                say(f'  ...還有 {len(others)-15} 個')
        if confirm_twice('編譯器檔案 (包含所有專案)'):
            launcher.stop(quiet=True)
            failed=delete_items(ours)
            if failed:
                say('這些沒有刪掉 (可能正在使用中):'+', '.join(failed))
            delete_folder=True
        else:
            say('保留資料夾。')

    if removed_python or delete_folder:
        if removed_python:
            say('Python 會在這個程式結束後移除。')
        write_followup(plan['python'] if removed_python else None,delete_folder,running_bat)
        if removed_python and not delete_folder:
            record['python']=None
            install_record.save(record)
    say('完成。')


if __name__=='__main__':
    main()
