"""시험용 가짜 ssh. 사용자 이름에 따라 다르게 군다. 진짜 네트워크는 쓰지 않는다.

DOTCAT_BASH가 있으면 tmux@... 는 받은 명령을 그 bash에서 정말로 돌린다 (진짜 tmux 시험용).
"""
import json
import os
import subprocess
import sys
import time

host, command = sys.argv[sys.argv.index("--") + 1:]
kind = host.split("@")[0]


def entry(pid, cwd, **more):
    return dict(pid=pid, cwd=cwd, kind="interactive", startedAt=1, sessionId=f"s{pid}", **more)


if kind == "down":
    print("ssh: connect to host vm port 22: Connection refused", file=sys.stderr)
    sys.exit(255)
if kind == "nokey":
    print("user@vm: Permission denied (publickey).", file=sys.stderr)
    sys.exit(255)
if kind == "hang":
    time.sleep(60)
if kind == "noclaude":
    sys.exit(127)
if kind == "garbage":
    print("Welcome to Ubuntu!")
if kind == "ok":
    print(json.dumps([
        entry(101, "/home/me/work/api", status="waiting", waitingFor="permission prompt"),
        entry(102, "/home/me/lab/api", status="busy"),
        entry(103, "/home/me/blog", status="idle"),
        entry(104, "/home/me/new")]))
if kind == "tmux":
    sys.exit(subprocess.run([os.environ["DOTCAT_BASH"], "-lc", command]).returncode)
