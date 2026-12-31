"""노드에 이 PC의 SSH 열쇠를 등록한다. 지문을 보고 yes를 치는 것과 비밀번호를 치는 것은 사람이 새 터미널에서 직접 한다.

비밀번호는 그 터미널의 ssh가 바로 받는다. 이 프로그램은 받지도, 보지도, 적지도 않는다.
열쇠는 하나도 없을 때만 만들고, 있는 열쇠는 절대 덮어쓰지 않는다. 개인 열쇠는 이 PC 밖으로 나가지 않는다.
"""
import glob
import json
import os
import re
import shlex
import shutil
import subprocess

import config
import sessions

NEW_CONSOLE = 0x10
OPTIONS = []   # ssh에 더 줄 옵션. 시험에서 진짜 ~/.ssh 대신 임시 파일을 쓰게 할 때만 채운다

# $1 = 열쇠 종류, $2 = 열쇠. 이미 있으면 그대로 둔다. 마지막 줄에 줄바꿈이 없는 파일에 붙여도 앞줄을 망치지 않는다.
# PowerShell 5.1이 큰따옴표를 망가뜨리므로 따옴표를 하나도 쓰지 않는다. 열쇠에는 빈칸이나 특수 글자가 없다.
REMOTE = ("umask 077; cd && mkdir -p .ssh && f=.ssh/authorized_keys && touch $f && "
          "{ [ ! -s $f ] || [ `tail -c 1 $f | wc -l` = 1 ] || echo >>$f; } && "
          "{ grep -qF $2 $f || echo $1 $2 dot-cat >>$f; }")

# 값은 환경 변수로 넘긴다. 명령 글에 끼워 넣으면 따옴표 하나로 다른 명령이 될 수 있다.
TERMINAL = r'''
$Host.UI.RawUI.WindowTitle = 'dot-cat: SSH 열쇠 등록'
Write-Host "`n  $env:DOTCAT_ADDRESS 에 이 PC의 공개 열쇠를 등록해요." -ForegroundColor Yellow
Write-Host '  여기서 치는 것은 ssh가 바로 받아요. 냥이 창은 비밀번호를 받지도 저장하지도 않아요.'
Write-Host "`n  1. 처음 가는 컴퓨터면 지문(fingerprint)을 보여 주고 물어요."
Write-Host '     그 컴퓨터에서 이 명령으로 본 것과 같을 때만 yes 를 치고 Enter를 누르세요.'
Write-Host '     ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub' -ForegroundColor Cyan
Write-Host '  2. password 를 물으면 그 컴퓨터의 비밀번호를 치고 Enter를 누르세요.'
Write-Host "     쳐도 화면에는 아무것도 보이지 않아요. 그게 맞아요.`n"
$options = @(ConvertFrom-Json $env:DOTCAT_OPTIONS | ForEach-Object { $_ })
& $env:DOTCAT_SSH @options '--' $env:DOTCAT_ADDRESS $env:DOTCAT_REMOTE
$code = $LASTEXITCODE
if ($code -eq 0) {
    Write-Host "`n  등록했어요. 이 창은 곧 닫혀요." -ForegroundColor Green
    Start-Sleep 2
} else {
    Write-Host "`n  등록하지 못했어요. 위의 영어를 보세요." -ForegroundColor Yellow
    Write-Host '  - Permission denied: 사용자이름이나 비밀번호가 다르거나, 그 컴퓨터가 비밀번호 로그인을 막아 두었어요.'
    Write-Host '  - HOST IDENTIFICATION HAS CHANGED: 지문이 전과 달라요. 까닭을 알기 전에는 붙지 마세요.'
    Write-Host '  - timed out, refused: 주소가 다르거나, 꺼져 있거나, SSH가 켜져 있지 않아요.'
    Read-Host "`n  Enter를 누르면 닫혀요"
}
exit $code
'''


class CannotRegister(Exception):
    pass


