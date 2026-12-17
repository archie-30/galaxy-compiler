from flask import Flask,render_template,request,jsonify
from flask_socketio import SocketIO,emit
from flask_cors import CORS
import subprocess
import os
import select
import signal
import sys
import shutil
import codecs
import time
import errno
import hashlib
import threading
import json
import re

IS_WINDOWS=os.name=='nt'

if not IS_WINDOWS:
    import pty
    try:
        import eventlet
        eventlet.monkey_patch()
    except ImportError:
        pass

app=Flask(__name__,template_folder='templates')
app.config['SECRET_KEY']='galaxy_secret'
CORS(app)
socketio=SocketIO(app,cors_allowed_origins="*",async_mode='threading' if IS_WINDOWS else None)

runs={}  # browser tab (socket sid) -> Run, so tabs never see or stop each other's programs
runs_lock=threading.Lock()
last_compiled_hashes={}

PCH_HEADERS=['iostream','string','vector','algorithm','cmath','cstdlib','cstring','iomanip','map','set','queue','stack','deque','utility','numeric','climits','fstream','sstream','unordered_map','unordered_set']

PY_ENV_OVERRIDES={
    "PYTHONIOENCODING":"utf-8",
    "PYTHONUNBUFFERED":"1",
    "PYTHONDONTWRITEBYTECODE":"1",
    "PYTHON_COLORS":"0",
    "NO_COLOR":"1"
}

def ensure_pch(compiler,workspace,env,flags):
    if 'clang' not in os.path.basename(compiler):
        return []
    h=os.path.join(workspace,'galaxy_pch.h')
    pch=h+'.pch'
    if not os.path.exists(pch):
        with open(h,'w',encoding='utf-8') as fw:
            fw.write(''.join(f'#include <{x}>\n' for x in PCH_HEADERS))
        res=subprocess.run([compiler,'-x','c++-header',h,'-o',pch]+flags,capture_output=True,text=True,env=env,cwd=workspace)
        if res.returncode!=0:
            return []
    return ['-include-pch',pch]

def setup_gcc_system_pch(compiler):
    """g++ only: precompile iostream and bits/stdc++.h next to the real headers.
    GCC picks up a sibling '<header>.gch' automatically and silently falls back
    to the plain header if it doesn't match, so this can only speed builds up."""
    try:
        ver=subprocess.run([compiler,'--version'],capture_output=True,text=True,timeout=10)
        if 'clang' in ver.stdout.lower():
            return
        probe=subprocess.run([compiler,'-E','-x','c++','-v','-'],input='',capture_output=True,text=True,timeout=10)
        dirs=[]
        collecting=False
        for line in probe.stderr.splitlines():
            if 'search starts here' in line:
                collecting=True
                continue
            if line.startswith('End of search list'):
                break
            if collecting:
                dirs.append(line.strip())
        targets=[]
        for d in dirs:
            for header in (os.path.join(d,'iostream'),os.path.join(d,'bits','stdc++.h')):
                if os.path.isfile(header) and not os.path.exists(header+'.gch'):
                    targets.append(header)
        for header in targets:
            log(f"Precompiling header for faster builds: {header}")
            subprocess.run([compiler,'-O0','-g0','-pipe','-x','c++-header',header,'-o',header+'.gch'],capture_output=True,text=True,timeout=180)
        try:
            import install_record  # so 移除編譯器.bat can delete these files later
            install_record.add('gch',[h+'.gch' for h in targets if os.path.exists(h+'.gch')])
        except Exception:
            pass
    except Exception as e:
        log(f"Precompiled header setup skipped: {e}")

class Run:
    def __init__(self,proc,fd=None,sid=None):
        self.proc=proc
        self.fd=fd
        self.sid=sid
        self.closed=False
        self.stopped=False
        self.strip=''
        self.lock=threading.Lock()

    def close_fd(self):
        with self.lock:
            if self.closed:
                return
            self.closed=True
            if IS_WINDOWS:
                for stream in (self.proc.stdin,self.proc.stdout):
                    try: stream.close()
                    except Exception: pass
            else:
                try: os.close(self.fd)
                except OSError: pass

    def close_stdin(self):
        with self.lock:
            if self.closed:
                return
            try: self.proc.stdin.close()
            except Exception: pass

    def write(self,data):
        with self.lock:
            if self.closed:
                return False
            try:
                if IS_WINDOWS:
                    self.proc.stdin.write(data)
                    self.proc.stdin.flush()
                else:
                    os.write(self.fd,data)
                return True
            except (OSError,ValueError):
                return False

