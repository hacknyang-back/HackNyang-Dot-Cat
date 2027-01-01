"""시험용 가짜 노드. 이 PC 안에서만 도는 진짜 SSH 서버이고, 사용자 이름에 따라 다르게 군다.

DOTCAT_BASH가 있으면 bash@... 는 받은 명령을 그 bash에서 정말로 돌린다 (진짜 tmux 시험용).
py@... 는 훅을 넣으라는 말을 이 PC의 python으로 돌린다 (집 폴더는 safe.py의 임시 폴더).
new@... 는 처음 가는 컴퓨터다. 비밀번호(PASSWORD)로 들어와 열쇠를 등록하기 전에는 열쇠로 들어올 수 없다.
"""
import asyncio
import ipaddress
import socket
import json
import os
import shlex
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import remote  # noqa: E402
from remote import asyncssh  # noqa: E402


def entry(pid, cwd, **more):
    return dict(pid=pid, cwd=cwd, kind="interactive", startedAt=1, sessionId=f"s{pid}", **more)


LOOPBACK = str(ipaddress.IPv4Address(socket.INADDR_LOOPBACK))


def address(scenario):
    """시험 서버에서 동작을 고르는 가짜 계정."""
    return f"{scenario}@{LOOPBACK}"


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


PASSWORD = "cat-1234"
registered = set()   # new@... 에 등록된 열쇠들
host_public = ""     # 이 서버의 공개 열쇠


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
    if "codex --version" in command or "claude --version" in command:
        if "claude --version" in command:
            out.write("2.1.358 (Claude Code)\n")
        return process.exit(0)
    if "authorized_keys" in command:           # 열쇠 등록 (register.py)
        registered.add(" ".join(shlex.split(command)[-2:]))
        return process.exit(0)
    if "while request=" not in command and "while [ -n" not in command:            # 답 읽기나 글 넣기
        if kind == "noanswer":
            await asyncio.sleep(60)
        if kind == "py":
            child = await asyncio.create_subprocess_exec(
                sys.executable, "-X", "utf8", "-", *shlex.split(command)[4:], stdin=-1, stdout=-1,
                stderr=asyncio.subprocess.STDOUT, env=dict(os.environ, PATH=os.path.dirname(shutil.which("git"))))
            said, _ = await child.communicate((await process.stdin.read()).encode("utf-8"))
            out.write(said.decode("utf-8") + ("=== no\n" if child.returncode else "=== ok\n"))
            return process.exit(0)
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
        if username == "new":
            return " ".join(key.export_public_key().decode().split()[:2]) in registered
        return username != "nokey"

    def password_auth_supported(self):
        return True

    def validate_password(self, username, password):
        return username == "new" and password == PASSWORD


def start(handler=None, encoding="utf-8"):
    """서버를 켜고 remote.py가 그 서버로만 가게 한다."""
    host_key, my_key = (asyncssh.generate_private_key("ssh-ed25519") for _ in range(2))

    async def handle(process):
        if process.get_extra_info("username") == "bash":
            process.channel.set_encoding(None)
            await real_bash(process)
        else:
            await serve(process)

    async def listen():
        return await asyncssh.listen(LOOPBACK, 0, server_factory=Server, server_host_keys=[host_key],
                                     process_factory=handler or handle, encoding=encoding)
    port = remote.wait(listen(), 10).sockets[0].getsockname()[1]
    global host_public
    public = host_public = host_key.export_public_key().decode().strip()
    remote.CONNECT.update(port=port, client_keys=[my_key], config=None, agent_path=None,
                          known_hosts=f"[{LOOPBACK}]:{port} {public}".encode())


def use_files(home):
    """진짜로 쓸 때처럼 집 폴더의 파일들로 붙게 한다. home은 반드시 임시 폴더 (safe.HOME).

    ssh.exe에게 줄 옵션을 돌려준다. ssh.exe는 집 폴더를 환경 변수에서 읽지 않아 따로 알려 주어야 한다.
    """
    folder = os.path.join(home, ".ssh")
    os.makedirs(folder, exist_ok=True)
    port = remote.CONNECT["port"]
    files = {name: os.path.join(folder, name).replace("\\", "/") for name in ("config", "known_hosts", "id_ed25519")}
    with open(files["config"], "w", encoding="utf-8", newline="\n") as f:
        f.write(f"Host school\n  HostName 127.0.0.1\n  User new\nHost lab-server\n  HostName 127.0.0.1\n  User ok\n"
                f"Host git-server\n  User git\nHost *\n  Port {port}\n  IdentityFile {files['id_ed25519']}\n")
    for name in "port", "client_keys", "config":
        remote.CONNECT.pop(name, None)
    remote.CONNECT["known_hosts"] = files["known_hosts"]
    return ["-F", files["config"], "-o", f"UserKnownHostsFile={files['known_hosts']}", "-o", "GlobalKnownHostsFile=NUL",
            "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none"]
