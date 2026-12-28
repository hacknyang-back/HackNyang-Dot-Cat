"""Claude Code 세션의 상태를 읽는다.

공식 명령 `claude agents --json --all`만 쓴다. VM에는 SSH로 같은 명령을 보낸다.
대화 내용은 읽지 않는다. AI를 부르지 않으므로 토큰도 쓰지 않는다.
"""
import json
import os
import shlex
import shutil
import subprocess
from dataclasses import dataclass, replace

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
TIMEOUT = 15  # 초. 이만큼 기다려도 답이 없으면 "모름"

# 비밀번호를 묻지 않고(BatchMode), 처음 보는 컴퓨터는 믿지 않는다(StrictHostKeyChecking).
SSH = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=5",
       "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=2"]
# SSH로 들어가면 로그인 설정을 읽지 않아 claude를 못 찾을 수 있다. 흔한 자리를 더해 준다.
REMOTE_PATH = 'PATH="$HOME/.local/bin:$HOME/.npm-global/bin:/usr/local/bin:$PATH"; '

ORDER = ["waiting", "done", "busy", "unknown", "lost", "stopped", "idle"]  # 앞에 올수록 먼저 보인다
LABEL = {"waiting": "답 기다려요!", "done": "다 했어요!", "busy": "일하는 중", "unknown": "모름",
         "lost": "연결 끊김", "stopped": "멈췄어요", "idle": "쉬는 중"}
WAITING_FOR = {"permission prompt": "허락을 기다려요", "input needed": "질문에 답해 주세요",
               "sandbox request": "샌드박스 허락을 기다려요", "worker request": "작업자 요청을 기다려요",
               "dialog open": "창이 열려 있어요"}


@dataclass(frozen=True)
class Session:
    machine: str       # 설정 파일의 컴퓨터 이름
    key: str           # 이 컴퓨터 안에서 세션을 가리키는 이름
    state: str         # ORDER 가운데 하나
    cwd: str = ""
    pid: int = 0       # 0이면 살아 있는 프로세스가 없다
    name: str = ""
    detail: str = ""   # 무엇을 기다리는지, 왜 모르는지


class ProbeError(Exception):
    """상태를 읽지 못했다. state는 "unknown"이나 "lost"."""

    def __init__(self, state, detail):
        super().__init__(detail)
        self.state, self.detail = state, detail


def remote_command(host, script, *args):
    """SSH로 sh 스크립트 하나를 돌리는 명령. script는 이 프로그램에 적힌 것만 넘긴다."""
    return SSH + ["--", host, " ".join(shlex.quote(a) for a in ["sh", "-c", script, "dot-cat", *args])]


def ssh_problem(stderr):
    """ssh가 실패한 까닭을 짧은 한국어로."""
    if "IDENTIFICATION HAS CHANGED" in stderr:
        return "컴퓨터의 지문이 바뀌었어요. 다른 컴퓨터일 수 있으니 확인하세요"
    if "Host key verification failed" in stderr or "No ED25519 host key is known" in stderr:
        return "처음 보는 컴퓨터예요 (README의 SSH 준비)"
    if "Permission denied" in stderr:
        return "SSH 열쇠가 맞지 않아요 (README의 SSH 준비)"
    return "컴퓨터에 닿지 않아요"


def probe(machine, host=None):
    """컴퓨터 한 대의 세션 목록. 읽지 못하면 ProbeError."""
    if host:
        command = remote_command(host, REMOTE_PATH + "claude agents --json --all")
    else:
        command = [shutil.which("claude") or "claude", "agents", "--json", "--all"]
    try:
        done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8",
                              errors="replace", timeout=TIMEOUT, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise ProbeError("unknown", "응답이 없어요")
    except OSError:
        raise ProbeError("unknown", "ssh를 찾지 못했어요" if host else "claude를 찾지 못했어요")
    if host and done.returncode == 255:  # 255는 ssh 자신이 실패했다는 뜻
        raise ProbeError("lost", ssh_problem(done.stderr))
    if done.returncode == 127:
        raise ProbeError("unknown", "claude를 찾지 못했어요")
    if done.returncode != 0:
        raise ProbeError("unknown", "claude agents 명령이 실패했어요")
    return parse(machine, done.stdout)


def parse(machine, text):
    try:
        return [_session(machine, entry) for entry in json.loads(text)]
    except (ValueError, TypeError, AttributeError):
        raise ProbeError("unknown", "알 수 없는 답이 왔어요")