JAVA_LAUNCHER='GalaxyLauncher'
JAVA_LAUNCHER_SRC=r'''import java.io.*;
import java.lang.reflect.*;
import java.util.*;
public class GalaxyLauncher{
    public static void main(String[] args) throws Exception{
        System.setOut(new PrintStream(new FileOutputStream(FileDescriptor.out),true,"UTF-8"));
        System.setErr(new PrintStream(new FileOutputStream(FileDescriptor.err),true,"UTF-8"));
        Method m=Class.forName(args[0]).getMethod("main",String[].class);
        m.setAccessible(true);
        try{
            m.invoke(null,(Object)new String[0]);
        }
        catch(InvocationTargetException e){
            Throwable t=e.getCause();
            clean(t);
            System.err.print("Exception in thread \"main\" ");
            t.printStackTrace();
            System.exit(1);
        }
    }
    static void clean(Throwable t){
        Set<Throwable> seen=new HashSet<>();
        while(t!=null&&seen.add(t)){
            List<StackTraceElement> keep=new ArrayList<>();
            for(StackTraceElement s:t.getStackTrace()){
                String c=s.getClassName();
                if(c.startsWith("jdk.internal.reflect")||c.startsWith("java.lang.reflect")||c.equals("GalaxyLauncher")){
                    continue;
                }
                keep.add(s);
            }
            t.setStackTrace(keep.toArray(new StackTraceElement[0]));
            t=t.getCause();
        }
    }
}
'''
JAVA_MAIN_RE=re.compile(r'public\s+static\s+void\s+main\s*\(|static\s+public\s+void\s+main\s*\(')
JAVA_PKG_RE=re.compile(r'^\s*package\s+([\w.]+)\s*;',re.M)

def java_main_class(files):
    cands=[]
    for f in files:
        name=os.path.basename(f.get('name',''))
        if not name.endswith('.java'):
            continue
        code=f.get('code','')
        if JAVA_MAIN_RE.search(code):
            m=JAVA_PKG_RE.search(code)
            cls=name[:-5]
            cands.append((name!='Main.java',(m.group(1)+'.' if m else '')+cls))
    if not cands:
        return None
    cands.sort()
    return cands[0][1]

def truncate_diagnostics(text,max_lines=300):
    lines=text.split('\n')
    if len(lines)<=max_lines:
        return text
    kept='\n'.join(lines[:max_lines])
    remaining=len(lines)-max_lines
    return kept+f'\n... ({remaining} more lines truncated - fix the errors above and recompile)\n'

def log(msg):
    print(f"[System] {msg}")
    sys.stdout.flush()

def kill_existing_process(sid=None):
    """Stop the program running in one browser tab (sid), or in every tab when sid is None."""
    with runs_lock:
        targets=list(runs.values()) if sid is None else [runs[sid]] if sid in runs else []
        for run in targets:
            runs.pop(run.sid,None)
    for run in targets:
        stop_run(run)

def stop_run(run):
    run.stopped=True
    proc=run.proc
    if proc.poll() is None:
        if IS_WINDOWS:
            # Synchronous on purpose: Windows can't overwrite galaxy_runner.exe while it is still running.
            try: subprocess.run(['taskkill','/F','/T','/PID',str(proc.pid)],capture_output=True)
            except Exception: pass
            try: proc.wait(timeout=2.0)
            except Exception: pass
            return
        try: os.killpg(os.getpgid(proc.pid),signal.SIGTERM)
        except Exception: pass
        def reaper():
            try:
                proc.wait(timeout=1.0)
            except Exception:
                try: os.killpg(os.getpgid(proc.pid),signal.SIGKILL)
                except Exception: pass
                try: proc.wait(timeout=1.0)
                except Exception: pass
        threading.Thread(target=reaper,daemon=True).start()

def make_pusher(run):
    decoder=codecs.getincrementaldecoder("utf-8")(errors='replace')
    def push(raw,final=False):
        text=decoder.decode(raw,final=final).replace('\r\n','\n')
        if run.strip:
            text=text.replace(run.strip,'')
        if text and not run.stopped:
            socketio.emit('program_output',{'data':text},to=run.sid)
    return push

