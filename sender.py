"""세션에 프롬프트를 넣는다. 리눅스는 tmux로 (아래 SCRIPT), 이 PC는 콘솔로 (win_send.py).

글은 표준 입력 -> tmux 버퍼 -> 붙여 넣기로만 간다. 셸 명령줄에는 절대 들어가지 않는다.
보내기 바로 앞에 VM 안에서 다시 확인하고, 하나라도 어긋나면 아무것도 넣지 않는다.
"""
import subprocess
import re
import unicodedata

import helper
import sessions

# $1 = claude의 프로세스 번호, $2 = 글의 바이트 수. 마지막에 "OK"나 "NO 까닭"을 찍는다.
SCRIPT = sessions.TMUX + r'''
PATH="$HOME/.local/bin:$HOME/.npm-global/bin:/usr/local/bin:$PATH"
pid=$1 size=$2 expected=$3 socket=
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
    [ -n "$expected" ] && [ "$#" = 2 ] && [ "$2" = "$expected" ] || return 1
    [ "$1" = idle ] && return 0
    # busy라도 훅이 "답은 끝났고 뒤에서 명령만 돈다"고 적었으면 받을 수 있다.
    [ "$1" = busy ] && [ -n "$2" ] && case "$(cat "$HOME/.local/share/dot-cat/state/$2.state" 2>/dev/null)" in
        done-bg*|idle*) return 0 ;;
    esac
    return 1
}

# 키보드를 claude 혼자 잡고 있는가? 아니면 까닭을 reason에 적는다.
alone() {
    set -- $(ps -o tty= -o stat= -p "$pid" </dev/null)
    tty=$1 reason=not-foreground
    case "$2" in *+*) ;; *) return 1 ;; esac   # Ctrl+Z로 멈춰 있으면 글이 셸로 들어간다
    # Ctrl+G로 연 편집기처럼 키보드를 함께 잡은 다른 프로그램이 있으면 글이 그리로 간다.
    # 그룹이 다르면 그 프로그램의 표준 입력(fd/0)을 읽을 수 없다. claude의 MCP 서버도 같은 무리에 있어서
    # "못 읽으면 모두 거부"로 하면 평소에도 못 넣는다. 그래서 MCP 서버를 흔히 돌리는 실행기만 지나가게 하고,
    # 나머지(vim, nano 따위)는 넣지 않는다. claude가 편집기에 건넨 파일이 보이면 편집기다.
    reason=$(ps -t "$tty" -o pid= -o stat= -o comm= </dev/null | while read -r other stat name; do
        case "$stat" in Z*) continue ;; *+*) ;; *) continue ;; esac
        [ "$other" != "$pid" ] || continue
        if keys=$(readlink "/proc/$other/fd/0"); then
            [ "$keys" != "/dev/$tty" ] || echo editor
        elif readlink "/proc/$other/cwd" >/dev/null; then
            :   # 들여다볼 수 있는데 fd/0이 없다: 닫았거나 막 끝나는 중이다. 키보드를 쥔 것이 아니다
        elif grep -qa claude-prompt- "/proc/$other/cmdline" 2>/dev/null; then
            echo editor
        else
            case "$(ps -o stat= -p "$other" </dev/null)" in ""|Z*) continue ;; esac   # 그새 끝났다
            case "$name" in
                node*|npm*|npx*|MainThread|python*|uv|uvx|bun|deno|docker*|claude|sh|bash|dash) ;;
                sudo|su|sg|newgrp|doas) ;;   # 다른 사용자로 claude를 띄우고 기다리는 것
                *) echo unchecked ;;
            esac
        fi
    done | sort | head -n 1)
    [ -z "$reason" ]
}

# 1. claude가 터미널 맨 앞에 있는가?
alone || no "$reason"

# 2. 그 터미널이 정말 tmux의 칸인가?
if socket=$(tmux_env "$pid"); then
    [ -n "$socket" ] || no no-tmux
    set -- $(tmux -S "$socket" list-panes -a -F '#{pane_tty} #{pane_id} #{pane_in_mode} #{pane_synchronized}' </dev/null |
             awk -v tty="/dev/$tty" '$1 == tty { print $2, $3, $4; exit }')
    [ -n "$1" ] || no no-tmux
else   # 그룹이 달라 environ을 못 읽는다. 내 tmux의 칸 가운데서 찾고, 없으면 밖인지 모른다
    find_pane "$pid" '#{pane_id} #{pane_in_mode} #{pane_synchronized}' || no unchecked
    set -- $found
fi
pane=$1
[ "$2" = 0 ] || no scrolling
[ "$3" = 0 ] || no synchronized   # 켜져 있으면 Enter가 옆 칸에도 눌린다

# 3. 표준 입력 -> 버퍼 -> 붙여 넣기(-p: 여러 줄도 한 덩어리로, -d: 버퍼는 지운다)
tmux -S "$socket" load-buffer -b "$buffer" - || no paste-failed
# 오는 길에 접속이 끊겨 앞부분만 왔으면 버린다.
[ "$(tmux -S "$socket" save-buffer -b "$buffer" - </dev/null | wc -c)" -eq "$size" ] || no cut-off
ready || no not-idle              # 물어본 때와 넣는 때 사이가 짧도록 바로 앞에서 본다
alone || no "$reason"             # ready가 오래 걸리는 동안 Ctrl+Z나 Ctrl+G를 눌렀을 수 있다
# 새 tmux는 붙이면서 글자를 바꾸다 한글을 깨뜨린다. -S가 그것을 끈다. 옛 tmux는 -S를 모르므로 빼고 다시 부른다.
tmux -S "$socket" paste-buffer -S -p -d -b "$buffer" -t "$pane" </dev/null 2>/dev/null ||
    tmux -S "$socket" paste-buffer -p -d -b "$buffer" -t "$pane" </dev/null || no paste-failed
sleep 0.5
ready && alone || no not-pressed

# 4. Enter가 아니라 Ctrl+X Enter로 보낸다. Claude Code의 글 칸에서는 "보내기"지만 허락 창에서는 아무 일도 하지 않는다.
#    그래서 바로 이 순간에 허락 창이 떠도 "허락"이 눌리지 않는다. (chat:queueSubmit, 2.1.247부터)
tmux -S "$socket" send-keys -t "$pane" C-x Enter </dev/null || no not-pressed
echo OK
'''

