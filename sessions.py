"""Claude Code 세션의 상태를 읽는다.

공식 명령 `claude agents --json --all`을 쓴다. 노드에는 SSH로 같은 명령을 시킨다 (remote.py).
노드에 dot-cat 훅이 있으면 (hooks.py) 턴이 끝난 때도 함께 읽어 더 정확하게 안다.
대화 내용은 여기서 읽지 않는다. AI를 부르지 않으므로 토큰도 쓰지 않는다.
"""
import ctypes
import glob
import json
import os
import shutil
import subprocess
import time
from collections import Counter
from ctypes import wintypes
from dataclasses import dataclass, field, replace

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
TIMEOUT = 15  # 초. 이만큼 기다려도 답이 없으면 "모름"
HOME = os.path.expanduser("~")
LATE = 8      # 초. 일이 시작되고 이 창이 알아채기까지 이보다 오래 걸리지 않는다
HOOK_FILES = ".local/share/dot-cat/state/*.state"  # 집 폴더 아래. 훅이 적는 곳
# 노드에서 claude가 어느 tmux에 있는지 찾는 셸 함수. remote.py, sender.py, realwindow.py가 함께 쓴다.
# newgrp docker 같은 셸에서 켠 claude는 그룹이 달라 우리가 /proc/PID/environ을 읽을 수 없다.
# 그때는 claude의 터미널(ps는 알려 준다)이 어느 tmux 칸인지 내 소켓마다 물어서 찾는다.
TMUX = r'''
# $1 = 프로세스 번호. 환경 변수 TMUX의 소켓을 찍는다 (tmux 밖이면 빈 글). environ을 못 읽으면 실패한다
tmux_env() {
    vars=$(tr '\0' '\n' 2>/dev/null <"/proc/$1/environ") || return 1
    printf '%s\n' "$vars" | sed -n 's/^TMUX=\([^,]*\),.*/\1/p'
}
# $1 = 프로세스 번호, $2 = 칸에서 알고 싶은 것. 그 터미널이 칸인 소켓을 socket에, 답을 found에 적는다
find_pane() {
    format=$2
    set -- $(ps -o tty= -p "$1" </dev/null)
    for socket in /tmp/tmux-"$(id -u)"/*; do
        [ -S "$socket" ] || continue
        found=$(timeout -k 1 5 tmux -S "$socket" list-panes -a -F "#{pane_dead} #{pane_tty} $format" </dev/null 2>/dev/null |
                awk -v tty="/dev/$1" '$1 == 0 && $2 == tty { sub(/^[^ ]+ [^ ]+ /, ""); print; exit }')
        [ -z "$found" ] || return 0
    done
    socket=
    return 1
}
'''

ORDER = ["approval", "waiting", "done", "failed", "stopped", "busy", "running", "unknown", "lost", "idle"]
WAIT = ("waiting", "approval")
LABEL = {"waiting": "답 기다려요!", "done": "응답 종료", "busy": "일하는 중", "unknown": "실행 미확인", "running": "실행 중",
         "lost": "연결 끊김", "stopped": "중단됨", "idle": "쉬는 중", "approval": "승인 대기", "failed": "실패"}
WAITING_FOR = {"permission prompt": "허락을 기다려요", "input needed": "질문에 답해 주세요",
               "sandbox request": "샌드박스 허락을 기다려요", "worker request": "작업자 요청을 기다려요",
               "dialog open": "창이 열려 있어요"}
BEHIND = "뒤에서 명령 도는 중"


@dataclass(frozen=True)
class Session:
    machine: str       # 설정 파일의 컴퓨터 이름
    key: str           # 이 컴퓨터 안에서 세션을 가리키는 이름
    state: str         # ORDER 가운데 하나
    cwd: str = ""
    pid: int = 0       # 0이면 살아 있는 프로세스가 없다
    name: str = ""
    detail: str = ""   # 무엇을 기다리는지, 왜 모르는지
    turn: tuple = ()   # 훅이 적은 (상태, 시각). 훅이 없으면 ()
    block: str = ""    # 글을 넣을 수 없는 까닭 (sender.WHY_NOT의 이름). 없으면 ""
    talk: str = ""     # 세션 번호. /clear를 하면 바뀐다
    provider: str = "claude"
    observed: float = field(default_factory=time.time, compare=False)
    capabilities: tuple = ("read", "send", "terminal")
    history: bool = False
    latest: tuple = ()  # Codex 마지막 턴 ID와 결과

    updated: float = 0  # 기록 최종 갱신 시각. 모르면 자동으로 숨기지 않는다.

    @property
    def engine(self):
        return self.provider.capitalize()


