"""Claude Code 세션의 상태를 읽는다.

공식 명령 `claude agents --json --all`을 쓴다. 노드에는 SSH 접속 하나를 열어 두고 같은 명령을 시킨다.
노드에 dot-cat 훅이 있으면 (hooks.py) 턴이 끝난 때도 함께 읽어 더 정확하게 안다.
대화 내용은 읽지 않는다. AI를 부르지 않으므로 토큰도 쓰지 않는다.
"""
import glob
import json
import os
import shlex
import shutil
import subprocess
import tempfile
import threading
from collections import Counter
from dataclasses import dataclass, replace

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
TIMEOUT = 15  # 초. 이만큼 기다려도 답이 없으면 "모름"
HOOK_FILES = ".local/share/dot-cat/state/*.state"  # 집 폴더 아래. 훅이 적는 곳

# 비밀번호를 묻지 않고(BatchMode), 처음 보는 컴퓨터는 믿지 않는다(StrictHostKeyChecking).
SSH = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=5",
       "-o", "ServerAliveInterval=4", "-o", "ServerAliveCountMax=2"]
# SSH로 들어가면 로그인 설정을 읽지 않아 claude를 못 찾을 수 있다. 흔한 자리를 더해 준다.
REMOTE_PATH = 'PATH="$HOME/.local/bin:$HOME/.npm-global/bin:/usr/local/bin:$PATH"; '
# 한 줄 받을 때마다 상태 한 벌을 답한다. 이쪽 창이 사라지면 read가 끝나므로 노드에 아무것도 남지 않는다.
SERVE = REMOTE_PATH + """
echo ===
while read -r _; do
    timeout -k 2 10 claude agents --json --all </dev/null
    echo "--- $?"
    cat "$HOME"/""" + HOOK_FILES + """ 2>/dev/null
    echo ===
done"""

ORDER = ["waiting", "done", "stopped", "busy", "unknown", "lost", "idle"]  # 앞에 올수록 먼저 보인다
LABEL = {"waiting": "답 기다려요!", "done": "다 했어요!", "busy": "일하는 중", "unknown": "모름",
         "lost": "연결 끊김", "stopped": "멈췄어요", "idle": "쉬는 중"}
WAITING_FOR = {"permission prompt": "허락을 기다려요", "input needed": "질문에 답해 주세요",
               "sandbox request": "샌드박스 허락을 기다려요", "worker request": "작업자 요청을 기다려요",
               "dialog open": "창이 열려 있어요"}
BEHIND = "뒤에서 명령 도는 중"
UNREACHABLE = "컴퓨터에 닿지 않아요"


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
    return UNREACHABLE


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
    turns = []
    for path in glob.glob(os.path.join(os.path.expanduser("~"), HOOK_FILES)):
        try:
            with open(path, encoding="utf-8") as f:
                turns.append(f.read())
        except OSError:
            pass  # 막 지워지거나 바뀌는 중이면 다음에 읽는다
    return parse(machine, done.stdout, done.returncode, "".join(turns))


class Link:
    """노드 하나와 열어 둔 SSH 접속. 끊기면 다음 ask가 다시 잇는다."""

    def __init__(self, machine, host):
        self.machine, self.host, self.ssh, self.late = machine, host, None, False
        self.why = ""       # ssh가 마지막으로 한 불평
        self.errors = None  # 그것을 받는 임시 파일. 파이프로 받으면 아무도 안 읽는 동안 가득 차 멈춘다

    def ask(self):
        """세션 목록. 읽지 못하면 접속을 닫고 ProbeError."""
        alarm = threading.Timer(TIMEOUT, self._too_late)
        alarm.start()
        try:
            if self.ssh is None:
                self.late = False
                self.errors = tempfile.TemporaryFile()
                self.ssh = subprocess.Popen(remote_command(self.host, SERVE), stdin=subprocess.PIPE,
                                            stdout=subprocess.PIPE, stderr=self.errors, encoding="utf-8",
                                            errors="replace", creationflags=NO_WINDOW)
                self._read()  # 로그인 인사말이 있으면 여기서 버려진다
            self.ssh.stdin.write("\n")
            self.ssh.stdin.flush()
            answer, _, rest = self._read().rpartition("--- ")
            code, _, turns = rest.partition("\n")
            return parse(self.machine, answer, int(code), turns)
        except OSError:
            raise self._failure() if self.ssh else ProbeError("unknown", "ssh를 찾지 못했어요")
        except ValueError:  # 숫자가 와야 할 곳에 다른 것이 왔거나, 닫힌 접속이다
            self.close()
            raise ProbeError("unknown", "알 수 없는 답이 왔어요")
        finally:
            alarm.cancel()

    def _read(self):
        lines = []
        for line in self.ssh.stdout:
            if line == "===\n":
                return "".join(lines)
            lines.append(line)
        raise self._failure()  # 답이 끝나기 전에 접속이 닫혔다

    def _failure(self):
        ssh = self.ssh
        self.close()
        if self.late:
            return ProbeError("unknown", "응답이 없어요")
        if ssh.returncode == 255:  # 255는 ssh 자신이 실패했다는 뜻
            return ProbeError("lost", ssh_problem(self.why))
        return ProbeError("unknown", "노드의 셸이 끝났어요")

    def _too_late(self):
        self.late = True
        self.hang_up()

    def hang_up(self):
        """창이 닫힐 때 화면 스레드가 부른다. 기다리지 않고 끊기만 한다."""
        ssh = self.ssh  # 그 사이에 일꾼 스레드가 비울 수 있다
        if ssh:
            ssh.kill()

    def close(self):
        ssh, self.ssh = self.ssh, None
        if ssh:
            try:
                ssh.stdin.close()  # 노드의 read가 끝난다
            except OSError:
                pass
            try:
                ssh.wait(2)
            except subprocess.TimeoutExpired:
                ssh.kill()
                ssh.wait()
            ssh.stdout.close()
            self.errors.seek(0)
            self.why = self.errors.read().decode("utf-8", "replace")
            self.errors.close()


