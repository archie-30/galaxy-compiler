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
# Dev-only files: left out of the zip users download, so a folder set up from that zip
# lacks them. Their absence must never be pushed as a deletion.
DEV_TOOLS=('push_update.py','推送更新至github.bat')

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
            if key=='user.email':
                say('注意:Email 會公開顯示在 GitHub 的更新紀錄上。不想公開的話,')
                say('      可以輸入「你的GitHub帳號@users.noreply.github.com」。')
            value=ask(f'[推送更新] 第一次推送,請輸入{label}: ')
            if not value:
                die('沒有輸入,已取消')
            must('config',key,value)


def count(rev_range):
    out=git('rev-list','--count',rev_range).stdout.strip()
    return int(out) if out.isdigit() else 0


def unmerged():
    return [l for l in git('diff','--name-only','--diff-filter=U').stdout.splitlines() if l]


def sync_with_remote():
    """Bring in what another computer pushed. On any conflict, put this folder back
    exactly as it was and stop: a half-merged file must never be committed."""
    must('fetch','origin')
    behind=count(f'HEAD..origin/{BRANCH}')
    if not behind:
        return
    say(f'GitHub 上有 {behind} 個比這裡更新的版本(可能是另一台電腦推的),先合併進來...')
    start=must('rev-parse','HEAD').stdout.strip()
    dirty=bool(git('status','--porcelain').stdout.strip())
    if dirty:
        must('stash','push','--include-untracked','-m','push_update: local changes')
    r=git('rebase',f'origin/{BRANCH}')
    if r.returncode!=0:
        git('rebase','--abort')
        if dirty:
            git('stash','pop')
        die('GitHub 上的新內容,和這台電腦之前沒推送成功的版本改到同一個地方,無法自動合併。\n'
            '這次沒有推送,你的檔案都維持原樣。')
    if dirty:
        r=git('stash','pop')
        if r.returncode!=0 or unmerged():
            files=unmerged()
            # Undo the half-applied merge and restore the edits onto the commit they came from.
            # The stash held every untracked file, so 'clean' only removes what the failed pop
            # left behind (ignored files such as compilor_data.json are never touched).
            git('reset','--hard',start)
            git('clean','-fd')
            if git('stash','pop').returncode!=0:
                die('合併失敗,而且還原時出了問題。你的修改安全地保存在 git stash 裡,\n'
                    '請不要再按推送,把這段訊息給 Claude 處理。')
            die('另一台電腦也改了同樣的檔案,無法自動合併:\n  '+'\n  '.join(files or ['(不明)'])+
                '\n這次沒有推送,你的修改都還在。請先把兩邊的修改整合好再推送(可以請 Claude 幫忙)。')


def restore_dev_tools():
    for name in DEV_TOOLS:
        if not os.path.exists(os.path.join(PROJECT,name)) and git('cat-file','-e',f'HEAD:{name}').returncode==0:
            must('checkout','HEAD','--',name)
            say(f'這個資料夾沒有 {name},已從 GitHub 補回來')


def stale_leftovers():
    """Untracked files that GitHub once had and deleted (e.g. stop_compiler.bat left behind
    by auto-update, which never deletes files): pushing them would bring them back."""
    untracked=git('ls-files','--others','--exclude-standard').stdout.splitlines()
    if not untracked:
        return []
    deleted=set(git('log','--diff-filter=D','--name-only','--format=','HEAD').stdout.splitlines())
    return [f for f in untracked if f in deleted]


def push_commits():
    r=git('push','-u','origin',BRANCH)
    if r.returncode!=0:
        die('推送失敗(可能是還沒登入 GitHub,或沒有這個專案的權限)。修改已存在這台電腦,\n'
            '下次按推送會再試一次:\n'+(r.stderr or r.stdout).strip())


def forbidden(name):
    base=name.replace('\\','/').split('/')[0]
    return base=='compilor_data.json' or base.startswith('_backup_pc') or base in ('.stop_request','installed_by_galaxy.json','.galaxy_python_installed','.galaxy_files','.galaxy_files.tmp') or name.lower().endswith('.lnk')


def parse_version(text):
    return tuple(int(x) for x in re.findall(r'\d+',text)) or (0,)


def bump(text):
    parts=text.strip().split('.')
    if not parts[-1].isdigit():
        die(f'看不懂 VERSION 的內容「{text.strip()}」,最後一段要是數字 (例如 1.0.5)')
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

    restore_dev_tools()
    stale=stale_leftovers()
    if stale:
        say('這些是舊版留下的檔案(GitHub 上已經刪除),不會推送:')
        for f in stale:
            print('   '+f)
    changes=[l for l in git('status','--porcelain').stdout.splitlines()
             if l.strip() and l[3:].strip('"') not in stale]
    if not changes:
        pending=count(f'origin/{BRANCH}..HEAD')
        if pending:
            say(f'有 {pending} 個之前沒推送成功的版本,現在推送...')
            push_commits()
            say('完成!')
            say(PAGE_URL)
        else:
            say('沒有任何變更,已經和 GitHub 同步。')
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
    if stale:
        must('reset','-q','--',*stale)
    bad=[n for n in git('diff','--cached','--name-only').stdout.splitlines() if forbidden(n)]
    if bad:
        git('reset','-q')
        die('這些檔案不該被推上去,已取消:\n  '+'\n  '.join(bad))
    markers=[l for l in git('diff','--cached','-U0').stdout.splitlines()
             if l.startswith(('+<<<<<<< ','+>>>>>>> '))]
    if unmerged() or markers:
        git('reset','-q')
        die('有檔案裡還留著合併衝突的標記 (<<<<<<< / >>>>>>>),已取消,沒有推送。')
    must('commit','-m',f'{message} (v{new})')
    push_commits()
    say(f'完成!已推送版本 {new}')
    say('使用者下次雙擊「檢查更新並啟動.bat」就會自動更新。')
    say(PAGE_URL)


if __name__=='__main__':
    main()
