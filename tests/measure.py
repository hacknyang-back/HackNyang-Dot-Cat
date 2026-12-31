"""Windows EXE 두 버전을 같은 임시 홈과 루프백 SSH 노드 수로 비교한다.

python tests/measure.py 경로/dot-cat.exe [초] [노드수 ...]
"""
import ctypes
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from ctypes import wintypes

import safe
import fake_node
import remote


class Memory(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
        (name, ctypes.c_size_t) for name in "peak ws p1 p2 p3 p4 p5 p6 private".split()]


def sample(process):
    handle = wintypes.HANDLE(process._handle)
    memory = Memory()
    memory.size = ctypes.sizeof(memory)
    ticks = [ctypes.c_ulonglong() for _ in range(4)]
    assert ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(memory), memory.size)
    assert ctypes.windll.kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in ticks))
    return time.monotonic(), (ticks[2].value + ticks[3].value) / 1e7, memory.private / 1e6, memory.ws / 1e6


def window(pid):
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def check(hwnd, _):
        who, title = wintypes.DWORD(), ctypes.create_unicode_buffer(60)
        ctypes.windll.user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(who))
        if who.value == pid and ctypes.windll.user32.IsWindowVisible(wintypes.HWND(hwnd)):
            ctypes.windll.user32.GetWindowTextW(wintypes.HWND(hwnd), title, 60)
            if title.value == "dot-cat" or title.value.startswith("dot-cat "):
                found.append(hwnd)
        return True
    ctypes.windll.user32.EnumWindows(check, 0)
    return found[0] if found else None


def measure(exe, seconds, count):
    home = Path(safe.HOME)
    config = Path(os.environ["LOCALAPPDATA"]) / "dot-cat"
    config.mkdir(parents=True, exist_ok=True)
    vms = [dict(name=f"VM{i}", ssh=fake_node.address("crowd")) for i in range(count)]
    (config/"config.json").write_text(json.dumps(dict(vms=vms, always_on_top=False)))
    (home/".claude/sessions").mkdir(parents=True, exist_ok=True)
    (home/"claude.cmd").write_text('@if "%1"=="--version" (echo 2.1.358) else (echo [])\n')
    env = dict(os.environ, PATH=str(home)+";"+os.environ["SystemRoot"]+r"\System32", CODEX_HOME=str(home/".codex"))
    start = time.monotonic()
    child = subprocess.Popen([exe], cwd=home, env=env)
    try:
        while not (hwnd := window(child.pid)):
            assert child.poll() is None and time.monotonic()-start < 30
            time.sleep(.02)
        startup = round((time.monotonic()-start)*1000)
        time.sleep(6)
        before = len(asks)
        samples = [sample(child)]
        for _ in range(seconds):
            time.sleep(1)
            samples.append(sample(child))
        deltas = [(b[1]-a[1])*100/os.cpu_count()/(b[0]-a[0]) for a,b in zip(samples,samples[1:])]
        print(json.dumps(dict(nodes=count, seconds=seconds, startup_ms=startup, cpu_avg=round(sum(deltas)/seconds,4),
                              cpu_peak=round(max(deltas),4), private_start=round(samples[0][2],2),
                              private_end=round(samples[-1][2],2), ws_end=round(samples[-1][3],2),
                              ssh_queries=len(asks)-before, ssh_payload=sum(asks[before:]))),flush=True)
        assert window(child.pid) == hwnd and (count == 0 or len(asks)-before >= count)
        ctypes.windll.user32.PostMessageW(wintypes.HWND(hwnd), 0x10, 0, 0)
        assert child.wait(timeout=10) == 0
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()


if __name__ == "__main__":
    asks, original = [], fake_node.answer

    def record(kind, turn):
        data, notes = original(kind, turn)
        asks.append(len(json.dumps(data, indent=2).encode()) + len(b"\n--- 0\n===\n?\n"))
        return data, notes

    fake_node.answer = record
    fake_node.start()
    ssh = Path(safe.HOME)/".ssh"
    ssh.mkdir()
    remote.CONNECT["client_keys"][0].write_private_key(ssh/"id_ed25519")
    (ssh/"known_hosts").write_bytes(remote.CONNECT["known_hosts"])
    (ssh/"config").write_text(f"Host {fake_node.LOOPBACK}\n  Port %d\n" % remote.CONNECT["port"])
    for n in sys.argv[3:] or (0, 1, 3, 5):
        measure(Path(sys.argv[1]).resolve(), int(sys.argv[2]) if len(sys.argv)>2 else 30, int(n))