def _session(machine, entry):
    background = {"working": "busy", "blocked": "waiting", "done": "idle", "failed": "stopped", "stopped": "stopped"}
    status, state = entry.get("status"), entry.get("state")
    if status == "waiting" or state == "blocked":
        now = "waiting"
    elif state is not None:  # 백그라운드 세션은 state가 더 정확하다 (작업 사이에 잠깐 쉬어도 working)
        now = background.get(state, "unknown")
    else:
        now = status if status in ("busy", "idle") else "unknown"
    why = entry.get("waitingFor") or ""
    pid = entry.get("pid") or 0
    return Session(machine=machine, state=now, cwd=entry.get("cwd") or "", pid=pid, name=entry.get("name") or "",
                   key=entry.get("id") or f"{pid}:{entry.get('sessionId')}",
                   detail=WAITING_FOR.get(why, why) if now == "waiting" else "")


class Tracker:
    """컴퓨터 한 대의 앞뒤 상태를 견준다. "다 했어요"와 알림은 여기서만 정한다."""

    def __init__(self, machine):
        self.machine = machine
        self.cats = {}       # key -> 화면에 보일 Session
        self.done = set()    # 일하다가 쉬는 것을 봤고, 사용자가 아직 누르지 않은 key
        self.notified = {}   # key -> 이미 알린 (상태, 까닭)

    def update(self, sessions):
        """새로 읽은 목록을 받는다. 지금 알려야 할 세션들을 돌려준다."""
        before, self.cats = self.cats, {}
        for s in sessions:
            old = before.get(s.key)
            if s.pid == 0 and s.state in ("idle", "stopped") and (old is None or old.state == "idle"):
                continue  # 예전에 끝난 백그라운드 세션은 보여 주지 않는다
            # 바로 앞에서 일하는 것을 봤고 지금 쉬는 것을 봤다. 이때만 "다 했어요".
            # 일하다가 연결이 끊겼으면 old.state가 lost/unknown이라 여기 걸리지 않는다.
            if s.state != "idle":
                self.done.discard(s.key)
            elif old and old.state == "busy":
                self.done.add(s.key)
            if s.key in self.done:
                s = replace(s, state="done")
            self.cats[s.key] = s
        self.cats.pop("", None)  # 읽기 실패를 알리던 고양이
        self.done &= self.cats.keys()
        self.notified = {k: v for k, v in self.notified.items() if k in self.cats}
        return [s for s in self.cats.values() if self._is_news(s)]

    def _is_news(self, s):
        if s.state not in ("waiting", "done"):
            self.notified.pop(s.key, None)
            return False
        if self.notified.get(s.key) == (s.state, s.detail):
            return False
        self.notified[s.key] = s.state, s.detail
        return True

    def fail(self, error):
        """읽지 못했다. 알던 고양이는 모두 모름/연결 끊김이 된다."""
        cats = self.cats or {"": Session(self.machine, "", error.state)}
        self.cats = {k: replace(s, state=error.state, detail=error.detail) for k, s in cats.items()}

    def seen(self, key):
        """사용자가 "다 했어요"나 "멈췄어요"를 눌러서 봤다."""
        self.done.discard(key)
        if key in self.cats and self.cats[key].state in ("done", "stopped"):
            self.cats[key] = replace(self.cats[key], state="idle")


def folder_names(sessions):
    """이름표에 쓸 폴더 이름. 겹치면 윗폴더를 붙이고, 같은 폴더면 번호를 붙인다."""
    parts = {id(s): [p for p in s.cwd.replace("\\", "/").split("/") if p] for s in sessions}
    names = {}
    for s in sessions:
        mine = parts[id(s)]
        others = [parts[id(o)] for o in sessions if o is not s and o.machine == s.machine and parts[id(o)] != mine]
        depth = 1
        while depth < len(mine) and any(o[-depth:] == mine[-depth:] for o in others):
            depth += 1
        name = "/".join(mine[-depth:])
        twins = sorted(o.key for o in sessions if o.machine == s.machine and parts[id(o)] == mine)
        if name and len(twins) > 1:
            name += f" #{twins.index(s.key) + 1}"
        names[s.machine, s.key] = name
    return names


def in_order(sessions):
    return sorted(sessions, key=lambda s: (ORDER.index(s.state), s.machine, s.cwd, s.key))


def load_config(folder):
    """config.json이 없으면 이 PC만 본다."""
    path = os.path.join(folder, "config.json")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)
