"""시험용 가짜 노드. 이 PC 안에서만 도는 진짜 SSH 서버이고, 사용자 이름에 따라 다르게 군다.

DOTCAT_BASH가 있으면 bash@... 는 받은 명령을 그 bash에서 정말로 돌린다 (진짜 tmux 시험용).
"""
import asyncio
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import remote  # noqa: E402
from remote import asyncssh  # noqa: E402


def entry(pid, cwd, **more):
    return dict(pid=pid, cwd=cwd, kind="interactive", startedAt=1, sessionId=f"s{pid}", **more)


ONE = [entry(201, "/home/me/shop", status="busy")]
MANY = [
    entry(101, "/home/me/work/api", status="waiting", waitingFor="permission prompt"),
    entry(102, "/home/me/lab/api", status="busy"),
    entry(103, "/home/me/blog", status="idle"),
    entry(104, "/home/me/new")]
SAMPLE = """## 보고

| 항목 | 결과 |
| :- | :- |
| 읽기 | **PASS** |
| 아주 긴 한글 이름 | 실패 2건 |

```python
print("안녕")   # 한글 주석
```
끝 🐱"""


def answer(kind, turn):
    """turn번째로 물었을 때의 (세션들, 덧붙일 줄들)."""
    if kind == "ok":
        return MANY, ["no-tmux 102"]
    if kind == "hook":   # 답은 끝났고 뒤에서 서버가 돈다
        return ONE, [f"{'busy' if turn < 2 else 'done-bg'} 17000000{min(turn, 2):02} s201"]
    if kind == "crowd":  # 고양이가 아주 많다
        return [entry(300 + i, f"/home/me/p{i}", status="idle") for i in range(12)], []
    if kind == "long":
        return [entry(401, "/home/me/아주-긴-프로젝트-이름-그리고-더-긴-뒷부분-2026", status="waiting",
                      waitingFor="sandbox request")], []
    return ONE, []


def record(kind, text, **more):
    return json.dumps({"type": kind, "timestamp": "2026-12-28T10:00:00.000Z", "message": dict(
        role=kind, content=[{"type": "text", "text": text}], **more)}, ensure_ascii=False)


async def serve(process):
    kind, command = process.get_extra_info("username"), process.command
    out = process.stdout
    if "while [ -n" not in command:            # 답 읽기나 글 넣기
        if kind == "noanswer":
            await asyncio.sleep(60)
        if ".claude/projects" in command:
            out.write(f"=== dot-cat\n{time.time()}\n\n" + record("user", "물음") + "\n" +
                      record("assistant", SAMPLE, id="m1", stop_reason="end_turn") + "\n=== end\n")
        else:
            await process.stdin.read()
            out.write("OK\n")
        return process.exit(0)
    if kind == "hang":
        await asyncio.sleep(60)
    out.write("Welcome to Ubuntu!\n===\n")
    turn = 0
    async for _ in process.stdin:
        if kind == "slow":
            await asyncio.sleep(6)
        if kind == "cut" and turn == 2:        # 두 번 답하고 끊긴다
            process.get_extra_info("connection").abort()
            return
        if kind == "garbage":
            out.write("아무 말\n--- 0\n===\n")
        elif kind == "noclaude":
            out.write("--- 127\n===\n")
        else:
            entries, notes = answer(kind, turn)
            out.write("\n".join([json.dumps(entries, indent=2), "--- 0", *notes, "===\n"]))
        turn += 1


async def real_bash(process):
    child = await asyncio.create_subprocess_exec(os.environ["DOTCAT_BASH"], "-lc", process.command,
                                                 stdin=-1, stdout=-1, stderr=asyncio.subprocess.DEVNULL)
    out, _ = await child.communicate(await process.stdin.read())
    process.stdout.write(out)
    process.exit(child.returncode)


class Server(asyncssh.SSHServer):
    def connection_made(self, connection):
        self.connection = connection

    def begin_auth(self, username):
        if username == "down":
            self.connection.abort()
        return True

    def public_key_auth_supported(self):
        return True

    def validate_public_key(self, username, key):
        return username != "nokey"


def start():
    """서버를 켜고 remote.py가 그 서버로만 가게 한다."""
    host_key, my_key = (asyncssh.generate_private_key("ssh-ed25519") for _ in range(2))

    async def handle(process):
        if process.get_extra_info("username") == "bash":
            process.channel.set_encoding(None)
            await real_bash(process)
        else:
            await serve(process)

    async def listen():
        return await asyncssh.listen("127.0.0.1", 0, server_factory=Server, server_host_keys=[host_key],
                                     process_factory=handle)
    port = remote.wait(listen(), 10).sockets[0].getsockname()[1]
    public = host_key.export_public_key().decode()
    remote.CONNECT.update(port=port, client_keys=[my_key], config=None, agent_path=None,
                          known_hosts=f"[127.0.0.1]:{port} {public}".encode())
