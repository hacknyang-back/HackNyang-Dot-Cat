"""파이썬 없이 켜는 exe를 묶는다:  python build.py

dist/ 에 zip과 SHA256 파일이 생긴다. 묶은 exe에게 스스로 살피게 하고(selfcheck.py), 하나라도 안 되면 zip을 만들지 않는다.
먼저:  python -m pip install --require-hashes --only-binary :all: -r requirements-build.txt
"""
import hashlib
import importlib.metadata
import os
import shutil
import subprocess
import sys
import zipfile

import config
import shortcut

HERE = config.HERE
DIST, WORK = os.path.join(HERE, "dist"), os.path.join(HERE, "build")
FOLDER = os.path.join(DIST, "dot-cat")
NAME = f"dot-cat-v{config.VERSION}-windows-x64.zip"
UNUSED = "unittest", "pydoc", "pip", "setuptools", "pkg_resources", "lib2to3", "test", "curses"
READ_ME = f"""dot-cat {config.VERSION}

dot-cat.exe를 두 번 누르면 켜집니다. 파이썬은 없어도 됩니다.
_internal 폴더는 exe와 함께 있어야 합니다. 폴더째 옮기세요.

설정은 이 폴더가 아니라 %LOCALAPPDATA%\\dot-cat 에 있습니다. 새 버전을 다른 폴더에 풀어도 설정은 남습니다.
Claude Code와 Codex CLI를 [노드]에서 고르세요. 사용법과 제한은 README.md, STATUS.md에서 확인하세요.
[감지 진단]에서 노드별 확인 시각과 빠진 이유를 살펴보세요. 쓰기 잠금으로 확인한 대화는 읽기 전용입니다.
Codex 공유 서버 0.180.0만 다음 일을 예약할 수 있습니다. 승인과 질문은 원래 CLI에서 처리하세요.
대기열 등록과 작업 시작은 따로 표시합니다. 등록 미확인 때는 대화를 확인하기 전까지 다시 보내지 마세요.
작업 기록과 직접 보관한 초안은 설정 폴더의 tasks.sqlite3에 평문으로 남습니다.
외부에서 삭제한 예약은 원래 대화와 대기열을 확인한 뒤 [대조 후 해제]를 쓰세요.
이전 앱 창만 닫고 새 폴더에서 켜세요. 기존 AI 창은 그대로 두세요.
바뀐 점은 CHANGELOG.md에 있습니다.
딸린 것들의 라이선스: licenses 폴더. asyncssh의 소스: https://github.com/ronf/asyncssh
"""


def bundle():
    shutil.rmtree(FOLDER, ignore_errors=True)
    os.makedirs(WORK, exist_ok=True)
    icon = os.path.join(WORK, "dotcat.ico")
    shortcut.icon(icon)
    version = os.path.join(WORK, "version.txt")
    numbers = tuple(map(int, config.VERSION.split("."))) + (0,)
    with open(version, "w", encoding="utf8") as f:
        f.write(f"""VSVersionInfo(
            ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, fileType=1, OS=0x40004),
            kids=[StringFileInfo([StringTable('040904B0', [
                StringStruct('ProductName','HackNyang Dot-Cat'),
                StringStruct('FileDescription','dot-cat'),
                StringStruct('ProductVersion','{config.VERSION}'),
                StringStruct('FileVersion','{config.VERSION}')])]),
                VarFileInfo([VarStruct('Translation',[1033,1200])])])""")
    command = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--windowed", "--noupx",
               "--name", "dot-cat", "--version-file", version, "--icon", icon, "--distpath", DIST, "--workpath", WORK, "--specpath", WORK,
               "--collect-submodules", "asyncssh",   # 이름으로 불러오는 모듈이 있어 PyInstaller가 혼자서는 못 찾는다
               "--add-data", os.path.join(HERE, "hooks.py") + os.pathsep + ".",
               "--add-data", os.path.join(HERE, "codex_history.py") + os.pathsep + "."]
    for name in UNUSED:
        command += ["--exclude-module", name]
    subprocess.run([*command, os.path.join(HERE, "dotcat.pyw")], check=True)


def licenses():
    """함께 나눠 주는 것들의 라이선스 글."""
    folder = os.path.join(FOLDER, "licenses")
    os.makedirs(folder)
    shutil.copyfile(os.path.join(HERE, "LICENSE"), os.path.join(FOLDER, "LICENSE.txt"))
    shutil.copyfile(os.path.join(sys.base_prefix, "LICENSE.txt"), os.path.join(folder, "Python.txt"))
    shutil.copyfile(os.path.join(sys.base_prefix, "tcl", "tk8.6", "license.terms"), os.path.join(folder, "Tcl-Tk.txt"))
    for package in "asyncssh", "cryptography", "cffi", "typing_extensions", "pyinstaller", "websockets":
        texts = [f for f in importlib.metadata.files(package)
                 if ".dist-info" in str(f) and any(w in f.name.upper() for w in ("LICENSE", "COPYING", "COPYRIGHT"))]
        if not texts:
            sys.exit(f"{package}의 라이선스 글을 찾지 못했어요.")
        for f in texts:
            shutil.copyfile(f.locate(), os.path.join(folder, f"{package}-{f.name.removesuffix('.txt')}.txt"))


def check():
    """묶은 exe가 스스로 살핀 결과를 본다."""
    report = os.path.join(WORK, "check.txt")
    code = subprocess.run([os.path.join(FOLDER, "dot-cat.exe"), "--check", report], timeout=120).returncode
    with open(report, encoding="utf-8") as f:
        print(f.read())
    if code:
        sys.exit("묶은 exe에 빠진 것이 있어요. zip을 만들지 않았어요.")


def pack():
    path = os.path.join(DIST, NAME)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for folder, _, names in os.walk(FOLDER):
            for name in sorted(names):
                full = os.path.join(folder, name)
                z.write(full, os.path.relpath(full, DIST))
    with open(path, "rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    with open(path + ".sha256", "w", encoding="ascii", newline="\n") as f:
        f.write(f"{digest}  {NAME}\n")
    print(f"{path}\n{os.path.getsize(path) / 1e6:.1f}MB\nSHA256 {digest}")


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")   # 한글 Windows의 콘솔에는 없는 글자가 있다
    bundle()
    licenses()
    for document in ("nyang","nyang.ps1","README.md", "STATUS.md", "VALIDATION.md", "ROADMAP.md", "DEV_LOG.md", "CHANGELOG.md"):
        shutil.copyfile(os.path.join(HERE, document), os.path.join(FOLDER, document))
    pictures = os.path.join(FOLDER, "docs")
    os.makedirs(pictures, exist_ok=True)
    for image in ("dress.png", "nodes.png", "register.png", "desktop-light.png", "desktop-dark.png", "record.png",
                  "archive.png", "compact.png", "queue.png", "benchmark-v04.jsonl", "measurements-041.json", "measurements-042.json"):
        shutil.copyfile(os.path.join(HERE, "docs", image), os.path.join(pictures, image))
    with open(os.path.join(FOLDER, "README.txt"), "w", encoding="utf-8-sig", newline="\r\n") as f:
        f.write(READ_ME)
    check()
    with open(os.path.join(FOLDER, "dot-cat.exe"), "rb") as exe:
        digest = hashlib.file_digest(exe, "sha256").hexdigest()
    with open(os.path.join(FOLDER, "dot-cat.exe.sha256"), "w", encoding="ascii", newline="\n") as manifest:
        manifest.write(f"{digest}  dot-cat.exe\n")
    pack()
