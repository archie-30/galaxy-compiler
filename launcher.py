"""Windows launcher used by 檢查更新並啟動.bat (also: launcher.py stop)."""
import ctypes
import importlib
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import webbrowser
import zipfile
from ctypes import wintypes

import install_record

PROJECT=os.path.dirname(os.path.abspath(__file__))
SERVER=os.path.join(PROJECT,'server.py')
STOP_FILE=os.path.join(PROJECT,'.stop_request')
URL='http://127.0.0.1:5000'
WINDOW_TITLE='Galaxy Compiler'


def say(msg):
    print(f'[compilor p] {msg}',flush=True)


def list_processes():
    cmd=('[Console]::OutputEncoding=[Text.Encoding]::UTF8;'
         'Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,Name,CommandLine | ConvertTo-Json -Compress')
    res=subprocess.run(['powershell','-NoProfile','-Command',cmd],capture_output=True,timeout=60)
    data=json.loads(res.stdout.decode('utf-8','replace') or '[]')
    return {p['ProcessId']:p for p in (data if isinstance(data,list) else [data])}


def find_servers():
    """(python_pid, console_pid_or_None) for every server.py started from this folder.

    Matched by path, never by name alone: cjp also runs a 'server.py' on port 5000."""
    procs=list_processes()
    root=PROJECT.lower().rstrip('\\')+'\\'
    found=[]
    for p in procs.values():
        line=(p.get('CommandLine') or '').lower()
        if not (p.get('Name') or '').lower().startswith('python') or 'server.py' not in line:
            continue
        parent=procs.get(p.get('ParentProcessId'))
        parent_line=(parent.get('CommandLine') or '').lower() if parent else ''
        if root in line or root in parent_line:
            console=parent['ProcessId'] if parent and (parent.get('Name') or '').lower()=='cmd.exe' else None
            found.append((p['ProcessId'],console))
    return found


def pid_alive(pid):
    k=ctypes.windll.kernel32
    h=k.OpenProcess(0x1000,False,pid)
    if not h:
        return False
    code=wintypes.DWORD()
    ok=k.GetExitCodeProcess(h,ctypes.byref(code))
    k.CloseHandle(h)
    return bool(ok) and code.value==259


def wait_dead(pids,timeout):
    end=time.time()+timeout
    while time.time()<end:
        if not any(pid_alive(p) for p in pids):
            return True
        time.sleep(0.2)
    return not any(pid_alive(p) for p in pids)


def port_busy():
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(('127.0.0.1',5000))==0


def stop(quiet=False):
    servers=find_servers()
    if not servers:
        if not quiet:
            say('目前沒有在執行的編譯器')
        return True
    say('正在關閉編譯器...')
    with open(STOP_FILE,'w') as f:
        f.write('stop')
    pids=[p for p,_ in servers]
    # Shutting down normally gives exit code 0, so the terminal window closes by itself.
    if not wait_dead(pids,6):
        # Older server versions don't watch the stop file: end the whole console instead.
        for pid,console in servers:
            if pid_alive(pid):
                subprocess.run(['taskkill','/F','/T','/PID',str(console or pid)],capture_output=True)
        wait_dead(pids,5)
    try: os.remove(STOP_FILE)
    except OSError: pass
    if any(pid_alive(p) for p in pids):
        say('錯誤:編譯器沒有被關掉,請手動關閉它的終端機視窗')
        return False
    say('已關閉')
    return True


def refresh_path():
    """Re-read PATH from the registry so tools installed after this window opened (e.g. a JDK) are found."""
    import winreg
    parts=[]
    for hive,key in ((winreg.HKEY_LOCAL_MACHINE,r'SYSTEM\CurrentControlSet\Control\Session Manager\Environment'),
                     (winreg.HKEY_CURRENT_USER,'Environment')):
        try:
            with winreg.OpenKey(hive,key) as k:
                parts+=os.path.expandvars(winreg.QueryValueEx(k,'Path')[0]).split(';')
        except OSError:
            pass
    seen=set()
    merged=[]
    for p in parts+os.environ.get('PATH','').split(';'):
        if p and p.lower() not in seen:
            seen.add(p.lower())
            merged.append(p)
    os.environ['PATH']=';'.join(merged)


PIP_PACKAGES=['flask','flask-socketio','flask-cors','simple-websocket']
TOOLS=[
    # (說明, 檢查是否已安裝, winget 套件 ID)
    ('C++ 編譯器 g++ (約 250 MB)',lambda: shutil.which('g++') or shutil.which('clang++'),'BrechtSanders.WinLibs.POSIX.UCRT'),
    ('Java JDK 21 (約 180 MB,可能會跳出系統管理員權限的確認視窗)',lambda: shutil.which('javac'),'Microsoft.OpenJDK.21'),
]


