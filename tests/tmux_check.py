"""진짜 리눅스에서만 돈다 (GitHub Actions의 우분투). node_check.py 다음에 돌린다 (그 sshd와 열쇠를 쓴다).

newgrp docker를 한 셸에서 켠 claude는 그룹이 달라, SSH로 들어온 쪽이 /proc/PID/environ과 fd를 읽지 못한다.
진짜 tmux, 진짜 sshd, 진짜 다른 그룹(sg)으로 "tmux 안/밖 × 같은 그룹/다른 그룹"을 만들고
노드에서 도는 세 글(상태 읽기, 글 넣기, 진짜 창 열기)을 그대로 돌린다. claude만 가짜다.
"""
import ctypes
import glob
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
from unittest import mock

if not os.environ.get("GITHUB_ACTIONS"):
    sys.exit("GitHub Actions에서만 돌립니다.")
ctypes.WinDLL = mock.MagicMock()
ctypes.WINFUNCTYPE = mock.MagicMock()
for name in "tkinter", "tkinter.font", "tkinter.messagebox", "tkinter.filedialog", "asyncssh":
    sys.modules[name] = mock.MagicMock()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import realwindow  # noqa: E402
import remote  # noqa: E402
import sender  # noqa: E402
import sessions  # noqa: E402

HOME = os.path.expanduser("~")
GROUP = "dotcat-other"
WORK = os.path.join(HOME, "tmux-check")
CLAUDE = os.path.join(HOME, ".local/bin/claude")
SSH = "ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new", "localhost"
# 가짜 claude. agents면 살아 있는 가짜 세션의 목록을, session이면 맨 앞에서 키보드를 잡고 받은 글자를 적는다.
FAKE = r'''#!/usr/bin/python3
import glob, json, os, subprocess, sys, tty
home = os.path.expanduser("~")
if sys.argv[1] == "agents":
    found = []
    for path in glob.glob(home + "/.claude/sessions/*.json"):
        if os.path.isdir("/proc/" + os.path.basename(path)[:-5]):
            found.append(json.load(open(path)))
    print(json.dumps(found, indent=2))
    sys.exit()
out, name, extra = sys.argv[2], sys.argv[3], sys.argv[4:]
tty.setraw(0)
# MCP 서버처럼: 같은 무리, 표준 입력은 파이프. npm -> sh -> node 모양
helper = subprocess.Popen(["sh", "-c", "python3 -c 'import time; time.sleep(600)'; :"], stdin=subprocess.PIPE)
with open(home + "/.claude/sessions/%d.json" % os.getpid(), "w") as f:
    json.dump(dict(pid=os.getpid(), sessionId="s-" + name, cwd="/w/" + name, kind="interactive",
                   startedAt=1, status="idle"), f)
with open(out, "wb", buffering=0) as f:
    f.write(b"|")
    if extra == ["closed"]:   # 표준 입력을 닫은 자식. 들여다볼 수 있으면 전처럼 지나간다
        subprocess.Popen(["sleep", "600"], preexec_fn=lambda: os.close(0))
    elif extra:   # Ctrl+G처럼: 편집기가 키보드를 받고, claude는 끝나기를 기다린다
        subprocess.run(extra)
    while True:
        f.write(os.read(0, 1000))
'''


def run(*command, **more):
    done = subprocess.run(command, capture_output=True, text=True, timeout=60, **more)
    assert done.returncode == 0, (command, done.stdout[-2000:], done.stderr[-2000:])
    return done.stdout


class Node:   # remote.Node.run과 같은 일
    def run(self, script, *args, data=b""):
        done = subprocess.run([*SSH, shlex.join(["sh", "-c", script, "dot-cat", *args])], input=data,
                              capture_output=True, timeout=60)
        return done.stdout.decode("utf-8", "replace")


def wait_for(ready, what):
    for _ in range(200):
        if ready():
            return
        time.sleep(0.1)
    raise AssertionError(f"기다려도 안 됨: {what}")


class Cat:
    """가짜 claude 하나. where는 "in"(tmux 안), "out"(tmux 밖), "hidden"(소켓이 다른 곳인 tmux 안)."""

    def __init__(self, name, where, other_group, *editor):
        self.name, self.out = name, os.path.join(WORK, name + ".got")
        command = "exec " + shlex.join([CLAUDE, "session", self.out, name, *editor])
        if where == "out":
            line = shlex.join(["script", "-qec", command, "/dev/null"])
        else:
            server = ["-S", os.path.join(WORK, "hidden.sock")] if where == "hidden" else ["-L", socket(other_group)]
            line = shlex.join(["tmux", *server, "new-session", "-d", "-s", name, command])
        start = ["sg", GROUP, "-c", line] if other_group else ["sh", "-c", line]
        self.process = subprocess.Popen(start, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                        env=dict(os.environ, TERM="xterm"))
        wait_for(lambda: os.path.exists(self.out) and self.pid(), name)

    def pid(self):
        for path in glob.glob(os.path.join(HOME, ".claude/sessions/*.json")):
            try:
                with open(path) as f:
                    entry = json.load(f)
            except (OSError, ValueError):
                continue
            if entry.get("sessionId") == "s-" + self.name:
                return entry["pid"]
        return 0

    def got(self):
        with open(self.out, "rb") as f:
            return f.read()[1:]