def computers(path=None):
    """~/.ssh/config에 적힌 컴퓨터 이름들. *가 든 것과 git 서버는 뺀다."""
    found, block = [], []

    def close():
        if not any(k == "user" and v == ["git"] for k, v in block):
            found.extend(n for k, v in block if k == "host" for n in v
                         if not re.search(r"[*?!]", n) and config.ADDRESS.fullmatch(n) and n not in found)
        block.clear()

    def read(path, depth):
        try:
            with open(path, encoding="utf-8-sig", errors="replace") as f:
                lines = f.readlines()
        except OSError:
            return
        for line in lines:
            match = re.match(r"\s*(\w+)(?:\s*=\s*|\s+)(.*\S)", line)
            if not match:
                continue
            word, values = match[1].lower(), [v.strip('"') for v in re.findall(r'"[^"]*"|\S+', match[2])]
            if word in ("host", "match"):
                close()
            if word == "include" and depth < 5:
                for value in values:
                    where = os.path.join(os.path.expanduser("~/.ssh"), os.path.expanduser(value))
                    for one in sorted(glob.glob(where)):
                        read(one, depth + 1)
            block.append((word, values))

    read(path or os.path.expanduser("~/.ssh/config"), 0)
    close()
    return found


def program(name):
    """Windows에 들어 있는 ssh, ssh-keygen. 없으면 PATH에 있는 것(Git에 딸린 것 따위)."""
    own = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "OpenSSH", name + ".exe")
    found = own if os.path.exists(own) else shutil.which(name)
    if not found:
        raise CannotRegister("이 PC에 ssh가 없어요. Windows 설정의 [선택적 기능]에서 OpenSSH 클라이언트를 더하세요")
    return found