def finish_run(run):
    run.close_fd()
    with runs_lock:
        if runs.get(run.sid) is run:
            runs.pop(run.sid,None)
    if not run.stopped:
        socketio.emit('program_status',{'status':'finished'},to=run.sid)

def read_output(run):
    fd=run.fd
    proc=run.proc
    push=make_pusher(run)
    log("Starting output read loop...")
    try:
        while not run.closed:
            try:
                r,_,_=select.select([fd],[],[],0.01)
            except (OSError,ValueError):
                break
            if fd in r:
                try:
                    data=os.read(fd,4096)
                except OSError:
                    break
                if not data:
                    break
                push(data)
            if proc.poll() is not None:
                socketio.sleep(0.01)
                while not run.closed:
                    try:
                        r,_,_=select.select([fd],[],[],0.01)
                        if fd not in r:
                            break
                        data=os.read(fd,4096)
                    except (OSError,ValueError):
                        break
                    if not data:
                        break
                    push(data)
                break
            socketio.sleep(0.005)
        push(b'',final=True)
    finally:
        finish_run(run)

def read_output_windows(run):
    push=make_pusher(run)
    log("Starting output read loop (Windows)...")
    try:
        fd=run.proc.stdout.fileno()
        while True:
            try:
                data=os.read(fd,4096)
            except (OSError,ValueError):
                break
            if not data:
                break
            push(data)
        push(b'',final=True)
    finally:
        finish_run(run)

@app.route('/')
def home():
    return render_template('index.html')

DATA_FILE=os.path.join(os.path.dirname(os.path.abspath(__file__)),'compilor_data.json')
DATA_LANGS=('cpp','python','java')
data_lock=threading.Lock()

def empty_data():
    return {'version':1,'savedAt':None,'cpp':{'projects':[],'folders':[],'deleted':{}},'python':{'projects':[],'folders':[],'deleted':{}},'java':{'projects':[],'folders':[],'deleted':{}}}

def read_data():
    if not os.path.exists(DATA_FILE):
        return None
    with open(DATA_FILE,'r',encoding='utf-8') as f:
        return json.load(f)

def write_data(data):
    data['version']=1
    data['savedAt']=time.strftime('%Y-%m-%dT%H:%M:%S')
    tmp=DATA_FILE+'.tmp'
    with open(tmp,'w',encoding='utf-8') as f:
        json.dump(data,f,ensure_ascii=False,separators=(',',':'))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp,DATA_FILE)
    return data['savedAt']

def clean_bucket(bucket):
    if not isinstance(bucket,dict):
        return None
    projects=bucket.get('projects')
    folders=bucket.get('folders',[])
    deleted=bucket.get('deleted',{})
    if not isinstance(projects,list) or not isinstance(folders,list):
        return None
    if not isinstance(deleted,dict):
        deleted={}
    return {'projects':[p for p in projects if isinstance(p,dict)],'folders':[f for f in folders if isinstance(f,dict)],'deleted':{str(k):v for k,v in deleted.items() if isinstance(v,(int,float))}}

def stamp(item):
    v=item.get('updatedAt')
    return v if isinstance(v,(int,float)) else 0

def merge_list(base_list,inc_list,deleted,prefix):
    base_map={x.get('id'):x for x in base_list if x.get('id') is not None}
    out=[]
    seen=set()
    for x in inc_list:
        xid=x.get('id')
        if xid is None or xid in seen:
            continue
        seen.add(xid)
        b=base_map.get(xid)
        out.append(b if b is not None and stamp(b)>=stamp(x) else x)
    for x in base_list:
        xid=x.get('id')
        if xid is not None and xid not in seen:
            seen.add(xid)
            out.append(x)
    kept=[]
    for x in out:
        if prefix=='' and x.get('id')=='main':
            kept.append(x)
            continue
        t=deleted.get(prefix+str(x.get('id')))
        if t is not None and t>=stamp(x):
            continue
        kept.append(x)
    return kept

def merge_bucket(base,inc):
    base=clean_bucket(base) or {'projects':[],'folders':[],'deleted':{}}
    deleted=dict(base['deleted'])
    for k,v in inc['deleted'].items():
        if v>deleted.get(k,0):
            deleted[k]=v
    folders=merge_list(base['folders'],inc['folders'],deleted,'f:')
    folder_ids={f.get('id') for f in folders}
    projects=[]
    for p in merge_list(base['projects'],inc['projects'],deleted,''):
        if p.get('folderId') and p.get('folderId') not in folder_ids:
            p=dict(p)
            p['folderId']=None
        projects.append(p)
    return {'projects':projects,'folders':folders,'deleted':deleted}