# 이름: (고양이 아래에 보일 짧은 까닭, 어떻게 하면 되는지)
WHY_NOT = {
    "overload": ("다른 요청 처리 중", "잠시 후 다시 시도하세요."),
    "history": ("기록만 있어요", "공유 서버에서 실행을 확인하지 못했어요. 독립 실행은 전송할 수 없어요. [노드] → [고치기]에서 연결을 확인하세요."),
    "writer": ("원래 창에서", "쓰기 잠금과 대화 색인만 확인했어요. 승인·응답 대기와 입력 대상은 원래 창에서 확인하세요."),
    "version": ("조회만 가능", "공유 서버 0.180.0에서만 예약을 검증했어요."),
    "read-only": ("조회만 가능", "지원하는 대화인지 확인하지 못했어요."),
    "approval": ("승인 대기 중", "승인이나 거절은 원래 CLI에서 해 주세요."),
    "target": ("대상 재확인 실패", "대화 ID, 작업 폴더 또는 현재 상태를 확인하세요."),
    "size": ("입력 크기 또는 형식", "공백뿐인 글, NUL, UTF-8 512,000바이트 초과는 지원하지 않아요."),
    "pending": ("이전 전송 확인 중", "중복 방지를 위해 이전 작업 시작을 확인할 때까지 기다려요."),
    "uncertain": ("등록 여부 미확인", "중복될 수 있어 다시 보내지 않아요. 원래 CLI에서 대기열과 대화를 확인하세요."),
    "rejected": ("서버가 거절했어요", "원래 CLI에서 대기열과 상태를 확인하세요."),
    # 누르기 전에 알 수 있는 것
    "waiting": ("답을 기다려요", "원래 CLI에서 답한 뒤에 넣을 수 있어요."),
    "busy": ("일하는 중이에요", "끝나면 넣을 수 있어요."),
    "unknown": ("상태를 몰라요", "상태가 다시 보이면 넣을 수 있어요."),
    "lost": ("연결이 끊겼어요", "다시 이어지면 넣을 수 있어요."),
    "ended": ("끝난 세션이에요", "새 세션을 켜세요."),
    "no-tmux": ("tmux 밖이에요", "그 창에서 /exit로 끄고 tmux 안에서 claude --continue로 다시 켜면 넣을 수 있어요."),
    "background": ("창 없는 세션이에요", "터미널에서 claude agents로 열어 답하세요."),
    "unchecked": ("확인하지 못했어요", "tmux 안인지, 다른 프로그램이 키보드를 쓰는지 알 수 없어 넣지 않아요. 그 터미널에서 직접 쓰세요."),
    # 보내다가 알게 되는 것
    "not-idle": ("받을 수 없는 때예요", "그 사이에 일을 시작했거나 답을 기다려요. 조금 뒤에 다시 보내세요."),
    "not-foreground": ("claude가 뒤에 있어요", "그 터미널에서 fg를 쳐 claude를 앞으로 가져온 뒤 다시 보내세요."),
    "editor": ("편집기가 열려 있어요", "그 창의 편집기를 닫고 다시 보내세요."),
    "no-console": ("닿을 수 없는 창이에요", "관리자 권한으로 켰거나 콘솔이 아닌 창이에요. 그 창에서 직접 쓰세요."),
    "scrolling": ("스크롤 중이에요", "그 tmux 칸에서 q를 눌러 나온 뒤 다시 보내세요."),
    "synchronized": ("칸이 묶여 있어요", "tmux의 synchronize-panes를 끄고 다시 보내세요."),
    "cut-off": ("글이 잘려 왔어요", "넣지 않았어요. 다시 보내 보세요."),
    "paste-failed": ("붙여 넣지 못했어요", "[진짜 창 열기]로 확인하세요."),
    "not-pressed": ("보내기를 못 눌렀어요", "글은 그 창의 글 칸에 있어요. 거기서 Enter를 누르세요."),
    "no-start": ("시작을 못 봤어요", "들어갔는지 확인하지 못했어요. [진짜 창 열기]로 보고, 대화에도 글 칸에도 없을 때만 다시 보내세요."),
    "no-answer": ("들어갔는지 몰라요", "도중에 끊겼어요. [진짜 창 열기]로 보고, 대화에도 글 칸에도 없을 때만 다시 보내세요."),
}