def key(address):
    """이 노드에 등록할 (공개 열쇠, 암호가 걸렸는가, 새로 만들었는가). 열쇠가 하나도 없을 때만 새로 만든다."""
    from remote import asyncssh
    try:
        said = subprocess.run([program("ssh"), *OPTIONS, "-G", "--", address], stdin=subprocess.DEVNULL, timeout=15,
                              capture_output=True, encoding="utf-8", errors="replace", creationflags=sessions.NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        raise CannotRegister("ssh를 부르지 못했어요")
    if said.returncode:
        raise CannotRegister("~/.ssh/config를 읽지 못했어요")
    names = [os.path.normpath(os.path.expanduser(line.partition(" ")[2].strip().strip('"')))
             for line in said.stdout.splitlines() if line.startswith("identityfile ")]
    locked = None
    for name in names:
        if not os.path.isfile(name) or name.endswith("_sk"):   # _sk는 USB 열쇠. 냥이 창은 쓸 수 없다
            continue
        try:
            return asyncssh.read_private_key(name).export_public_key().decode(), False, False
        except (asyncssh.KeyImportError, asyncssh.KeyEncryptionError, OSError, ValueError):
            try:
                locked = locked or asyncssh.read_public_key(name + ".pub").export_public_key().decode()
            except (asyncssh.KeyImportError, OSError, ValueError):
                pass
    if locked:
        return locked, True, False
    there = [name for name in names if os.path.exists(name)]
    new = os.path.normpath(os.path.expanduser("~/.ssh/id_ed25519"))
    if there and not all(name.endswith("_sk") for name in there):
        raise CannotRegister(f"있는 열쇠를 읽지 못했어요: {there[0]}")
    if new not in names:
        raise CannotRegister(f"~/.ssh/config에 적힌 열쇠 파일이 없어요: {names[0] if names else '(없음)'}")
    return make_key(new, asyncssh), False, True


def make_key(path, asyncssh):
    if os.path.lexists(path) or os.path.lexists(path + ".pub"):
        raise CannotRegister(f"열쇠 파일이 이미 있어 새로 만들지 않았어요: {path}")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:   # 그 사이에 파일이 생겼으면 ssh-keygen이 덮어쓸지 묻고, 대답이 없으니 그만둔다
        subprocess.run([program("ssh-keygen"), "-q", "-t", "ed25519", "-N", "", "-C", "dot-cat",
                        "-f", path], stdin=subprocess.DEVNULL, capture_output=True, timeout=30, check=True,
                       creationflags=sessions.NO_WINDOW)
        return asyncssh.read_private_key(path).export_public_key().decode()
    except (OSError, subprocess.SubprocessError, asyncssh.KeyImportError):
        raise CannotRegister("열쇠를 만들지 못했어요")


def terminal(address, public, startup=None):
    """새 터미널 창을 연다. 끝날 때의 코드가 0이면 등록된 것이다."""
    kind, body = public.split()[:2]
    if not re.fullmatch(r"[a-z0-9@.-]+", kind) or not re.fullmatch(r"[A-Za-z0-9+/=]+", body):
        raise CannotRegister("열쇠의 모양이 이상해요")
    # 사용자의 ssh 설정에 "묻지 말고 믿어라"가 있어도 여기서는 반드시 사람에게 묻는다.
    options = [*OPTIONS, "-o", "StrictHostKeyChecking=ask", "-o", "ConnectTimeout=10", "-o", "RequestTTY=no",
               "-o", "RemoteCommand=none", "-o", "ClearAllForwardings=yes", "-o", "BatchMode=no"]
    return subprocess.Popen(
        ["powershell", "-NoProfile", "-Command", TERMINAL], creationflags=NEW_CONSOLE, startupinfo=startup,
        env=dict(os.environ, DOTCAT_SSH=program("ssh"), DOTCAT_ADDRESS=address, DOTCAT_OPTIONS=json.dumps(options),
                 DOTCAT_REMOTE=shlex.join(["sh", "-c", REMOTE, "dot-cat", kind, body])))


def connect(address, tell):
    """노드에 붙어 본다. 처음이면 열쇠를 등록하게 돕는다. 지금 있는 세션 수를 돌려준다.

    일꾼 스레드에서 부른다. tell(글)로 지금 무엇을 하는지 알린다. 안 되면 까닭을 담은 CannotRegister.
    """
    try:
        import remote
    except ImportError:
        raise CannotRegister("asyncssh를 깔아야 해요 (README)")
    node, locked = remote.Node("", address), False
    try:
        try:
            return len(node.ask())
        except sessions.ProbeError as error:
            if not error.setup:
                raise
        public, locked, made = key(address)
        tell(("이 PC에 SSH 열쇠가 없어 새로 만들었어요.\n" if made else "") +
             "새 터미널 창이 떴어요. 거기서 지문을 보고 yes를, 그다음 비밀번호를 직접 치세요. 냥이 창은 비밀번호를 받지 않아요.")
        if terminal(address, public).wait():
            raise CannotRegister("터미널에서 등록이 끝나지 않았어요. 다시 하려면 [연결]을 누르세요")
        tell("등록했어요. 다시 붙어 보는 중…")
        return len(node.ask())
    except sessions.ProbeError as error:
        if locked and error.setup:
            raise CannotRegister("열쇠에 암호가 걸려 있어 냥이 창이 쓸 수 없어요. [?] 도움말의 '열쇠에 암호가 있을 때'를 보세요")
        if error.state == "unknown":
            try:
                if "codex-cli " in remote.wait(node.codex_probe(), sessions.TIMEOUT):
                    return 0  # Codex만 있는 노드. 연결 뒤 감시기가 실제 세션을 센다.
            except Exception:
                pass
            raise CannotRegister(f"SSH는 되는데 {error.detail}. Claude 또는 Codex 설치를 확인하세요.")
        raise CannotRegister(error.detail)
    except OSError:
        raise CannotRegister("새 터미널을 열지 못했어요")
    finally:
        node.close()
