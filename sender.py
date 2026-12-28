"""세션에 프롬프트를 넣는다. 리눅스는 tmux로 (아래 SCRIPT), 이 PC는 콘솔로 (win_send.py).

글은 표준 입력 -> tmux 버퍼 -> 붙여 넣기로만 간다. 셸 명령줄에는 절대 들어가지 않는다.
보내기 바로 앞에 VM 안에서 다시 확인하고, 하나라도 어긋나면 아무것도 넣지 않는다.
"""
import os
import subprocess
import sys
import unicodedata

import sessions

# $1 = claude의 프로세스 번호, $2 = 글의 바이트 수. 마지막에 "OK"나 "NO 까닭"을 찍는다.
SCRIPT = sessions.REMOTE_PATH + r'''
pid=$1 size=$2 socket=
buffer=dot-cat-$$
no() {
    [ -z "$socket" ] || tmux -S "$socket" delete-buffer -b "$buffer" </dev/null 2>/dev/null   # 글을 남기지 않는다
    echo "NO $1"
    exit 0
}

# 지금 글을 받을 수 있는가? 허락을 묻는 화면이면 붙인 글이 "허락"으로 눌릴 수 있다.
ready() {
    set -- $(timeout -k 2 10 claude agents --json </dev/null | awk -v pid="$pid" '
        /^  [{]/ { mine = status = session = "" }
        $0 ~ "^    \"pid\": " pid ",?$" { mine = 1 }
        /^    "status": "[a-z]+",?$/ { split($0, part, "\""); status = part[4] }
        /^    "sessionId": "[0-9A-Za-z-]+",?$/ { split($0, part, "\""); session = part[4] }
        /^  [}]/ { if (mine) print status, session }')
    [ "$1" = idle ] && return 0
    # busy라도 훅이 "답은 끝났고 뒤에서 명령만 돈다"고 적었으면 받을 수 있다.
    [ "$1" = busy ] && [ -n "$2" ] && case "$(cat "$HOME/.local/share/dot-cat/state/$2.state" 2>/dev/null)" in
        done-bg*|idle*) return 0 ;;
    esac
    return 1
}

# 1. claude가 터미널 맨 앞에 있는가? (Ctrl+Z로 멈춰 있으면 글이 셸로 들어간다)
set -- $(ps -o tty= -o stat= -p "$pid" </dev/null)
tty=$1
case "$2" in *+*) ;; *) no not-foreground ;; esac
# Ctrl+G로 연 편집기처럼 키보드를 함께 잡은 다른 프로그램이 있으면 글이 그리로 간다.
ps -t "$tty" -o pid= -o stat= </dev/null | while read -r other stat; do
    case "$stat" in *+*) [ "$other" = "$pid" ] || readlink "/proc/$other/fd/0" ;; esac
done | grep -qx "/dev/$tty" && no editor

# 2. 그 터미널이 정말 tmux의 칸인가?
socket=$(tr '\0' '\n' <"/proc/$pid/environ" | sed -n 's/^TMUX=\([^,]*\),.*/\1/p')
[ -n "$socket" ] || no no-tmux
set -- $(tmux -S "$socket" list-panes -a -F '#{pane_tty} #{pane_id} #{pane_in_mode} #{pane_synchronized}' </dev/null |
         awk -v tty="/dev/$tty" '$1 == tty { print $2, $3, $4; exit }')
pane=$1
[ -n "$pane" ] || no no-tmux
[ "$2" = 0 ] || no scrolling
[ "$3" = 0 ] || no synchronized   # 켜져 있으면 Enter가 옆 칸에도 눌린다

# 3. 표준 입력 -> 버퍼 -> 붙여 넣기(-p: 여러 줄도 한 덩어리로, -d: 버퍼는 지운다) -> Enter
tmux -S "$socket" load-buffer -b "$buffer" - || no paste-failed
# 오는 길에 접속이 끊겨 앞부분만 왔으면 버린다.
[ "$(tmux -S "$socket" save-buffer -b "$buffer" - </dev/null | wc -c)" -eq "$size" ] || no cut-off
ready || no not-idle              # 물어본 때와 넣는 때 사이가 짧도록 바로 앞에서 본다
# 새 tmux는 붙이면서 글자를 바꾸다 한글을 깨뜨린다. -S가 그것을 끈다. 옛 tmux는 -S를 모르므로 빼고 다시 부른다.
tmux -S "$socket" paste-buffer -S -p -d -b "$buffer" -t "$pane" </dev/null 2>/dev/null ||
    tmux -S "$socket" paste-buffer -p -d -b "$buffer" -t "$pane" </dev/null || no paste-failed
sleep 0.5
ready || no enter-failed          # 그 사이에 허락 창이 떴으면 Enter를 누르지 않는다
tmux -S "$socket" send-keys -t "$pane" Enter </dev/null || no enter-failed
echo OK
'''