def socket(other_group):
    return "dotcat-other" if other_group else "dotcat-same"


def look():
    """상태 읽기를 한 번 시키고 {이름: 글을 넣을 수 없는 까닭}을 돌려준다."""
    said = Node().run(remote.SERVE, data=b"?\n")
    answer = said.split("===\n")[1]
    text, _, rest = answer.rpartition("--- ")
    code, _, notes = rest.partition("\n")
    return {s.talk[2:]: s.block for s in sessions.parse("vm", text, int(code), notes)}


def attach(cat, server):
    """[진짜 창 열기]의 글을 돌려 정말 붙는지 본다. 붙으면 True."""
    screen = subprocess.Popen([*SSH[:-1], "-tt", "localhost",
                               shlex.join(["sh", "-c", realwindow.ATTACH, "dot-cat", str(cat.pid())])],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=dict(os.environ, TERM="xterm"))
    try:
        if server:
            wait_for(lambda: run("tmux", "-L", server, "display-message", "-p", "-t", cat.name,
                                 "#{session_attached}").strip() == "1", "attach " + cat.name)
            return True
        said, _ = screen.communicate(b"\n", timeout=30)
        assert "세션을 찾지 못했어요" in said.decode("utf-8", "replace"), said
        return False
    finally:
        screen.kill()


def main():
    shutil.rmtree(WORK, ignore_errors=True)
    os.makedirs(WORK)
    os.makedirs(os.path.dirname(CLAUDE), exist_ok=True)
    os.makedirs(os.path.join(HOME, ".claude/sessions"), exist_ok=True)
    with open(CLAUDE, "w") as f:
        f.write(FAKE)
    os.chmod(CLAUDE, 0o755)
    if not shutil.which("tmux") or not shutil.which("nano"):
        run("sudo", "apt-get", "install", "-y", "tmux", "nano")
    run("sudo", "groupadd", "-f", GROUP)
    run("sudo", "usermod", "-aG", GROUP, run("id", "-un").strip())

    prompt, notes, python = (os.path.join(WORK, n) for n in ("claude-prompt-1.md", "notes.md", "claude-prompt-2.md"))
    cats = {}
    try:
        for name, where, other, *editor in (
                ("same-in", "in", False),
                ("same-closed", "in", False, "closed"),
                ("same-out", "out", False),
                ("other-in", "in", True),
                ("other-out", "out", True),
                ("other-hidden", "hidden", True),
                ("same-nano", "in", False, "nano", prompt),
                ("other-nano", "in", True, "nano", notes),
                ("other-prompt", "in", True, "nano", prompt + ".2"),
                ("other-python", "in", True, "python3", "-c", "import sys; sys.stdin.buffer.read()", python)):
            cats[name] = Cat(name, where, other, *editor)
        time.sleep(2)   # 편집기가 다 뜨기를

        # 시험이 헛것이 아닌지: 다른 그룹의 것은 SSH로 들어온 쪽이 정말 못 읽어야 한다
        for name, cat in cats.items():
            readable = subprocess.run([*SSH, f"cat /proc/{cat.pid()}/environ >/dev/null"],
                                      capture_output=True).returncode == 0
            assert readable == name.startswith("same"), (name, readable)
        print("다른 그룹은 environ을 못 읽음 PASS")

        blocks = look()
        print("상태 읽기:", blocks)
        for name, block in {"same-in": "", "same-closed": "", "same-out": "no-tmux", "other-in": "", "other-out": "unchecked",
                            "other-hidden": "unchecked", "same-nano": "", "other-nano": "", "other-prompt": "",
                            "other-python": ""}.items():
            assert blocks[name] == block, (name, blocks[name], block)
        print("상태 읽기 PASS")

        failed = []
        for name, why in {"same-in": "", "same-closed": "", "same-out": "no-tmux", "other-in": "", "other-out": "unchecked",
                          "other-hidden": "unchecked", "same-nano": "editor", "other-nano": "unchecked",
                          "other-prompt": "editor", "other-python": "editor"}.items():
            said = sender.send(Node(), cats[name].pid(), "안녕 " + name, "s-" + name)
            time.sleep(0.5)
            got = cats[name].got()
            expect = f"안녕 {name}".encode() if not why else b""
            good = said == why and (expect in got and got.endswith(b"\x18\r") if not why else got == b"")
            print(f"글 넣기 {name}: {said or 'OK'} {got!r}", "" if good else f"<- 기대: {why or 'OK'}")
            if not good:
                failed.append(name)
        assert not failed, failed
        # 어느 가짜 claude도 남의 글을 받지 않았다
        for name, cat in cats.items():
            assert all(f"안녕 {o}".encode() not in cat.got() for o in cats if o != name), (name, cat.got())
        print("글 넣기 PASS")

        assert attach(cats["same-in"], socket(False))
        assert attach(cats["other-in"], socket(True))
        assert not attach(cats["same-out"], None)
        assert not attach(cats["other-out"], None)
        print("진짜 창 열기 PASS")
    finally:
        for server in ["-L", socket(False)], ["-L", socket(True)], ["-S", os.path.join(WORK, "hidden.sock")]:
            subprocess.run(["tmux", *server, "kill-server"], capture_output=True)
        for cat in cats.values():
            if cat.pid():
                try:
                    os.killpg(os.getpgid(cat.pid()), signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
            cat.process.kill()


main()
