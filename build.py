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
UNUSED = "unittest", "pydoc", "pip", "setuptools", "pkg_resources", "lib2to3", "test", "curses", "sqlite3"
READ_ME = f"""dot-cat {config.VERSION}

dot-cat.exe를 두 번 누르면 켜집니다. 파이썬은 없어도 됩니다.
_internal 폴더는 exe와 함께 있어야 합니다. 폴더째 옮기세요.

설정은 이 폴더가 아니라 %LOCALAPPDATA%\\dot-cat 에 있습니다. 새 버전을 다른 폴더에 풀어도 설정은 남습니다.
쓰는 법: https://github.com/hacknyang-back/HackNyang-Dot-Cat
딸린 것들의 라이선스: licenses 폴더. asyncssh의 소스: https://github.com/ronf/asyncssh
"""


def bundle():
    shutil.rmtree(FOLDER, ignore_errors=True)
    os.makedirs(WORK, exist_ok=True)
    icon = os.path.join(WORK, "dotcat.ico")
    shortcut.icon(icon)
    command = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--windowed", "--noupx",
               "--name", "dot-cat", "--icon", icon, "--distpath", DIST, "--workpath", WORK, "--specpath", WORK,
               "--collect-submodules", "asyncssh",   # 이름으로 불러오는 모듈이 있어 PyInstaller가 혼자서는 못 찾는다
               "--add-data", os.path.join(HERE, "hooks.py") + os.pathsep + "."]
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
    for package in "asyncssh", "cryptography", "cffi", "typing_extensions", "pyinstaller":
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
    with open(os.path.join(FOLDER, "README.txt"), "w", encoding="utf-8-sig", newline="\r\n") as f:
        f.write(READ_ME)
    check()
    pack()