@app.route('/api/data',methods=['GET'])
def api_get_data():
    try:
        with data_lock:
            data=read_data()
    except Exception as e:
        log(f"Read data failed: {e}")
        return jsonify({'ok':False,'error':'read_failed'}),500
    if data is None:
        return jsonify({'ok':True,'exists':False})
    return jsonify({'ok':True,'exists':True,'data':data})

@app.route('/api/data',methods=['POST'])
def api_merge_all():
    body=request.get_json(force=True,silent=True)
    if not isinstance(body,dict):
        return jsonify({'ok':False,'error':'bad_format'}),400
    try:
        with data_lock:
            data=read_data() or empty_data()
            for lang in DATA_LANGS:
                if lang in body:
                    inc=clean_bucket(body[lang])
                    if inc is None:
                        return jsonify({'ok':False,'error':'bad_format'}),400
                    data[lang]=merge_bucket(data.get(lang),inc)
            saved_at=write_data(data)
    except Exception as e:
        log(f"Write data failed: {e}")
        return jsonify({'ok':False,'error':'write_failed'}),500
    return jsonify({'ok':True,'savedAt':saved_at})

@app.route('/api/data/<lang>',methods=['POST'])
def api_save_lang(lang):
    if lang not in DATA_LANGS:
        return jsonify({'ok':False,'error':'bad_lang'}),400
    inc=clean_bucket(request.get_json(force=True,silent=True))
    if inc is None:
        return jsonify({'ok':False,'error':'bad_format'}),400
    try:
        with data_lock:
            data=read_data() or empty_data()
            merged=merge_bucket(data.get(lang),inc)
            data[lang]=merged
            saved_at=write_data(data)
    except Exception as e:
        log(f"Write data failed: {e}")
        return jsonify({'ok':False,'error':'write_failed'}),500
    return jsonify({'ok':True,'savedAt':saved_at,'bucket':merged})

def base_workspace_dir():
    home_dir=os.environ.get('HOME') or os.environ.get('USERPROFILE') or '/data/data/com.termux/files/home'
    if not os.path.exists(home_dir):
        home_dir=os.getcwd()
    path=os.path.join(home_dir,"galaxy_workspace")
    os.makedirs(path,exist_ok=True)
    return path

def session_workspace_dir(sid):
    safe=re.sub(r'[^A-Za-z0-9_-]','',sid or 'default')[:40] or 'default'
    return os.path.join(base_workspace_dir(),'sessions',safe)

def forget_session(sid):
    kill_existing_process(sid)
    path=session_workspace_dir(sid)
    for key in [k for k in last_compiled_hashes if k[0].startswith(path)]:
        last_compiled_hashes.pop(key,None)
    def remove_later():
        time.sleep(3)  # give a just-killed program time to release its .exe on Windows
        shutil.rmtree(path,ignore_errors=True)
    threading.Thread(target=remove_later,daemon=True).start()

connected_sids=set()
connected_lock=threading.Lock()
idle_timer=None
# Auto-shutdown, on Windows only by default: on a tablet, Android drops the page's
# connection whenever the browser goes to the background, which would look like
# "all tabs closed". GALAXY_KEEP_RUNNING=1 turns it off on Windows too;
# GALAXY_KEEP_RUNNING=0 turns it on elsewhere.
# - IDLE_GRACE: seconds after the last browser tab closes. The grace period also lets a
#   page refresh (disconnect, then reconnect) keep the server alive.
# - IDLE_LIMIT: seconds with no user activity (typing, clicking, running, saving),
#   even with tabs still open. The page reports activity through 'user_activity'.
#   A program that is still running counts as activity.
IDLE_GRACE=float(os.environ.get('GALAXY_IDLE_GRACE','300'))
IDLE_LIMIT=float(os.environ.get('GALAXY_IDLE_LIMIT','1800'))
KEEP_RUNNING=os.environ.get('GALAXY_KEEP_RUNNING','0' if IS_WINDOWS else '1')=='1'
last_activity=time.time()

def touch_activity():
    global last_activity
    last_activity=time.time()

@app.before_request
def note_http_activity():
    if request.method=='POST':  # project saves
        touch_activity()

