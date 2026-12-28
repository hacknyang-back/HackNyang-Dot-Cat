"""시험용 가짜 ssh. 사용자 이름에 따라 다르게 군다. 진짜 네트워크는 쓰지 않는다.

DOTCAT_BASH가 있으면 tmux@... 는 받은 명령을 그 bash에서 정말로 돌린다 (진짜 tmux 시험용).
"""
import json
import os
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding="utf-8", newline="\n")
host, command = sys.argv[sys.argv.index("--") + 1:]
kind = host.split("@")[0]
serving = "while read" in command  # 상태를 묻는 접속인가, 글을 넣는 접속인가


def entry(pid, cwd, **more):
    return dict(pid=pid, cwd=cwd, kind="interactive", startedAt=1, sessionId=f"s{pid}", **more)


def serve(answer):
    """진짜 노드의 SERVE처럼 한 줄 받을 때마다 answer(몇 번째)를 답한다."""
    print("Welcome to Ubuntu!\n===", flush=True)
    for turn, _ in enumerate(sys.stdin):
        entries, *more = answer(turn)
        print(json.dumps(entries, indent=2), "--- 0", *more, "===", sep="\n", flush=True)


ONE = [entry(201, "/home/me/shop", status="busy")]
MANY = [
    entry(101, "/home/me/work/api", status="waiting", waitingFor="permission prompt"),
    entry(102, "/home/me/lab/api", status="busy"),
    entry(103, "/home/me/blog", status="idle"),
    entry(104, "/home/me/new")]

if kind == "tmux":
    sys.exit(subprocess.run([os.environ["DOTCAT_BASH"], "-lc", command]).returncode)
elif kind == "down":
    print("ssh: connect to host vm port 22: Connection refused", file=sys.stderr)
    sys.exit(255)
elif kind == "nokey":
    print("user@vm: Permission denied (publickey).", file=sys.stderr)
    sys.exit(255)
elif kind == "hang":
    time.sleep(60)
elif kind == "noclaude" and serving:
    print("===", flush=True)
    for _ in sys.stdin:
        print("--- 127\n===", flush=True)
elif kind == "garbage" and serving:
    print("===\n아무 말\n--- 0\n===", flush=True)
elif kind == "ok" and serving:
    serve(lambda turn: [MANY])
elif kind == "slow" and serving:
    serve(lambda turn: time.sleep(6) or [ONE])
elif kind == "cut" and serving:      # 두 번 답하고 끊긴다
    serve(lambda turn: [ONE] if turn < 2 else sys.exit(255))
elif kind == "hook" and serving:     # 답은 끝났고 뒤에서 서버가 돈다
    serve(lambda turn: [ONE, f"{'busy' if turn < 2 else 'done-bg'} 17000000{min(turn, 2):02} s201"])
elif kind == "noisy" and serving:    # 부를 때마다 경고를 잔뜩 찍는다
    serve(lambda turn: print("warning " * 20000, file=sys.stderr) or [ONE])
elif kind == "crowd" and serving:    # 고양이가 아주 많다
    serve(lambda turn: [[entry(300 + i, f"/home/me/p{i}", status="idle") for i in range(12)]])