def have_packages():
    try:
        import flask,flask_socketio,flask_cors  # noqa: F401
        return True
    except ImportError:
        return False


def pip_names():
    res=subprocess.run([sys.executable,'-m','pip','list','--format=json','--disable-pip-version-check'],capture_output=True,text=True)
    try:
        return {p['name'].lower() for p in json.loads(res.stdout)}
    except ValueError:
        return None


def pip_install():
    say('安裝 Python 套件中...')
    before=pip_names()
    base=[sys.executable,'-m','pip','install','--disable-pip-version-check']+PIP_PACKAGES
    ok=subprocess.run(base).returncode==0 or subprocess.run(base+['--user']).returncode==0
    after=pip_names()
    if before is not None and after is not None:
        # Only what this install added (flask and its dependencies), never what was already there.
        install_record.add('pip',sorted(after-before))
    if not ok:
        return False
    importlib.invalidate_caches()
    return have_packages()


def ask(question):
    try:
        return input(f'[compilor p] {question} (Y/n) ').strip().lower() in ('','y','yes')
    except EOFError:
        return False


def ensure_requirements():
    """Detect what's missing and, after one confirmation, install it (pip + winget)."""
    need_pip=not have_packages()
    need_tools=[t for t in TOOLS if not t[1]()]
    if not need_pip and not need_tools:
        return True
    say('第一次使用,這台電腦還缺少:')
    if need_pip:
        say('  - Python 套件 (flask 等,伺服器必要)')
    for label,_,_ in need_tools:
        say('  - '+label)
    if not ask('要現在自動下載安裝嗎?'):
        if need_pip:
            say('錯誤:沒有 Python 套件就無法啟動編譯器')
            return False
        say('略過安裝,缺少的語言會無法執行')
        return True
    if need_pip and not pip_install():
        say('錯誤:Python 套件安裝失敗,請檢查網路後再試一次')
        return False
    winget=shutil.which('winget')
    for label,installed,pkg in need_tools:
        if not winget:
            say('錯誤:這台電腦沒有 winget,請手動安裝:'+label)
            continue
        say('安裝 '+label+' 中...')
        subprocess.run([winget,'install','-e','--id',pkg,'--accept-package-agreements','--accept-source-agreements'])
        refresh_path()
        if installed():
            install_record.add('winget',[pkg])
            say('已安裝 '+label.split(' (')[0])
        else:
            say('錯誤:安裝失敗 '+label.split(' (')[0])
    return True


def wait_ready(console,timeout=90):
    end=time.time()+timeout
    while time.time()<end:
        if console.poll() is not None:
            return False
        try:
            body=urllib.request.urlopen(URL+'/',timeout=2).read()
            if b'compilor p' in body:
                return True
        except Exception:
            pass
        time.sleep(0.3)
    return False


REPO='archie-30/galaxy-compiler'
BRANCH='main'
VERSION_URL=f'https://raw.githubusercontent.com/{REPO}/{BRANCH}/VERSION'
VERSION_API_URL=f'https://api.github.com/repos/{REPO}/contents/VERSION?ref={BRANCH}'
ZIP_URL=f'https://github.com/{REPO}/archive/refs/heads/{BRANCH}.zip'
VERSION_FILE=os.path.join(PROJECT,'VERSION')
# List of the program files the last update (or first download) put here. The next
# update deletes the ones the new version no longer has; files never on the list
# (the user's own) are never deleted.
MANIFEST_FILE=os.path.join(PROJECT,'.galaxy_files')
MAIN_BAT='檢查更新並啟動.bat'
# Removed in earlier versions; used when there is no list yet (folders from before 1.0.6).
OBSOLETE_FILES={'stop_compiler.bat'}
# Top-level names an update must never touch (user data, local-only files).
UPDATE_SKIP={'compilor_data.json','.git','.stop_request','Galaxy Compiler.lnk',
             'installed_by_galaxy.json','.galaxy_python_installed','.galaxy_files','.galaxy_files.tmp'}


def fetch(url,timeout,accept=None):
    headers={'User-Agent':'galaxy-compiler-updater'}
    if accept:
        headers['Accept']=accept
    return urllib.request.urlopen(urllib.request.Request(url,headers=headers),timeout=timeout).read()