def watch_idle():
    while True:
        time.sleep(min(15,max(1,IDLE_LIMIT/4)))
        with runs_lock:
            busy=bool(runs)
        if busy:
            touch_activity()
            continue
        if time.time()-last_activity<IDLE_LIMIT:
            continue
        minutes=round(IDLE_LIMIT/60)
        log(f"No activity for {minutes} minutes, shutting down...")
        with connected_lock:
            has_tabs=bool(connected_sids)
        if has_tabs:
            socketio.emit('server_closing',{'message':f'編譯器閒置超過 {minutes} 分鐘,已自動關閉。要繼續使用,請重新雙擊「檢查更新並啟動.bat」。'})
            time.sleep(1)  # let the notice reach the page before exiting
        kill_existing_process()
        os._exit(0)

def shutdown_if_idle():
    with connected_lock:
        if connected_sids:
            return
    log("All browser tabs are closed, shutting down...")
    kill_existing_process()
    os._exit(0)

@socketio.on('connect')
def handle_connect(*args):
    global idle_timer
    with connected_lock:
        connected_sids.add(request.sid)
        if idle_timer is not None:
            idle_timer.cancel()
            idle_timer=None
    touch_activity()

@socketio.on('user_activity')
def handle_user_activity(*args):
    touch_activity()

@socketio.on('disconnect')
def handle_disconnect(*args):
    global idle_timer
    forget_session(request.sid)
    with connected_lock:
        connected_sids.discard(request.sid)
        if connected_sids or KEEP_RUNNING:
            return
        if idle_timer is not None:
            idle_timer.cancel()
        idle_timer=threading.Timer(IDLE_GRACE,shutdown_if_idle)
        idle_timer.daemon=True
        idle_timer.start()

