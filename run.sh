#!/usr/bin/env bash
cd "$(dirname "$0")" || exit 1
URL="http://localhost:5000"
VENV="$HOME/.compilor_p_venv"

has(){ command -v "$1" >/dev/null 2>&1; }
say(){ printf '\033[1;36m[compilor p]\033[0m %s\n' "$1"; }
fail(){ printf '\033[1;31m[compilor p]\033[0m %s\n' "$1"; exit 1; }
has_javac(){ javac -version >/dev/null 2>&1; }
has_cxx(){ has clang++ || has g++; }

if [ -d /data/data/com.termux ]; then
    OS=termux
elif [ "$(uname -s)" = "Darwin" ]; then
    OS=mac
elif grep -qi microsoft /proc/version 2>/dev/null; then
    OS=wsl
else
    OS=linux
fi

if [ "$OS" = "termux" ]; then
    if ! has python || ! has_cxx || ! has_javac; then
        say "第一次執行:安裝 Python、C++、Java(約需幾分鐘)"
        pkg update -y && pkg install -y python clang openjdk-21 || fail "安裝失敗,請檢查網路後再執行一次"
    fi
    PY=python
elif [ "$OS" = "mac" ]; then
    if ! has brew; then
        fail "請先安裝 Homebrew(https://brew.sh),再執行一次 bash run.sh"
    fi
    if ! has_cxx; then
        say "安裝 C++ 編譯器,請在跳出的視窗按「安裝」,完成後再執行一次 bash run.sh"
        xcode-select --install
        exit 0
    fi
    has python3 || brew install python || fail "Python 安裝失敗"
    if ! has_javac; then
        if [ -d "$(brew --prefix)/opt/openjdk/bin" ]; then
            export PATH="$(brew --prefix)/opt/openjdk/bin:$PATH"
        fi
    fi
    if ! has_javac; then
        say "第一次執行:安裝 Java"
        brew install openjdk || fail "Java 安裝失敗"
        export PATH="$(brew --prefix)/opt/openjdk/bin:$PATH"
    fi
    PY=python3
else
    if ! has python3 || ! has_cxx || ! has_javac || ! python3 -m venv --help >/dev/null 2>&1; then
        has apt-get || fail "找不到 apt-get,請手動安裝 python3、g++、JDK 後再執行"
        say "第一次執行:安裝 Python、C++、Java(需要輸入電腦密碼,約需幾分鐘)"
        sudo apt-get update || fail "更新套件清單失敗,請檢查網路"
        sudo apt-get install -y python3 python3-venv python3-pip g++ || fail "Python / C++ 安裝失敗"
        has_javac || sudo apt-get install -y openjdk-21-jdk-headless || sudo apt-get install -y openjdk-17-jdk-headless || sudo apt-get install -y default-jdk-headless || fail "Java 安裝失敗"
    fi
    PY=python3
fi

if "$PY" -c "import flask,flask_socketio,flask_cors" >/dev/null 2>&1; then
    RUNPY="$PY"
elif [ -x "$VENV/bin/python" ] && "$VENV/bin/python" -c "import flask,flask_socketio,flask_cors" >/dev/null 2>&1; then
    RUNPY="$VENV/bin/python"
elif [ "$OS" = "termux" ]; then
    say "安裝伺服器套件"
    pip install flask flask-socketio flask-cors || fail "套件安裝失敗,請檢查網路"
    RUNPY="$PY"
else
    say "安裝伺服器套件"
    "$PY" -m venv "$VENV" || fail "建立 Python 環境失敗"
    "$VENV/bin/pip" install -q flask flask-socketio flask-cors || fail "套件安裝失敗,請檢查網路"
    RUNPY="$VENV/bin/python"
fi

open_browser(){
    sleep 2
    case "$OS" in
        termux) has termux-open-url && termux-open-url "$URL" ;;
        mac) open "$URL" ;;
        wsl) cmd.exe /c start "" "$URL" >/dev/null 2>&1 || powershell.exe -NoProfile -Command "Start-Process '$URL'" >/dev/null 2>&1 ;;
        *) has xdg-open && xdg-open "$URL" >/dev/null 2>&1 ;;
    esac
}

[ "$OS" = "termux" ] && has termux-wake-lock && termux-wake-lock
say "啟動中,瀏覽器會自動打開 $URL(關閉這個視窗即停止伺服器)"
open_browser &
exec "$RUNPY" server.py
