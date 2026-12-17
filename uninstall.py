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


def write_followup(python,delete_folder):
    lines=['@echo off','chcp 65001 >nul','cd /d "%TEMP%"']
    if python:
        ids=[python.get('winget_id') or 'Python.Python.3.12']+(['Python.Launcher'] if python.get('launcher_new') else [])
        for pkg in ids:
            cmd=f'winget uninstall -e --id {pkg} --silent --accept-source-agreements'
            lines.append(f'echo [移除] 移除 {pkg} 中...')
            lines.append(f'echo [移除]   (測試模式,不執行) {cmd}' if DRYRUN else cmd)
    if delete_folder:
        lines+=['echo.',
                'echo [移除] 全部完成。按任意鍵關閉視窗,編譯器資料夾會在視窗關閉後刪除。',
                'pause >nul',
                f'start "" /min cmd /c "ping -n 3 127.0.0.1 >nul & rmdir /s /q "{PROJECT}" & del "{FOLLOWUP}""',
                'exit']
    with open(FOLLOWUP,'w',encoding='utf-8',newline='\r\n') as f:
        f.write('\n'.join(lines)+'\n')


def main():
    try:
        os.remove(FOLLOWUP)
    except OSError:
        pass
    record=install_record.load()
    plan,keep=build_plan(record)
    show_plan(plan,keep)

    removed_python=False
    if has_work(plan):
        if not confirm_twice('上面列出的東西'):
            say('已取消,什麼都沒有刪。')
            return
        launcher.stop(quiet=True)  # a running server would keep files in use
        failed=remove(plan,record)
        removed_python=bool(plan['python'])
        if failed:
            say('這些沒有刪掉 (可能需要系統管理員權限,或檔案正在使用中):')
            for f in failed:
                say('  - '+f)
    else:
        say('沒有找到這個編譯器安裝的東西。')

    say()
    delete_folder=False
    if os.path.isdir(os.path.join(PROJECT,'.git')):
        say('這是開發用資料夾 (有 .git),不提供自動刪除資料夾。')
    else:
        say(f'最後:要連同編譯器資料夾一起刪除嗎?\n[移除]   {PROJECT}')
        say('裡面的 compilor_data.json 是你所有的專案,刪除後無法復原。')
        if confirm_twice('整個編譯器資料夾 (包含所有專案)'):
            launcher.stop(quiet=True)
            delete_folder=True
        else:
            say('保留資料夾。')

    if removed_python or delete_folder:
        if removed_python:
            say('Python 會在這個程式結束後移除。')
        write_followup(plan['python'] if removed_python else None,delete_folder)
        if removed_python:
            record['python']=None
            install_record.save(record)
    say('完成。')


if __name__=='__main__':
    main()
