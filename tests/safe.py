"""시험이 이 PC의 진짜 ~/.ssh, ~/.claude, 설정에 닿지 못하게 한다. 다른 것보다 먼저 import한다.

집 폴더와 LOCALAPPDATA를 임시 폴더로 바꾼다. 단, Windows의 ssh.exe는 집 폴더를 환경 변수에서 읽지 않는다.
그래서 ssh.exe를 켜는 시험은 register.OPTIONS로 임시 파일들을 따로 알려 준다.
"""
import atexit
import os
import shutil
import sys
import tempfile

HOME = tempfile.mkdtemp(prefix="dc-", dir=os.environ.get("DOTCAT_TEST_ROOT"))
atexit.register(shutil.rmtree, HOME, ignore_errors=True)
os.environ.update(USERPROFILE=HOME, HOME=HOME, APPDATA=os.path.join(HOME, "AppData", "Roaming"),
                  LOCALAPPDATA=os.path.join(HOME, "AppData", "Local"))
os.environ.pop("SSH_AUTH_SOCK", None)
for name in list(os.environ):
    if name.upper().startswith(("OPENAI", "ANTHROPIC", "CLAUDE_", "CODEX_")):
        del os.environ[name]
os.environ.update(CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", DISABLE_AUTOUPDATER="1")
os.environ.update(CODEX_HOME=os.path.join(HOME, ".codex"), CLAUDE_CONFIG_DIR=os.path.join(HOME, ".claude"))
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]
