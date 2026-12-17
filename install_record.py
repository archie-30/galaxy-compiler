"""What Galaxy Compiler installed on this computer, so 移除編譯器.bat removes only that.

Anything the computer already had is never written here, so it is never removed.
"""
import json
import os

PROJECT=os.path.dirname(os.path.abspath(__file__))
RECORD_FILE=os.path.join(PROJECT,'installed_by_galaxy.json')
# 檢查更新並啟動.bat installs Python before any Python code can run, so it leaves
# this plain-text marker ("<winget id> [launcher_new]") and load() folds it in.
PYTHON_MARKER=os.path.join(PROJECT,'.galaxy_python_installed')
KINDS=('winget','pip','gch')


def save(data):
    tmp=RECORD_FILE+'.tmp'
    with open(tmp,'w',encoding='utf-8') as f:
        json.dump(data,f,ensure_ascii=False,indent=2)
    os.replace(tmp,RECORD_FILE)


def load():
    try:
        with open(RECORD_FILE,encoding='utf-8') as f:
            data=json.load(f)
        if not isinstance(data,dict):
            data={}
    except (OSError,ValueError):
        data={}
    for kind in KINDS:
        if not isinstance(data.get(kind),list):
            data[kind]=[]
    data.setdefault('python',None)
    if os.path.exists(PYTHON_MARKER):
        try:
            with open(PYTHON_MARKER,encoding='utf-8',errors='replace') as f:
                words=f.read().split()
        except OSError:
            words=[]
        if words and not data['python']:
            data['python']={'winget_id':words[0],'launcher_new':'launcher_new' in words}
            save(data)
        try:
            os.remove(PYTHON_MARKER)
        except OSError:
            pass
    return data


def add(kind,items):
    """Remember items of one kind (winget ids, pip package names, .gch paths)."""
    items=[x for x in items if x]
    if not items:
        return
    try:
        data=load()
        for x in items:
            if x not in data[kind]:
                data[kind].append(x)
        save(data)
    except OSError:
        pass  # never let bookkeeping break the compiler itself