@socketio.on('run_code_v2')
def handle_run_code(data):
    touch_activity()
    sid=request.sid
    kill_existing_process(sid)
    lang=data.get('lang','cpp')
    files=data.get('files',[])
    single_code=data.get('code')
    log(f"Received run request ({lang})...")

    base_workspace=base_workspace_dir()
    # Each tab compiles in its own folder so two tabs never overwrite each other's files.
    workspace=session_workspace_dir(sid)
    os.makedirs(workspace,exist_ok=True)

    if not files and single_code:
        ext='.cpp' if lang=='cpp' else '.py'
        files=[{'name':f'main{ext}','code':single_code}]

    if not files:
        emit('program_output',{'data':"Error: No code received.\n"})
        emit('program_status',{'status':'error'})
        return

    if lang=='java':
        workspace=os.path.join(workspace,'java')
        os.makedirs(workspace,exist_ok=True)
        keep={os.path.basename(f.get('name','')) for f in files}|{JAVA_LAUNCHER+'.java'}
        try:
            for root,dirs,names in os.walk(workspace):
                for name in names:
                    full=os.path.join(root,name)
                    if name.endswith('.java') and root==workspace and name not in keep:
                        os.remove(full)
        except OSError:
            pass

    if lang=='python':
        keep={os.path.basename(f.get('name','')) for f in files}
        try:
            for name in os.listdir(workspace):
                if name.endswith('.py') and name not in keep:
                    os.remove(os.path.join(workspace,name))
            shutil.rmtree(os.path.join(workspace,'__pycache__'),ignore_errors=True)
        except OSError:
            pass

    cpp_sources=[]
    h_sources=[]
    main_python_file=None

    try:
        for f in files:
            fname=os.path.basename(f.get('name',''))
            fcode=f.get('code','')
            if not fname:
                continue
            file_path=os.path.join(workspace,fname)
            with open(file_path,"w",encoding='utf-8') as fw:
                fw.write(fcode)
            if lang=='cpp':
                if fname.endswith('.cpp'):
                    cpp_sources.append(file_path)
                elif fname.endswith('.h') or fname.endswith('.hpp'):
                    h_sources.append(file_path)
            elif lang=='python':
                if fname.lower()=='main.py' or main_python_file is None:
                    main_python_file=file_path
    except Exception as e:
        emit('program_output',{'data':f"Error: write failed: {e}\n"})
        emit('program_status',{'status':'error'})
        return

    my_env=os.environ.copy()
    if not IS_WINDOWS:
        my_env["LANG"]="C.UTF-8"
        my_env["LC_ALL"]="C.UTF-8"
    my_env["PYTHONIOENCODING"]="utf-8"

    stdbuf_exe=shutil.which("stdbuf")
    use_stdbuf=stdbuf_exe is not None

    if lang=='java':
        javac_exe=shutil.which("javac")
        java_exe=shutil.which("java")
        if not javac_exe or not java_exe:
            emit('program_output',{'data':"Error: Java (JDK) not found. Please install a JDK first.\n"})
            emit('program_status',{'status':'error'})
            return
        java_files=sorted(os.path.basename(f.get('name','')) for f in files if os.path.basename(f.get('name','')).endswith('.java'))
        if not java_files:
            emit('program_output',{'data':"Error: Java source code (.java) not found.\n"})
            emit('program_status',{'status':'error'})
            return
        main_class=java_main_class(files)
        if not main_class:
            emit('program_output',{'data':"Error: no 'public static void main(String[] args)' found.\n"})
            emit('program_status',{'status':'error'})
            return
        launcher_path=os.path.join(workspace,JAVA_LAUNCHER+'.java')
        try:
            with open(launcher_path,'r',encoding='utf-8') as fr:
                launcher_ok=fr.read()==JAVA_LAUNCHER_SRC
        except OSError:
            launcher_ok=False
        if not launcher_ok:
            with open(launcher_path,'w',encoding='utf-8') as fw:
                fw.write(JAVA_LAUNCHER_SRC)
        digest=hashlib.md5(''.join(f"{os.path.basename(f.get('name',''))}\0{f.get('code','')}\0" for f in files).encode('utf-8')).hexdigest()
        launcher_class=os.path.join(workspace,JAVA_LAUNCHER+'.class')
        if last_compiled_hashes.get((workspace,'__java__'))!=digest or not os.path.exists(launcher_class):
            for root,dirs,names in os.walk(workspace):
                for name in names:
                    if name.endswith('.class'):
                        try: os.remove(os.path.join(root,name))
                        except OSError: pass
            build_cmd=[javac_exe,'-J-XX:+UseSerialGC','-J-XX:TieredStopAtLevel=1','-encoding','UTF-8','-Xmaxerrs','20','-nowarn','-d','.']+java_files+[JAVA_LAUNCHER+'.java']
            if IS_WINDOWS:
                # Piped javac output otherwise uses the ANSI code page (cp950 on zh-TW Windows).
                build_cmd[1:1]=['-J-Dstdout.encoding=UTF-8','-J-Dstderr.encoding=UTF-8']
            log(f"Building: {' '.join(build_cmd)}")
            build_res=subprocess.run(build_cmd,capture_output=True,text=True,encoding='utf-8',errors='replace',env=my_env,cwd=workspace)
            if build_res.returncode!=0:
                last_compiled_hashes.pop((workspace,'__java__'),None)
                err_msg=truncate_diagnostics(build_res.stderr.replace('\r\n','\n').replace(workspace+os.sep,''))
                emit('program_output',{'data':f"error: compilation failed\n{err_msg}"})
                emit('program_status',{'status':'error'})
                return
            last_compiled_hashes[(workspace,'__java__')]=digest
        else:
            log("Code unchanged. Skipping compilation entirely!")
        my_env.pop("JAVA_TOOL_OPTIONS",None)
        run_cmd=[java_exe,'-XX:+UseSerialGC','-XX:TieredStopAtLevel=1','-Xss64m','-Dfile.encoding=UTF-8','-Dstdout.encoding=UTF-8','-Dstderr.encoding=UTF-8','-cp','.',JAVA_LAUNCHER,main_class]
        cwd=workspace
    elif lang=='python':
        if not main_python_file:
            emit('program_output',{'data':"Error: Python executable (.py) not found.\n"})
            emit('program_status',{'status':'error'})
            return
        # On Windows 'python3' is usually the Microsoft Store stub, not a real interpreter.
        if IS_WINDOWS:
            python_exe=shutil.which("python") or shutil.which("python3")
        else:
            python_exe=shutil.which("python3") or shutil.which("python")
        if not python_exe:
            emit('program_output',{'data':"Error: 'python' command not found.\n"})
            emit('program_status',{'status':'error'})
            return
        my_env.update(PY_ENV_OVERRIDES)
        my_env.pop("FORCE_COLOR",None)
        run_cmd=[python_exe,'-u',os.path.basename(main_python_file)]
        cwd=workspace
    else:
        if not cpp_sources:
            emit('program_output',{'data':"Error: C++ source code (.cpp) not found.\n"})
            emit('program_status',{'status':'error'})
            return
        exe_file=os.path.join(workspace,"galaxy_runner.exe" if IS_WINDOWS else "galaxy_runner")

        compiler=shutil.which("clang++") or shutil.which("g++")
        if not compiler:
            emit('program_output',{'data':"Error: 'clang++' or 'g++' not found.\n"})
            emit('program_status',{'status':'error'})
            return

        header_changed=False
        for h_file in h_sources:
            fname=os.path.basename(h_file)
            with open(h_file,'r',encoding='utf-8') as fr:
                curr_hash=hashlib.md5(fr.read().encode('utf-8')).hexdigest()
            if last_compiled_hashes.get((workspace,fname))!=curr_hash:
                header_changed=True
                last_compiled_hashes[(workspace,fname)]=curr_hash

        ld_flag=[]
        if shutil.which("mold"):
            ld_flag=['-fuse-ld=mold']
        elif shutil.which("ld.lld"):
            ld_flag=['-fuse-ld=lld']
        is_clang='clang' in os.path.basename(compiler)
        err_limit_flag=['-ferror-limit=20'] if is_clang else ['-fmax-errors=20']
        base_flags=['-O0','-g0','-pipe']+err_limit_flag
        pch_flags=ensure_pch(compiler,base_workspace,my_env,base_flags)

        if len(cpp_sources)==1:
            cpp_file=cpp_sources[0]
            fname=os.path.basename(cpp_file)
            with open(cpp_file,'r',encoding='utf-8') as fr:
                curr_hash=hashlib.md5(fr.read().encode('utf-8')).hexdigest()
            if header_changed or not os.path.exists(exe_file) or last_compiled_hashes.get((workspace,fname))!=curr_hash:
                build_cmd=[compiler]+base_flags+pch_flags+[cpp_file,'-o',exe_file]+ld_flag
                log(f"Building: {' '.join(build_cmd)}")
                build_res=subprocess.run(build_cmd,capture_output=True,text=True,env=my_env,cwd=workspace)
                if build_res.returncode!=0:
                    err_msg=truncate_diagnostics(build_res.stderr.replace('\r\n','\n').replace(workspace+os.sep,''))
                    emit('program_output',{'data':f"error: compilation failed\n{err_msg}"})
                    emit('program_status',{'status':'error'})
                    return
                last_compiled_hashes[(workspace,fname)]=curr_hash
            else:
                log("Code unchanged. Skipping compilation & linking entirely!")
        else:
            obj_files=[]
            cpp_changed=False
            for cpp_file in cpp_sources:
                fname=os.path.basename(cpp_file)
                obj_file=cpp_file[:-4]+".o"
                obj_files.append(obj_file)
                with open(cpp_file,'r',encoding='utf-8') as fr:
                    curr_hash=hashlib.md5(fr.read().encode('utf-8')).hexdigest()
                need_compile=False
                if header_changed or not os.path.exists(obj_file):
                    need_compile=True
                elif last_compiled_hashes.get((workspace,fname))!=curr_hash:
                    need_compile=True
                if need_compile:
                    cpp_changed=True
                    compile_cmd=[compiler,'-c',cpp_file,'-o',obj_file]+base_flags+pch_flags
                    log(f"Compiling object: {' '.join(compile_cmd)}")
                    comp_res=subprocess.run(compile_cmd,capture_output=True,text=True,env=my_env,cwd=workspace)
                    if comp_res.returncode!=0:
                        err_msg=truncate_diagnostics(comp_res.stderr.replace('\r\n','\n').replace(workspace+os.sep,''))
                        emit('program_output',{'data':f"error: compilation failed\n{err_msg}"})
                        emit('program_status',{'status':'error'})
                        return
                    last_compiled_hashes[(workspace,fname)]=curr_hash
            if cpp_changed or not os.path.exists(exe_file):
                link_cmd=[compiler]+obj_files+['-o',exe_file]+ld_flag
                log(f"Linking: {' '.join(link_cmd)}")
                link_res=subprocess.run(link_cmd,capture_output=True,text=True,env=my_env,cwd=workspace)
                if link_res.returncode!=0:
                    err_msg=truncate_diagnostics(link_res.stderr.replace('\r\n','\n').replace(workspace+os.sep,''))
                    emit('program_output',{'data':f"error: linking failed\n{err_msg}"})
                    emit('program_status',{'status':'error'})
                    return
            else:
                log("Code unchanged. Skipping compilation & linking entirely!")

        run_cmd=[exe_file]
        if use_stdbuf:
            run_cmd=[stdbuf_exe,'-o0','-e0']+run_cmd
        cwd=workspace

    if IS_WINDOWS:
        try:
            log(f"Starting process: {run_cmd}")
            proc=subprocess.Popen(run_cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,env=my_env,cwd=cwd)
            run=Run(proc,sid=sid)
            run.strip=workspace+os.sep
            with runs_lock:
                runs[sid]=run
            emit('program_output',{'data':""})
            socketio.start_background_task(read_output_windows,run)
        except Exception as e:
            msg=f"Error: failed to start process: {str(e)}\n"
            if getattr(e,'winerror',None)==4551:
                msg+=("\n[說明] Windows「智慧型應用程式控制」(Smart App Control) 封鎖了剛編譯出來的程式。\n"
                      "它只允許有數位簽章的程式執行，而自己編譯的 C++ 程式一定沒有簽章，所以在這台電腦上 C++ 無法執行。\n"
                      "Python 和 Java 不受影響，可以正常使用。\n")
            emit('program_output',{'data':msg})
            emit('program_status',{'status':'error'})
        return

    master_fd=None
    slave_fd=None
    try:
        master_fd,slave_fd=pty.openpty()
        try:
            import termios
            attrs=termios.tcgetattr(slave_fd)
            attrs[3]=attrs[3]&~termios.ECHO
            termios.tcsetattr(slave_fd,termios.TCSANOW,attrs)
        except Exception:
            pass
        log(f"Starting process: {run_cmd}")
        proc=subprocess.Popen(run_cmd,stdin=slave_fd,stdout=slave_fd,stderr=slave_fd,preexec_fn=os.setsid,close_fds=True,env=my_env,cwd=cwd)
        os.close(slave_fd)
        slave_fd=None
        run=Run(proc,master_fd,sid=sid)
        run.strip=workspace+os.sep
        with runs_lock:
            runs[sid]=run
        emit('program_output',{'data':""})
        socketio.start_background_task(read_output,run)
    except Exception as e:
        emit('program_output',{'data':f"Error: failed to start process: {str(e)}\n"})
        emit('program_status',{'status':'error'})
        for fd in (slave_fd,master_fd):
            if fd is not None:
                try: os.close(fd)
                except OSError: pass