WHY_NOT = {
    "not-idle": "지금은 글을 받을 수 없어서 보내지 않았어요. 원래 창에서 답하세요.",
    "not-foreground": "claude가 터미널 맨 앞에 있지 않아서 보내지 않았어요.",
    "editor": "편집기 같은 다른 프로그램이 열려 있어서 보내지 않았어요. 원래 창에서 닫고 다시 보내세요.",
    "no-tmux": "tmux 밖의 세션이라 글을 넣을 수 없어요.",
    "no-console": "콘솔 창이 아니거나 관리자 권한으로 켠 창이라 글을 넣을 수 없어요.",
    "scrolling": "그 tmux 칸이 스크롤 중이라 보내지 않았어요. q를 눌러 나온 뒤 다시 보내세요.",
    "synchronized": "tmux의 칸 동기화(synchronize-panes)가 켜져 있어서 보내지 않았어요.",
    "cut-off": "글이 끝까지 가지 않아 넣지 않았어요. 다시 보내 보세요.",
    "paste-failed": "붙여 넣지 못했어요. 원래 창을 확인하세요.",
    "enter-failed": "글은 붙였지만 Enter는 누르지 않았어요. 원래 창을 확인하세요.",
}


def clean(text):
    """줄바꿈과 탭만 남기고 제어 문자를 지운다. ESC가 남으면 붙여 넣기 묶음을 깨고 나갈 수 있다."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")  # 옛 Tk의 쪼개진 이모지
    return "".join(c for c in text if c in "\n\t" or unicodedata.category(c) != "Cc").strip()


def send(host, pid, text):
    """(넣었는가, 못 넣은 까닭). "넣었다"가 "일하기 시작했다"는 뜻은 아니다.

    host가 None이면 이 PC의 세션이다.
    """
    text = clean(text).encode("utf-8")
    if host:
        command = sessions.remote_command(host, SCRIPT, str(int(pid)), str(len(text)))
    else:
        here = os.path.dirname(os.path.abspath(__file__))
        command = [sys.executable, os.path.join(here, "win_send.py"), str(int(pid))]
    try:
        done = subprocess.run(command, input=text, capture_output=True,
                              timeout=sessions.TIMEOUT, creationflags=sessions.NO_WINDOW)
    except (subprocess.TimeoutExpired, OSError):
        return False, "응답이 없어요. 글이 들어갔는지 모르니 원래 창을 확인하세요."
    if host and done.returncode == 255:
        why = sessions.ssh_problem(done.stderr.decode("utf-8", "replace"))
        if why == sessions.UNREACHABLE:  # 도중에 끊겼을 수도 있다
            why += ". 글이 들어갔는지 모르니 원래 창을 확인하세요."
        return False, why
    answer = done.stdout.decode("utf-8", "replace").split()
    if answer[-1:] == ["OK"]:
        return True, ""
    code = answer[-1] if answer[-2:-1] == ["NO"] else "unknown"
    return False, WHY_NOT.get(code, "보내지 못했어요. 원래 창을 확인하세요.")
