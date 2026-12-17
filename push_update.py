"""Push local changes to GitHub: VERSION +1, commit, push. Used by 推送更新至github.bat.

Usage: push_update.py ["commit message"] [--yes]
"""
import os
import re
import subprocess
import sys

PROJECT=os.path.dirname(os.path.abspath(__file__))
REPO_URL=os.environ.get('GALAXY_REPO_URL','https://github.com/archie-30/galaxy-compiler.git')
PAGE_URL='https://github.com/archie-30/galaxy-compiler'
BRANCH='main'
VERSION_FILE=os.path.join(PROJECT,'VERSION')

try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass


def say(msg):
    print(f'[推送更新] {msg}',flush=True)


def die(msg):
    say('錯誤:'+msg)
    sys.exit(1)


def git(*args):
    return subprocess.run(['git','-c','core.quotepath=off']+list(args),cwd=PROJECT,
                          capture_output=True,text=True,encoding='utf-8',errors='replace')


def must(*args):
    r=git(*args)
    if r.returncode!=0:
        die(f'git {" ".join(args)} 失敗\n'+(r.stderr or r.stdout).strip())
    return r


def ask(question,default=''):
    try:
        return input(question).strip() or default
    except EOFError:
        return default


def same_repo(a,b):
    norm=lambda u:u.strip().lower().removesuffix('.git').rstrip('/')
    return norm(a)==norm(b)


def ensure_repo():
    if not os.path.isdir(os.path.join(PROJECT,'.git')):
        say('這個資料夾還沒有接上 GitHub,正在設定(不會動到你的檔案)...')
        must('init','-b',BRANCH)
        must('remote','add','origin',REPO_URL)
        must('fetch','origin')
        must('reset','origin/'+BRANCH)
        say('設定完成')
        return
    r=git('remote','get-url','origin')
    if r.returncode!=0:
        must('remote','add','origin',REPO_URL)
    elif not same_repo(r.stdout,REPO_URL):
        die(f'這個資料夾接的是別的 GitHub 專案:\n  {r.stdout.strip()}\n為了安全不推送。')
    if git('rev-parse','--abbrev-ref','HEAD').stdout.strip()!=BRANCH:
        die(f'目前不在 {BRANCH} 分支,請先切回 {BRANCH}')


def ensure_identity(auto):
    for key,label in (('user.name','你的名字'),('user.email','你的 Email')):
        if not git('config',key).stdout.strip():
            if auto:
                die(f'還沒設定 git 的{label},請用不加 --yes 的方式執行一次')
            value=ask(f'[推送更新] 第一次推送,請輸入{label}(只會出現在更新紀錄裡): ')
            if not value:
                die('沒有輸入,已取消')
            must('config',key,value)


def sync_with_remote():
    must('fetch','origin')
    behind=git('rev-list','--count',f'HEAD..origin/{BRANCH}').stdout.strip()
    if behind and behind!='0':
        say(f'GitHub 上有 {behind} 個比這裡更新的版本(可能是另一台電腦推的),先合併進來...')
        r=git('pull','--rebase','--autostash','origin',BRANCH)
        if r.returncode!=0:
            git('rebase','--abort')
            die('自動合併失敗,可能兩台電腦改了同一個檔案。沒有推送任何東西。\n'+(r.stderr or r.stdout).strip())


def forbidden(name):
    base=name.replace('\\','/').split('/')[0]
    return base=='compilor_data.json' or base.startswith('_backup_pc') or base in ('.stop_request','installed_by_galaxy.json','.galaxy_python_installed') or name.lower().endswith('.lnk')


def parse_version(text):
    return tuple(int(x) for x in re.findall(r'\d+',text)) or (0,)


def bump(text):
    parts=text.strip().split('.')
    parts[-1]=str(int(parts[-1])+1)
    return '.'.join(parts)


def main():
    args=[a for a in sys.argv[1:] if a!='--yes']
    auto='--yes' in sys.argv
    if subprocess.run(['git','--version'],capture_output=True).returncode!=0:
        die('這台電腦沒有 git。請先安裝:winget install -e --id Git.Git (裝完重開視窗)')
    ensure_repo()
    ensure_identity(auto)
    sync_with_remote()

    if os.path.exists(os.path.join(PROJECT,'compilor_data.json')) and git('check-ignore','-q','compilor_data.json').returncode!=0:
        die('compilor_data.json (你的個人專案資料) 沒有被 .gitignore 排除,推上去會公開!已取消。')

    changes=[l for l in git('status','--porcelain').stdout.splitlines() if l.strip()]
    if not changes:
        say('沒有任何變更,不需要推送。')
        return
    say(f'有 {len(changes)} 個檔案變更:')
    for line in changes[:30]:
        print('   '+line)
    if len(changes)>30:
        print(f'   ...還有 {len(changes)-30} 個')

    old=''
    if os.path.exists(VERSION_FILE):
        old=open(VERSION_FILE,encoding='utf-8').read().strip()
    committed=git('show','HEAD:VERSION').stdout.strip()
    if old and committed and parse_version(old)<parse_version(committed):
        die(f'這個資料夾的版本 ({old}) 比 GitHub 上的 ({committed}) 還舊。\n'
            '現在推送會用舊檔案蓋掉 GitHub 上較新的內容,已取消。\n'
            '請先雙擊「檢查更新並啟動.bat」更新到最新版,再做修改後推送。')

    message=args[0] if args else ''
    if not auto:
        if ask('[推送更新] 要推送到 GitHub 嗎? (Y/n) ','y').lower() not in ('y','yes'):
            say('已取消')
            return
        if not message:
            message=ask('[推送更新] 這次改了什麼?(直接按 Enter 用「更新」): ','更新')
    message=message or '更新'

    if old and old==committed:
        new=bump(old)
        with open(VERSION_FILE,'w',encoding='utf-8',newline='\n') as f:
            f.write(new+'\n')
        say(f'版本號 {old} → {new}')
    elif old:
        new=old
        say(f'你已經自己改過版本號,維持 {old}')
    else:
        new='1.0.0'
        with open(VERSION_FILE,'w',encoding='utf-8',newline='\n') as f:
            f.write(new+'\n')
        say('沒有 VERSION 檔,已建立 1.0.0')

    must('add','-A')
    bad=[n for n in git('diff','--cached','--name-only').stdout.splitlines() if forbidden(n)]
    if bad:
        git('reset','-q')
        die('這些檔案不該被推上去,已取消:\n  '+'\n  '.join(bad))
    must('commit','-m',f'{message} (v{new})')
    r=git('push','-u','origin',BRANCH)
    if r.returncode!=0:
        die('推送失敗(可能是還沒登入 GitHub,或沒有這個專案的權限):\n'+(r.stderr or r.stdout).strip())
    say(f'完成!已推送版本 {new}')
    say('使用者下次雙擊「檢查更新並啟動.bat」就會自動更新。')
    say(PAGE_URL)


if __name__=='__main__':
    main()