def unconfirmed(s, detail):
    return replace(s, state="unknown", detail=detail, block="read-only", capabilities=())


class Presence:
    """수집기마다 따로 둔다. 성공한 목록에서 두 번 연속 사라질 때만 놓아준다."""

    def __init__(self):
        self.last = {}
        self.missing = set()
        self.departures = 0

    def merge(self, rows, hidden=(), incomplete=False):
        present = {s.key:s for s in rows if not s.history}
        pids = {s.pid for s in present.values() if s.pid}
        talks = {s.talk for s in present.values() if s.talk}
        missing = set()
        for key, old in self.last.items():
            if key in present or old.talk in hidden or old.talk in talks or old.pid in pids:
                continue
            if key in self.missing and not incomplete:
                self.departures += 1
                continue
            present[key] = unconfirmed(old, "목록 누락 · 재확인 중")
            missing.add(key)
        self.missing = missing if not incomplete else self.missing & missing
        self.last = present
        return [*present.values(), *(s for s in rows if s.history and s.key not in present)]


class ProbeError(Exception):
    """상태를 읽지 못했다. state는 "unknown"이나 "lost". setup이면 SSH 열쇠를 등록하면 풀릴 수 있다."""

    def __init__(self, state, detail, setup=False):
        super().__init__(detail)
        self.state, self.detail, self.setup = state, detail, setup


kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.OpenProcess.restype = wintypes.HANDLE
kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(ctypes.c_uint64)] * 4
kernel.CloseHandle.argtypes = [wintypes.HANDLE]


def born(pid):
    """이 PC의 프로세스가 시작한 때. 이미 끝났거나 알 수 없으면 None."""
    times = [ctypes.c_uint64() for _ in range(4)]  # 시작, 끝, 커널, 사용자
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    known = handle and kernel.GetProcessTimes(handle, *times)
    if handle:
        kernel.CloseHandle(handle)
    return times[0].value if known and not times[1].value else None


