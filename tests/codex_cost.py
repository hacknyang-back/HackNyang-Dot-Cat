"""실제 Windows EXE와 실제 공유 proxy의 유휴 비용. 같은 임시 서버, ABBA 순서."""
import ctypes
import json
import os
from pathlib import Path
import statistics
import subprocess
import time

import safe
import config
import footprint
import measure
import mixed
import remote

HOME = Path(safe.HOME)


def run(rev, path, seconds):
    config.save(config.WINDOW, dict(x=10, y=10, width=550, alerts=False, always_on_top=False))
    start = time.perf_counter()
    child = subprocess.Popen([path], cwd=HOME)
    try:
        hwnd = ctypes.c_void_p(mixed.fixture.until(lambda: measure.window(child.pid)))
        startup = round((time.perf_counter()-start)*1000)
        time.sleep(6)
        samples = []
        for hidden in (False, True):
            if hidden:
                ctypes.windll.user32.ShowWindow(hwnd, 7)
                time.sleep(1)
            t = time.perf_counter()
            begin = footprint.tree(child.pid)
            waits = []
            for _ in range(seconds*2):
                time.sleep(.5)
                then = time.perf_counter()
                assert ctypes.windll.user32.SendMessageTimeoutW(hwnd, 0, 0, 0, 2, 1500, None)
                waits.append((time.perf_counter()-then)*1000)
            end = footprint.tree(child.pid)
            elapsed = time.perf_counter()-t
            assert end["children"] >= 1
            print(json.dumps(dict(version=rev, hidden=hidden, startup_ms=startup, start=begin, end=end,
                                  duration=round(elapsed,3), ping_ms=round(statistics.median(waits),3),
                                  cpu=round(100*(end["cpu_s"]-begin["cpu_s"])/elapsed/os.cpu_count(),5))),
                  flush=True)
        assert ctypes.windll.user32.PostMessageW(hwnd, 0x10, 0, 0)
        assert child.wait(timeout=12) == 0
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()


if __name__ == "__main__":
    config.save(config.CONFIG, dict(always_on_top=False, local=dict(providers=["codex"])))
    mixed.fixture.release.set()
    with mixed.servers() as (ids, private, owner):
        mixed.fixture.until(lambda: private.call("thread/read", threadId=private.uid,
                                                 includeTurns=False)["thread"]["status"]["type"] == "idle")
        for version in ("base","new","new","base"):
            folder = Path() if version=="new" else Path("build",version)
            run(version, (folder/"dist/dot-cat/dot-cat.exe").resolve(), 15)
            assert set(remote.wait(owner.call("thread/loaded/list"), 8)["data"]) == set(ids)
            assert len(mixed.fixture.requests)==1
