"""공식 0.4.1 ZIP, 0.4.2 ZIP, 태그 CI에 표시된 SHA-256을 순서대로 받는다.

함께 받은 .sha256 및 내부 exe 해시도 대조한다. 매번 임시 홈에 풀고 그 안에서만 실행한다.
"""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
import zipfile

import safe
import config
import journal
import measure

BASE_SHA = "5b2d4198eaa7aac4225fb0846460479f8812c410159f405826843cb124cd5302"


def digest(path):
    with path.open("rb") as stream:
        value = hashlib.file_digest(stream, "sha256").hexdigest()
    assert value == Path(str(path)+".sha256").read_text("ascii").split()[0].lower()
    return value


def unpack(path, root, expected):
    assert digest(path) == expected.lower()
    with zipfile.ZipFile(path) as z:
        assert z.testzip() is None
        assert all(x.startswith("dot-cat/") and ":" not in x and ".." not in Path(x).parts for x in z.namelist())
        z.extractall(root)
    exe = root/"dot-cat/dot-cat.exe"
    print(path.name, path.stat().st_size, "ZIP", expected, "EXE", digest(exe), flush=True)
    return exe


def check_version(exe):
    # VS_FIXEDFILEINFO의 ProductVersion 네 숫자
    version = ctypes.WinDLL("version")
    size = version.GetFileVersionInfoSizeW(str(exe), None)
    assert size
    buffer = ctypes.create_string_buffer(size)
    assert version.GetFileVersionInfoW(str(exe), 0, size, buffer)
    data, length = ctypes.POINTER(ctypes.c_uint32)(), ctypes.c_uint()
    assert version.VerQueryValueW(buffer, "\\", ctypes.byref(data), ctypes.byref(length))
    assert length.value >= 24 and data[0] == 0xfeef04bd
    assert (data[4], data[5]) == (4, 131072)
    print("ProductVersion 0.4.2.0", flush=True)


def run(exe, name, home, minimize=False):
    env = dict(os.environ, PATH=str(home)+";"+os.environ["SystemRoot"]+r"\System32")
    child = subprocess.Popen([exe], cwd=home, env=env)
    try:
        start = time.monotonic()
        while not (handle := measure.window(child.pid)):
            assert child.poll() is None and time.monotonic()-start < 20
            time.sleep(.025)
        user = ctypes.WinDLL("user32")
        hwnd = ctypes.c_void_p(handle)
        title = ctypes.create_unicode_buffer(64)
        user.GetWindowTextW(hwnd, title, 64)
        assert title.value == "dot-cat "+name, title.value
        time.sleep(2)
        if minimize:
            user.ShowWindow(hwnd, 6)
            time.sleep(1)
            assert user.IsIconic(hwnd)
            user.ShowWindow(hwnd, 9)
            time.sleep(1)
            assert not user.IsIconic(hwnd)
        assert measure.window(child.pid) == handle
        assert user.PostMessageW(hwnd, 0x10, 0, 0)
        assert child.wait(timeout=15) == 0
        print(name, "normal exit", flush=True)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()


def main(old_zip, new_zip, expected):
    if not __debug__:
        raise RuntimeError("검사가 꺼져 있습니다. -O 없이 실행하세요.")
    home, data = Path(safe.HOME), Path(config.DATA)
    assert data.is_relative_to(home)
    old = unpack(Path(old_zip), home/"old", BASE_SHA)
    new = unpack(Path(new_zip), home/"new", expected)
    check_version(new)
    data.mkdir(parents=True)
    config.save(config.CONFIG, dict(always_on_top=False, local=dict(name="시험", providers=["claude"])))
    config.save(data/"looks.json", dict(cats=[dict(machine="시험", folder="D:/test", name="나비",
                                                  fur="#f4efe6", wear="bow")]))
    config.save(config.WINDOW, dict(width=505, x=45, y=45, height=380, always_on_top=False))
    kept = {k:k.read_bytes() for k in (data/"config.json", data/"looks.json")}
    (home/".claude/sessions").mkdir(parents=True)
    (home/"claude.cmd").write_text('@if "%1"=="--version" (echo 2.1.358) else (echo [])\n')
    run(old, "0.4.1", home)
    assert (data/"tasks.sqlite3").is_file()
    # 0.4.1이 만든 DB에 합성 작업과 미확인 예약을 남긴다. CLI에는 전달하지 않는다.
    book = journal.Journal()
    key = journal.node_key(None), "codex", "00000000-0000-4000-8000-000000000001", "D:/test"
    book.save(key, "시험", title="이전 작업", stage="보류", project="호환", pin=2, draft="초안", days=7)
    book.outcome(book.reserve(key), "uncertain")
    def snapshot(db):
        return [[tuple(row) for row in db.execute("SELECT * FROM "+table+" ORDER BY rowid")]
                for table in ("tasks","projects","events","delivery")]
    saved = snapshot(book.db)
    assert all(saved)
    book.db.close()
    for second in (False, True):
        run(new, "0.4.2", home, second)
        assert all(k.read_bytes() == v for k,v in kept.items())
        assert config.load_window()["always_on_top"] is False
        assert (data/"tasks.sqlite3").is_file()
        db = sqlite3.connect(data/"tasks.sqlite3")
        try:
            assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert snapshot(db) == saved
        finally:
            db.close()
    print("upgrade OK")


if __name__ == "__main__":
    main(*sys.argv[1:])
