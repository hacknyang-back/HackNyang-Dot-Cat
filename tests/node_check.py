"""진짜 리눅스에서만 돈다 (GitHub Actions의 우분투). 새로 깐 컴퓨터를 고치므로 쓰던 컴퓨터에서는 돌리지 않는다.

도움말에 적은 노드 명령, 열쇠 등록(register.REMOTE), 훅 넣고 빼기(hooks.RUN)를 진짜 sshd와 sh로 돌려 본다.
"""
import ctypes
import json
import os
import subprocess
import sys
import time
from unittest import mock

if not os.environ.get("GITHUB_ACTIONS"):
    sys.exit("GitHub Actions에서만 돌립니다.")
# 이 프로그램은 Windows용이라 리눅스에는 없는 것을 부른다. 여기서는 글만 꺼내 쓰므로 가짜로 채운다.
ctypes.WinDLL = mock.MagicMock()
ctypes.WINFUNCTYPE = mock.MagicMock()
for name in "tkinter", "tkinter.font", "tkinter.messagebox", "tkinter.filedialog":
    sys.modules[name] = mock.MagicMock()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import helpwindow  # noqa: E402
import hooks  # noqa: E402
import register  # noqa: E402

HOME = os.path.expanduser("~")
SKIP = {  # 여기서 돌리지 않는 것과 그 까닭
    "curl -fsSL https://claude.ai/install.sh | bash": "공식 문서의 설치 명령",
    "claude": "로그인이 있어야 한다", "claude --continue": "로그인이 있어야 한다", "command -v claude": "깔지 않았다",
    "ssh-keygen -R study.example": "이 PC(Windows)의 명령", "ssh-add": "이 PC(Windows)의 명령",
    "Set-Service ssh-agent -StartupType Automatic; Start-Service ssh-agent": "이 PC(Windows)의 명령"}


def sh(*command, **more):
    done = subprocess.run(command, capture_output=True, text=True, timeout=300, **more)
    print("$", " ".join(command)[:150], "->", done.returncode)
    return done


def good(*command, **more):
    done = sh(*command, **more)
    assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]
    return done.stdout


for _, _, steps in helpwindow.PAGES:
    for _, command in steps:
        if not command or command in SKIP:
            continue
        if command.startswith("tmux new"):   # 터미널이 있어야 한다. 두 번째에는 있는 것에 들어간다
            for _ in range(2):
                screen = subprocess.Popen(["script", "-qec", command, "/dev/null"], stdin=subprocess.PIPE,
                                          stdout=subprocess.DEVNULL, env=dict(os.environ, TERM="xterm"))
                time.sleep(2)
                assert screen.poll() is None
                assert good("tmux", "list-sessions", "-F", "#{session_name} #{session_attached}") == "work 1\n"
                screen.stdin.write(b"\x02d")   # Ctrl+B, D: 나오지만 꺼지지 않는다
                screen.stdin.flush()
                screen.wait(10)
                assert good("tmux", "list-sessions", "-F", "#{session_name} #{session_attached}") == "work 0\n"
            continue
        said = good("bash", "-c", command)
        if "is-active" in command:
            assert said.strip() == "active", said
        if "-lf" in command:
            assert "SHA256:" in said and "ED25519" in said, said

# 열쇠 등록: 앞줄에 줄바꿈이 없는 파일에도 붙고, 두 번 해도 한 줄이고, 진짜 sshd가 받아 준다
ssh = os.path.join(HOME, ".ssh")
os.makedirs(ssh, mode=0o700, exist_ok=True)
good("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "dot-cat", "-f", os.path.join(ssh, "id_ed25519"))
kind, body = open(os.path.join(ssh, "id_ed25519.pub")).read().split()[:2]
keys = os.path.join(ssh, "authorized_keys")
with open(keys, "w") as f:
    f.write("# mine")
for _ in range(2):
    good("sh", "-c", register.REMOTE, "dot-cat", kind, body)
assert open(keys).read() == f"# mine\n{kind} {body} dot-cat\n", open(keys).read()
SSH = "ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new", "localhost"
assert good(*SSH, "echo", "in").strip() == "in"
print("열쇠 등록 PASS")


# 훅: 이 파일을 SSH로 보내 그쪽 python3에서 돌린다
class Node:
    def run(self, script, *args, data=b""):
        done = subprocess.run([*SSH, register.shlex.join(["sh", "-c", script, "dot-cat", *args])], input=data,
                              capture_output=True, timeout=60)
        return done.stdout.decode()


settings = os.path.join(HOME, ".claude", "settings.json")
os.makedirs(os.path.dirname(settings), exist_ok=True)
mine = {"model": "opus", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "true"}]}]}}
with open(settings, "w") as f:
    json.dump(mine, f)
mark, text = hooks.on(Node(), "preview")
print(text)
assert "+ Stop" in text and json.load(open(settings)) == mine
print(hooks.on(Node(), "install", expect=mark))
command = json.load(open(settings))["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
good("sh", "-c", command, input='{"session_id": "s-1"}')
state = os.path.join(HOME, ".local/share/dot-cat/state/s-1.state")
assert open(state).read().startswith("busy ")
mark, text = hooks.on(Node(), "preview-remove")
print(hooks.on(Node(), "remove", expect=mark))
assert json.load(open(settings)) == mine and not os.path.exists(state)
print("훅 PASS")