def fetch_remote_version():
    """The GitHub API is nearly instant; raw.githubusercontent.com can serve a stale
    copy for up to 5 minutes after a push, so it is only the fallback (the API allows
    60 anonymous requests per hour per IP, which a shared network could use up)."""
    try:
        return fetch(VERSION_API_URL,6,'application/vnd.github.raw+json').decode('utf-8','replace').strip()
    except Exception:
        return fetch(VERSION_URL,6).decode('utf-8','replace').strip()


def parse_version(text):
    return tuple(int(x) for x in re.findall(r'\d+',text)) or (0,)


def protected(rel):
    """rel uses '/'. True for user data and local-only files an update must not touch."""
    first=rel.split('/',1)[0]
    return first in UPDATE_SKIP or first.startswith('_backup_pc')


def inside_project(path):
    root=os.path.normcase(os.path.realpath(PROJECT))
    full=os.path.normcase(os.path.realpath(path))
    return full.startswith(root+os.sep)


def read_manifest():
    try:
        with open(MANIFEST_FILE,encoding='utf-8-sig') as f:
            return {l.strip().replace('\\','/') for l in f if l.strip()}
    except OSError:
        return None


def write_manifest(files):
    tmp=MANIFEST_FILE+'.tmp'
    with open(tmp,'w',encoding='utf-8',newline='\n') as f:
        f.write('\n'.join(sorted(files))+'\n')
    os.replace(tmp,MANIFEST_FILE)


def running_bat():
    """Full path of the launcher bat that started us, if it sits in this folder.

    The user may have renamed it. New bats pass GALAXY_BAT; older ones don't, so
    fall back to the command line of the cmd.exe that runs us."""
    candidates=[os.environ.get('GALAXY_BAT') or '']
    try:
        procs=list_processes()
        pid=os.getpid()
        for _ in range(6):
            p=procs.get(pid)
            if not p:
                break
            if (p.get('Name') or '').lower()=='cmd.exe':
                line=p.get('CommandLine') or ''
                # Double-clicking runs: cmd.exe /c ""C:\path\name.bat" "
                candidates+=[(a or b).strip('"') for a,b in re.findall(r'"([^"]+?\.bat)"|(\S+?\.bat)\b',line,re.I)]
            pid=p.get('ParentProcessId')
    except Exception:
        pass
    for c in candidates:
        if not c:
            continue
        full=os.path.abspath(os.path.join(PROJECT,c))
        if os.path.normcase(os.path.dirname(full))==os.path.normcase(PROJECT) and os.path.isfile(full):
            return full
    return None


def same_file(a,b):
    try:
        if os.path.getsize(a)!=os.path.getsize(b):
            return False
        with open(a,'rb') as fa,open(b,'rb') as fb:
            return fa.read()==fb.read()
    except OSError:
        return False


def apply_zip(data,launch_bat=None):
    """Extract the GitHub zip into a temp folder first, then copy over the project,
    so a broken download can never leave the folder half-updated. Then delete the
    program files the new version no longer has. Returns (updated, removed).

    The launcher bat may be overwritten while it is running: that is safe because
    its launch line ends with '& exit /b', so cmd never reads the file again."""
    with zipfile.ZipFile(io.BytesIO(data)) as z, tempfile.TemporaryDirectory() as tmp:
        names=[n for n in z.namelist() if n.split('/',1)[0]]
        top=names[0].split('/',1)[0]
        z.extractall(tmp)
        src=os.path.join(tmp,top)
        new_files=set()
        for folder,dirs,files in os.walk(src):
            rel_dir=os.path.relpath(folder,src)
            for f in files:
                rel=os.path.normpath(os.path.join(rel_dir,f)).replace(os.sep,'/')
                if not protected(rel):
                    new_files.add(rel)

        # A renamed launcher bat gets the new content under its own name, and no
        # second copy under the original name is added next to it.
        alias=None
        if launch_bat and MAIN_BAT in new_files and os.path.basename(launch_bat)!=MAIN_BAT:
            try:
                with open(launch_bat,encoding='utf-8',errors='replace') as f:
                    if 'launcher.py' in f.read():
                        alias=launch_bat
            except OSError:
                pass

        updated=0
        # VERSION goes last: if a copy fails half way, the old number stays and the
        # next start tries the whole update again.
        for rel in sorted(new_files,key=lambda r:(r=='VERSION',r)):
            source=os.path.join(src,rel)
            targets=[os.path.join(PROJECT,rel)]
            if alias and rel==MAIN_BAT:
                targets=[alias]+([targets[0]] if os.path.exists(targets[0]) else [])
            for dest in targets:
                if same_file(source,dest):
                    continue
                os.makedirs(os.path.dirname(dest),exist_ok=True)
                shutil.copy2(source,dest)
                updated+=1

    old_files=read_manifest()
    if old_files is None:
        old_files=set(OBSOLETE_FILES)
    keep={f.lower() for f in new_files}
    removed=0
    for rel in sorted(old_files):
        if rel.lower() in keep or protected(rel):
            continue
        path=os.path.join(PROJECT,rel)
        if not os.path.isfile(path) or not inside_project(path):
            continue
        if alias and os.path.normcase(path)==os.path.normcase(alias):
            continue
        try:
            os.remove(path)
            removed+=1
        except OSError:
            continue
        folder=os.path.dirname(path)
        while inside_project(folder) and not os.listdir(folder):
            os.rmdir(folder)
            folder=os.path.dirname(folder)
    write_manifest(new_files)
    return updated,removed


