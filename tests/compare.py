"""세 버전을 번갈아 실제 실행한다. 가짜 Claude 한 노드의 세션 수만 바꾼다."""
import ctypes as c
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

import safe
import fake_node
import measure
import remote
import realwindow

asks = []
home = Path(safe.HOME)
folder = Path(os.environ["LOCALAPPDATA"])/"dot-cat"
user = c.WinDLL("user32")
kernel = c.WinDLL("kernel32")


def record(kind, turn):
    rows = [fake_node.entry(300+i, "/dev/p"+str(i), status="idle") for i in range(count)]
    asks.append((count, len(json.dumps(rows, indent=2).encode())))
    return rows, []


def counters(child):
    handle = c.c_void_p(child._handle)
    io = (c.c_ulonglong*6)()
    handles = c.c_ulong()
    assert kernel.GetProcessIoCounters(handle,io) and kernel.GetProcessHandleCount(handle,c.byref(handles))
    return io[3], io[4], handles.value


def run(path, rev):
    global count
    count = 1
    env = dict(os.environ, PATH=str(home)+";"+os.environ["SystemRoot"]+r"\System32")
    start = time.perf_counter()
    child = subprocess.Popen([path], cwd=home, env=env)
    try:
        while not (hwnd := measure.window(child.pid)):
            assert child.poll() is None and time.perf_counter()-start < 30
            time.sleep(.02)
        startup = round((time.perf_counter()-start)*1000)
        hwnd = c.c_void_p(hwnd)
        for n in (1,5,10,20,60):
            before = len(asks)
            count = n
            until = time.monotonic()+15
            while not any(x==n for x,_ in asks[before:]):
                assert time.monotonic()<until, "no sessions"
                time.sleep(.05)
            time.sleep(1.3)
            before = len(asks)
            a, cpu, p, ws = measure.sample(child)
            read, write, handles = counters(child)
            waits = []
            children = []
            peak = ws
            for i in range(20):
                time.sleep(.2)
                then = time.perf_counter()
                assert user.SendMessageTimeoutW(hwnd, 0,0,0,2,1500,None)
                waits.append((time.perf_counter()-then)*1000)
                if i%5==0:
                    children.append(sum(parent==child.pid for parent,_ in realwindow._processes().values()))
                    peak = max(peak, measure.sample(child)[3])
            b, after, private, work = measure.sample(child)
            r,w,h = counters(child)
            assert measure.window(child.pid) == hwnd.value
            print(json.dumps(dict(version=rev, sessions=n, startup_ms=startup, duration=round(b-a,3),
                                  cpu=round(100*(after-cpu)/(b-a)/os.cpu_count(),4), private=round(private,2),
                                  ws=round(work,2), max_ws=round(peak,2), child_max=max(children),
                                  ping_ms=round(statistics.median(waits),3), max_ms=round(max(waits),3),
                                  read=r-read,write=w-write,handles=h,queries=len(asks)-before,
                                  payload=sum(size for _,size in asks[before:]))),flush=True)
        user.PostMessageW(hwnd,0x10,0,0)
        assert child.wait(timeout=12)==0
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()


if __name__ == "__main__":
    fake_node.answer = record
    fake_node.start()
    ssh = home/".ssh"
    ssh.mkdir()
    remote.CONNECT["client_keys"][0].write_private_key(ssh/"id_ed25519")
    (ssh/"known_hosts").write_bytes(remote.CONNECT["known_hosts"])
    (ssh/"config").write_text(f"Host {fake_node.LOOPBACK}\n  Port %d\n" % remote.CONNECT["port"])
    (home/".claude/sessions").mkdir(parents=True)
    (home/"claude.cmd").write_text('@if "%1"=="--version" (echo 2.1.358) else (echo [])\n')
    folder.mkdir(parents=True)
    (folder/"config.json").write_text(json.dumps(dict(local=dict(providers=["claude"]),
        vms=[dict(name="VM",ssh=fake_node.address("crowd"),providers=["claude"])],always_on_top=False)))
    for version in sys.argv[1:] or ("base","fix","new","fix","base","new"):
        (folder/"window.json").write_text(json.dumps(dict(x=40,y=40,width=1120,height=950,always_on_top=False)))
        root = Path() if version=="new" else Path("build",version)
        run((root/"dist/dot-cat/dot-cat.exe").resolve(),version)