def parse(machine, text, code=0, turns=""):
    if code == 127:
        raise ProbeError("unknown", "claude를 찾지 못했어요")
    if code != 0:
        raise ProbeError("unknown", "claude agents 명령이 실패했어요")
    ended = {}
    for line in turns.splitlines():  # "상태 시각 세션번호"
        words = line.split()
        if len(words) == 3:
            ended[words[2]] = (words[0], words[1])
    try:
        return [_session(machine, entry, ended.get(entry.get("sessionId"), ())) for entry in json.loads(text)]
    except (ValueError, TypeError, AttributeError):
        raise ProbeError("unknown", "알 수 없는 답이 왔어요")


def _session(machine, entry, turn):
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
                   key=entry.get("id") or f"{pid}:{entry.get('startedAt')}",  # /clear를 해도 바뀌지 않는다
                   detail=WAITING_FOR.get(why, why) if now == "waiting" else "", turn=turn)


class Tracker:
    """컴퓨터 한 대의 앞뒤 상태를 견준다. "다 했어요"와 알림은 여기서만 정한다."""

    def __init__(self, machine):
        self.machine = machine
        self.cats = {}           # key -> 화면에 보일 Session
        self.turns = {}          # key -> 훅이 마지막으로 적은 (상태, 시각)
        self.done = set()        # 일이 끝난 것을 봤고, 사용자가 아직 누르지 않은 key
        self.notified = {}       # key -> 이미 알린 (상태, 까닭)
        self.worked = Counter()  # key -> 일하기 시작한 것을 본 횟수. 보낸 글로 일을 시작했는지 볼 때 쓴다

    def update(self, sessions):
        """새로 읽은 목록을 받는다. 지금 알려야 할 세션들을 돌려준다."""
        before, self.cats = self.cats, {}
        for s in sessions:
            old = before.get(s.key)
            if s.pid == 0 and s.state in ("idle", "stopped") and (old is None or old.state == "idle"):
                continue  # 예전에 끝난 백그라운드 세션은 보여 주지 않는다
            s = self._with_hook(s, old) if s.turn or s.key in self.turns else self._without_hook(s, old)
            if s.state == "idle" and s.key in self.done:
                failed = s.turn[:1] == ("failed",)
                s = replace(s, state="stopped", detail="오류로 끝났어요") if failed else replace(s, state="done")
            self.cats[s.key] = s
        self.cats.pop("", None)  # 읽기 실패를 알리던 고양이
        self.done &= self.cats.keys()
        for memory in self.turns, self.notified, self.worked:
            for key in memory.keys() - self.cats.keys():
                del memory[key]
        return [s for s in self.cats.values() if self._is_news(s)]

    def _without_hook(self, s, old):
        # 바로 앞에서 일하는 것을 봤고 지금 쉬는 것을 봤다. 이때만 "다 했어요".
        # 일하다가 연결이 끊겼으면 old.state가 lost/unknown이라 여기 걸리지 않는다.
        if s.state == "busy" and not (old and old.state == "busy"):
            self.worked[s.key] += 1
        if s.state != "idle":
            self.done.discard(s.key)
        elif old and old.state == "busy":
            self.done.add(s.key)
        return s

    def _with_hook(self, s, old):
        """훅은 턴이 끝난 때를 정확히 안다. 허락 기다림은 여전히 공식 상태가 정한다."""
        new = bool(s.turn) and s.turn != self.turns.get(s.key)
        self.turns[s.key] = s.turn
        turn = s.turn[0] if s.turn else ""
        if new and old:  # 처음 본 세션의 옛 기록은 소식이 아니다
            self.worked[s.key] += 1
            if turn in ("done", "done-bg", "failed"):
                self.done.add(s.key)
            else:
                self.done.discard(s.key)
        if s.state == "waiting":
            return s
        if s.state == "busy" and turn in ("done-bg", "idle"):
            return replace(s, state="idle", detail=BEHIND)
        # "done"인데 busy면 아직 모른다. 다른 Stop 훅이 Claude를 더 일하게 했을 수 있어 정말 쉴 때까지 기다린다.
        if turn in ("busy", ""):
            self.done.discard(s.key)
        return s

    def _is_news(self, s):
        if s.state not in ("waiting", "done", "stopped"):
            self.notified.pop(s.key, None)
            return False
        reason = s.state, s.detail if s.state == "waiting" else s.turn
        if self.notified.get(s.key) == reason:
            return False
        self.notified[s.key] = reason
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