def why_not(s):
    """이 세션에 지금 글을 넣을 수 없는 까닭의 이름. 넣을 수 있으면 ""."""
    if s and s.provider == "codex":
        if s.history or s.state == "lost":
            return "history" if s.history else s.state
        if s.state in (*sessions.WAIT, "unknown"):
            return s.state
        if s.block or "queue" not in s.capabilities or s.state not in ("idle", "busy", "done", "failed", "stopped"):
            return s.block or "read-only"
        return ""
    if s is not None and s.state in ("lost", "unknown"):
        return s.state
    if s is None or not s.pid:
        return "ended"
    return s.block or ("read-only" if "send" not in s.capabilities else s.state if s.state in WHY_NOT else "")


def clean(text, trim=True):
    """줄바꿈과 탭만 남기고 제어 문자를 지운다. ESC가 남으면 붙여 넣기 묶음을 깨고 나갈 수 있다."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")  # 옛 Tk의 쪼개진 이모지
    safe = "".join(c for c in text if c in "\n\t" or unicodedata.category(c) != "Cc")
    return safe.strip() if trim else safe


def send(node, pid, text, talk):
    """글을 넣고 보내기를 누른다. 성공하면 "", 못 했으면 WHY_NOT의 이름.

    성공은 "눌렀다"는 뜻이다. 정말 일하기 시작했는지는 상태를 보고 안다. node가 None이면 이 PC의 세션이다.
    """
    if not re.fullmatch("[a-zA-Z0-9-]{1,128}", talk or ""):
        return "target"
    data = clean(text, trim=False).encode("utf-8")
    try:
        if node:
            answer = node.run(SCRIPT, str(int(pid)), str(len(data)), talk, data=data)
        else:
            answer = subprocess.run(helper.command("win_send", str(int(pid)), talk), input=data,
                                    capture_output=True, timeout=sessions.TIMEOUT,
                                    creationflags=sessions.NO_WINDOW).stdout.decode("utf-8", "replace")
    except sessions.ProbeError:
        return "lost"  # 접속을 못 했으니 아무것도 들어가지 않았다
    except (TimeoutError, subprocess.TimeoutExpired, OSError):
        return "no-answer"
    words = answer.split()
    if words[-1:] == ["OK"]:
        return ""
    return words[-1] if words[-2:-1] == ["NO"] and words[-1] in WHY_NOT else "no-answer"