def check_update():
    """Returns True if files were updated. Never raises: offline or failures just skip."""
    if os.path.isdir(os.path.join(PROJECT,'.git')):
        say('這是開發用資料夾(有 .git),略過自動更新')
        return False
    try:
        remote=fetch_remote_version()
    except Exception:
        say('無法連線到 GitHub,略過檢查更新')
        return False
    try:
        local=open(VERSION_FILE,encoding='utf-8').read().strip()
    except OSError:
        local='0'
    if parse_version(remote)<=parse_version(local):
        say(f'已是最新版 (版本 {local})')
        return False
    say(f'發現新版本 {remote} (目前 {local}),下載更新中...')
    try:
        updated,removed=apply_zip(fetch(ZIP_URL,120),running_bat())
    except Exception as e:
        say(f'更新失敗,繼續使用目前的版本 ({e})')
        return False
    say(f'已更新到版本 {remote} (更新了 {updated} 個檔案'+(f',刪除了 {removed} 個舊版檔案' if removed else '')+')')
    return True


def tidy_legacy():
    """Folders updated by a launcher older than 1.0.6 have no file list yet: that old
    launcher never deleted files and, when the bat was renamed, added a second
    檢查更新並啟動.bat next to it. Clean that up once the new launcher runs."""
    if os.path.isdir(os.path.join(PROJECT,'.git')) or read_manifest() is not None:
        return
    for name in OBSOLETE_FILES:
        try:
            os.remove(os.path.join(PROJECT,name))
            say(f'已刪除舊版檔案 {name}')
        except OSError:
            pass
    main=os.path.join(PROJECT,MAIN_BAT)
    bat=running_bat()
    if not bat or not os.path.isfile(main) or os.path.normcase(bat)==os.path.normcase(main):
        return
    try:
        with open(bat,encoding='utf-8',errors='replace') as f:
            ours='launcher.py' in f.read()
        if ours:
            # Safe while that bat runs: its launch line ends with '& exit /b'.
            shutil.copy2(main,bat)
            os.remove(main)
            say(f'已把新版啟動檔內容更新到你改過名的 {os.path.basename(bat)}')
    except OSError:
        pass


def start():
    if not stop(quiet=True):
        return False
    if '--updated' not in sys.argv and check_update():
        # Run the freshly downloaded launcher so new requirements get checked too.
        return subprocess.run([sys.executable,os.path.join(PROJECT,'launcher.py'),'start','--updated']).returncode==0
    tidy_legacy()
    refresh_path()
    if not ensure_requirements():
        return False
    if port_busy():
        say('錯誤:5000 port 已經被其他程式佔用(可能是 cjp),請先關閉它再啟動')
        return False
    say('啟動伺服器中...')
    # Pass a string (not a list) so cmd sees the nested quotes as written.
    command=f'cmd /c "title {WINDOW_TITLE} & "{sys.executable}" "{SERVER}" || pause"'
    console=subprocess.Popen(command,cwd=PROJECT,creationflags=subprocess.CREATE_NEW_CONSOLE)
    if not wait_ready(console):
        say('錯誤:伺服器沒有成功啟動,請看「Galaxy Compiler」那個終端機視窗的訊息')
        return False
    say('伺服器已就緒,開啟瀏覽器')
    webbrowser.open(URL)
    return True


if __name__=='__main__':
    action=sys.argv[1] if len(sys.argv)>1 else ''
    if action=='start':
        ok=start()
    elif action=='stop':
        ok=stop()
    else:
        say('用法: launcher.py start | stop')
        ok=False
    sys.exit(0 if ok else 1)