@socketio.on('send_input')
def handle_input(data):
    touch_activity()
    with runs_lock:
        run=runs.get(request.sid)
    if run is None:
        return
    text=data.get('input') if isinstance(data,dict) else None
    if text is None:
        return
    if IS_WINDOWS and text=='\x04':
        # A pipe has no terminal to turn Ctrl+D into end-of-input, so close stdin instead.
        run.close_stdin()
        return
    run.write((text+'\n').encode('utf-8'))

@socketio.on('stop_code')
def handle_stop(*args):
    touch_activity()
    kill_existing_process(request.sid)
    emit('program_output',{'data':"\n[Program Stopped]"})

STOP_FILE=os.path.join(os.path.dirname(os.path.abspath(__file__)),'.stop_request')

def watch_stop_file():
    # launcher.py asks for shutdown by creating this file; exiting with code 0
    # (instead of being killed) lets Windows Terminal close the tab on its own.
    while True:
        time.sleep(0.5)
        if os.path.exists(STOP_FILE):
            log("Stop requested, shutting down...")
            try: os.remove(STOP_FILE)
            except OSError: pass
            kill_existing_process()
            os._exit(0)

if __name__=='__main__':
    log("Server starting (Interactive Optimized)...")
    try: os.remove(STOP_FILE)
    except OSError: pass
    threading.Thread(target=watch_stop_file,daemon=True).start()
    if not KEEP_RUNNING:
        threading.Thread(target=watch_idle,daemon=True).start()
    shutil.rmtree(os.path.join(base_workspace_dir(),'sessions'),ignore_errors=True)  # leftovers from tabs of an earlier run
    _pch_compiler=shutil.which("clang++") or shutil.which("g++")
    if _pch_compiler:
        setup_gcc_system_pch(_pch_compiler)
    try:
        socketio.run(app,host='0.0.0.0',port=5000,debug=False,allow_unsafe_werkzeug=True)
    except OSError:
        log("Port 5000 is in use, please close the old server and restart")
        sys.exit(1)