def ask_here(machine):
    """이 PC의 세션 목록. 읽지 못하면 ProbeError."""
    try:
        done = subprocess.run([shutil.which("claude") or "claude", "agents", "--json", "--all"],
                              stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace",
                              timeout=TIMEOUT, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise ProbeError("unknown", "응답이 없어요")
    except OSError:
        raise ProbeError("unknown", "claude를 찾지 못했어요")
    notes = []
    for path in glob.glob(os.path.join(HOME, HOOK_FILES)):
        try:
            with open(path, encoding="utf-8") as f:
                notes.append(f.read(512))
        except OSError:
            pass  # 막 지워지거나 바뀌는 중이면 다음에 읽는다
    return parse(machine, done.stdout, done.returncode, "".join(notes))


class Here:
    """이 PC. claude agents는 한 번에 CPU 0.2초가 들어서, 세션 파일이 바뀐 때(hint)가 달라졌을 때만 부른다.

    파일 속은 읽지 않는다. 시각은 "언제 다시 물을까"만 정하고 상태는 언제나 claude agents의 답이다.
    힌트가 틀릴 때를 대비해 열 번에 한 번은 그냥 부른다.
    """

    def __init__(self, machine):
        self.machine, self.last, self.found, self.times = machine, None, None, 0

    def ask(self):
        now = self.hint()
        self.times += 1
        if not now or now != self.last or self.times >= 10:
            self.last = None  # 부르다가 실패하면 다음에 꼭 다시 부른다
            self.found = ask_here(self.machine)
            self.last, self.times = now, 0
        return self.found

    @staticmethod
    def hint():
        root = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(HOME, ".claude")
        sessions = os.path.join(root, "sessions")
        paths = glob.glob(os.path.join(sessions, "*.json"))
        alive = [born(int(name)) for name in (os.path.basename(p)[:-5] for p in paths)
                 if name.isascii() and name.isdigit() and len(name) <= 10 and int(name) <= 0xffffffff]
        if os.path.isdir(sessions):
            paths.append(sessions)
        paths += [*glob.glob(os.path.join(root, "jobs/*/state.json")),
                  *glob.glob(os.path.join(HOME, HOOK_FILES))]
        try:
            return [root] + [(p, os.stat(p).st_mtime_ns) for p in paths] + alive
        except OSError:
            return None  # 그 사이에 지워졌다. 물어보면 된다

    def close(self):
        pass


def parse(machine, text, code=0, notes=""):
    """claude agents의 답을 Session 목록으로. notes는 "상태 시각 세션번호"(훅), "no-tmux 프로세스번호", "unchecked 프로세스번호"인 줄들."""
    if code == 127:
        raise ProbeError("unknown", "claude를 찾지 못했어요")
    if code != 0:
        raise ProbeError("unknown", "claude agents 명령이 실패했어요")
    turns, blocked = {}, {}
    for words in map(str.split, notes.splitlines()):
        if len(words) == 3:
            turns[words[2]] = (words[0], words[1])
        elif len(words) == 2 and words[0] in ("no-tmux", "unchecked"):
            blocked[words[1]] = words[0]
    try:
        if len(text) > 4_000_000:
            raise ValueError
        rows = json.loads(text)
        if not isinstance(rows, list) or len(rows) > 256:
            raise ValueError
        found = {}
        invalid = 0
        for entry in rows:
            try:
                s = _session(machine, entry, turns, blocked)
            except (ValueError, TypeError, AttributeError):
                invalid += 1
                continue
            # --all에서 같은 대화가 작업과 대화형 창 양쪽에 있어도 한 번만 보인다.
            key = s.talk or s.key
            old = found.get(key)
            if not old or old == s:
                found[key] = s
            elif (s.pid and s.pid == old.pid and s.state == old.state and s.cwd == old.cwd
                  and {old.block, s.block} == {"background", ""}):
                if not s.block:
                    found[key] = s
            else:
                found[key] = unconfirmed(old, "같은 대화 ID 중복")
        if invalid and not found:
            raise ValueError
        return ClaudeRows(found.values(), invalid)
    except (ValueError, TypeError, AttributeError, RecursionError):
        raise ProbeError("unknown", "알 수 없는 답이 왔어요")


class ClaudeRows(list):
    def __init__(self, rows, invalid):
        super().__init__(rows)
        self.invalid = invalid


def _session(machine, entry, turns, blocked):
    def get(name, kind, empty):
        value = entry.get(name)
        if value is None:
            return empty
        if type(value) is not kind:
            raise TypeError(name)  # 모르는 모양이면 짐작하지 않는다
        return value

    background = {"working": "busy", "blocked": "waiting", "done": "idle", "failed": "failed", "stopped": "stopped"}
    status, state = get("status", str, ""), get("state", str, "")
    if status == "waiting" or state == "blocked":
        now = "waiting"
    elif state:  # 백그라운드 세션은 state가 더 정확하다 (작업 사이에 잠깐 쉬어도 working)
        now = background.get(state, "unknown")
    else:
        now = status if status in ("busy", "idle") else "unknown"
    why, pid, talk, short_id = get("waitingFor", str, ""), get("pid", int, 0), get("sessionId", str, ""), get("id", str, "")
    if not 0 <= pid <= 0xffffffff:
        raise ValueError
    detail = WAITING_FOR.get(why, why) if now == "waiting" else ""
    if now == "waiting" and why in ("permission prompt", "sandbox request"):
        now = "approval"
    if now == "unknown" and (status or state):
        detail = f"모르는 상태: {(state or status)[:20]}"
    block = "background" if short_id else blocked.get(str(pid), "")
    return Session(machine=machine, state=now, cwd=get("cwd", str, ""), pid=pid, name=get("name", str, ""),
                   key=f"claude:{short_id or pid}:{entry.get('startedAt')}:{talk}",
                   detail=detail, turn=turns.get(talk, ()), talk=talk,
                   block=block, capabilities=("read",) if block or not talk or not pid else ("read", "send", "terminal"))


class Tracker:
    """컴퓨터 한 대의 앞뒤 상태를 견준다. "다 했어요"와 알림은 여기서만 정한다."""

    def __init__(self, machine):
        self.machine = machine
        self.cats = {}           # key -> 화면에 보일 Session
        self.turns = {}          # key -> 훅이 마지막으로 적은 (상태, 시각)
        self.unhooked = False    # 우리가 이 컴퓨터의 훅을 뺐다. 기록이 없는 세션은 훅이 없는 세션으로 본다
        self.done = set()        # 일이 끝난 것을 봤고, 사용자가 아직 누르지 않은 key
        self.notified = {}       # key -> 이미 알린 (상태, 까닭)
        self.began = {}          # key -> 이번 일을 시작한 것을 본 때(이 PC의 시계). 옛 답을 가려낼 때 쓴다
        self.worked = Counter()  # key -> 일하기 시작한 것을 본 횟수. 보낸 글로 일을 시작했는지 볼 때 쓴다

    def rename(self, machine):
        """이름만 바뀐다. 알던 상태와 아직 못 본 "다 했어요"는 그대로다."""
        self.machine = machine
        self.cats = {k: replace(s, machine=machine) for k, s in self.cats.items()}

    def update(self, sessions, provider=None):
        """새로 읽은 목록을 받는다. 지금 알려야 할 세션들을 돌려준다."""
        before = self.cats
        self.cats = {k: s for k, s in before.items() if provider and s.provider != provider}
        for s in sessions:
            old = before.get(s.key)
            if s.provider == "codex":
                self.cats[s.key] = self._codex(s, old)
                continue
            if s.pid == 0 and s.state in ("idle", "stopped", "failed") and (old is None or old.state == "idle"):
                continue  # 예전에 끝난 백그라운드 세션은 보여 주지 않는다
            if self.unhooked and not s.turn:
                self.turns.pop(s.key, None)
            s = self._with_hook(s, old) if s.turn or s.key in self.turns else self._without_hook(s, old)
            if s.state == "idle" and s.key in self.done:
                failed = s.turn[:1] == ("failed",)
                s = replace(s, state="failed", detail="오류로 끝났어요") if failed else replace(s, state="done")
            self.cats[s.key] = s
        self.done &= self.cats.keys()
        for memory in self.turns, self.notified, self.worked, self.began:
            for key in memory.keys() - self.cats.keys():
                del memory[key]
        return [s for s in self.cats.values() if (not provider or s.provider == provider) and self._is_news(s)]

    def _codex(self, s, old):
        # idle만으로 완료를 추측하지 않는다. 별도 턴 결과가 있어야 한다.
        working = ("busy", *WAIT)
        if s.state in working and (not old or old.state not in working):
            self._works(s.key)
        if s.state in working and old and old.latest:
            s = replace(s, latest=old.latest)
        if s.state == "running":
            # 긴 턴 도중 색인을 잠깐 읽지 못해도 비교 기준까지 지우지 않는다.
            # 이전 결과를 현재 완료로 표시하지 않고, 같은 창의 다음 확인에만 쓴다.
            if (not s.latest and old and old.block == "writer" and old.cwd == s.cwd and old.latest):
                self.done.discard(s.key)
                return replace(s, latest=old.latest)
            if (old and old.latest and s.latest and old.latest != s.latest
                    and s.latest[1] == "completed" and not old.history and old.cwd == s.cwd):
                self.done.add(s.key)
            if s.latest and s.latest[1] == "completed" and s.key in self.done:
                return replace(s, state="done")
            self.done.discard(s.key)
            return s
        if s.state == "idle" and s.latest and s.latest[1] == "completed":
            if old and not old.history and old.latest != s.latest and (old.state in working or old.latest):
                self.done.add(s.key)
                if old.state not in working:
                    self._works(s.key)
            if s.key in self.done:
                return replace(s, state="done")
        elif s.state not in ("lost", "unknown"):
            self.done.discard(s.key)
        if not old and s.state in ("failed", "stopped"):
            self.notified[s.key] = s.state, s.latest
        return s

    def _without_hook(self, s, old):
        # 바로 앞에서 일하는 것을 봤고 지금 쉬는 것을 봤다. 이때만 "다 했어요".
        # 일하다가 연결이 끊겼으면 old.state가 lost/unknown이라 여기 걸리지 않는다.
        working = ("busy", *WAIT)
        if s.state in working and not (old and old.state in working):
            self._works(s.key)
        if s.state != "idle":
            self.done.discard(s.key)
        elif old and old.state == "busy" and old.talk == s.talk:
            self.done.add(s.key)
        return s

    def _with_hook(self, s, old):
        """훅은 턴이 끝난 때를 정확히 안다. 허락 기다림은 여전히 공식 상태가 정한다."""
        previous = self.turns.get(s.key)
        if previous and s.turn and previous[1].isdecimal() and s.turn[1].isdecimal():
            if int(previous[1]) > int(s.turn[1]) and old and old.talk == s.talk:
                s = replace(s, turn=previous)
        new = bool(s.turn) and s.turn != previous
        self.turns[s.key] = s.turn
        turn = s.turn[0] if s.turn else ""
        if old and old.talk != s.talk:  # /clear나 /resume로 다른 대화가 됐다. 그 대화의 옛 기록은 소식이 아니다
            self.done.discard(s.key)
            if s.state == "busy":
                self._works(s.key)
        elif new and old:  # 처음 본 세션의 옛 기록은 소식이 아니다
            if old.state != "busy" or turn == "busy":
                self._works(s.key)
            if turn in ("done", "done-bg", "failed"):
                self.done.add(s.key)
            else:
                self.done.discard(s.key)
        if s.state in WAIT:
            return s
        if s.state == "busy" and turn in ("done-bg", "idle"):
            return replace(s, state="idle", detail=BEHIND)
        # "done"인데 busy면 아직 모른다. 다른 Stop 훅이 Claude를 더 일하게 했을 수 있어 정말 쉴 때까지 기다린다.
        if turn in ("busy", ""):
            self.done.discard(s.key)
        return s

    def _works(self, key):
        self.worked[key] += 1
        self.began[key] = time.time() - LATE

    def _is_news(self, s):
        if s.state in ("unknown", "lost"):
            return False
        if s.state not in (*WAIT, "done", "stopped", "failed"):
            self.notified.pop(s.key, None)
            return False
        reason = s.state, s.detail if s.state in WAIT else s.latest or s.turn
        if self.notified.get(s.key) == reason:
            return False
        self.notified[s.key] = reason
        return True

    def fail(self, error, provider=None):
        """읽지 못했다. 알던 고양이는 모두 모름/연결 끊김이 된다."""
        cats = self.cats or {"": Session(self.machine, "", error.state, provider=provider or "claude")}
        self.cats = {k: replace(s, state=error.state, detail=error.detail)
                     if not provider or s.provider == provider else s for k, s in cats.items()}

    def seen(self, key):
        """사용자가 "다 했어요"나 "멈췄어요"를 눌러서 봤다."""
        self.done.discard(key)
        if key in self.cats and (self.cats[key].state == "done" or
                                 self.cats[key].state in ("stopped", "failed") and self.cats[key].provider == "claude"):
            s = self.cats[key]
            self.cats[key] = replace(s, state="running" if s.block == "writer" else "idle")


def counts(rows):
    confirmed = unknown = history = 0
    for s in rows:
        if not s.key:
            continue
        if s.history:
            history += 1
        elif s.state in ("lost", "unknown"):
            unknown += 1
        elif s.provider == "claude" and not s.pid and s.state in ("idle", "done", "stopped", "failed"):
            continue
        else:
            confirmed += 1
    return confirmed, unknown, history


def folder_names(sessions):
    """이름표에 쓸 폴더 이름. 겹치면 윗폴더를 붙이고, 같은 폴더면 번호를 붙인다."""
    groups, names = {}, {}
    for s in sessions:
        names[s.machine, s.key] = ""  # 받은 순서를 그대로 유지한다.
        path = tuple(p for p in s.cwd.replace("\\", "/").split("/") if p)
        groups.setdefault(s.machine, {}).setdefault(path[::-1], []).append(s.key)
    for machine, folders in groups.items():
        # 뒤에서부터 정렬하면 같은 끝부분을 가진 폴더는 서로 이웃한다.
        paths = sorted(folders)
        for i, path in enumerate(paths):
            depth = 1
            for other in paths[max(0, i-1):i+2]:
                if other is path:
                    continue
                for n, (left, right) in enumerate(zip(path, other), 2):
                    if left != right:
                        break
                    depth = max(depth, n)
            name = "/".join(reversed(path[:depth]))
            twins = folders[path]
            for number, key in enumerate(sorted(twins), 1):
                names[machine, key] = f"{name} #{number}" if name and len(twins) > 1 else name
    return names


def in_order(sessions):
    return sorted(sessions, key=lambda s: (ORDER.index(s.state), s.machine, s.cwd, s.key))
