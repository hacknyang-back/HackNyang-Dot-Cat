"""python tests/compare.py base new new base. 가짜 Claude 한 노드의 세션 수만 바꾼다."""
import asyncio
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
import footprint
import doorbell
import roster
import remote
import realwindow

asks = []
wire = [0, 0, 0]


async def meter(reader, writer):
    """루프백 시험 SSH 연결의 양방향 TCP 내용 길이만 더한다."""
    wire[2] += 1
    src, dest = await asyncio.open_connection(fake_node.LOOPBACK, remote.CONNECT["port"])

    async def copy(source, sink, side):
        try:
            while chunk := await source.read(65536):
                wire[side] += len(chunk)
                sink.write(chunk)
                await sink.drain()
        except OSError:
            pass
        finally:
            sink.close()

    await asyncio.gather(copy(reader, dest, 0), copy(src, writer, 1))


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
    connections = wire[2]
    child = subprocess.Popen([path], cwd=home, env=env)
    try:
        while not (hwnd := measure.window(child.pid)):
            assert child.poll() is None and time.perf_counter()-start < 30
            time.sleep(.02)
        startup = round((time.perf_counter()-start)*1000)
        hwnd = c.c_void_p(hwnd)
        if os.environ.get("DOTCAT_VIEWS"):
            modes = ("visible","minimized","hidden")
        else:
            modes = ("visible",)
        for n,mode in ((n,m) for n in (1,5,10,20,60) for m in modes):
            started = time.perf_counter()
            if mode == "minimized":
                user.ShowWindow(hwnd,7)
                assert user.IsIconic(hwnd)
            elif mode == "hidden":
                user.ShowWindow(hwnd,9)
                user.ShowWindow(hwnd,0)
                assert not user.IsWindowVisible(hwnd)
            before = len(asks)
            count = n
            until = time.monotonic()+15
            while not any(x==n for x,_ in asks[before:]):
                assert time.monotonic()<until, "no sessions"
                time.sleep(.05)
            first_reply = time.perf_counter()-started
            time.sleep(1.3)
            before = len(asks)
            begin = footprint.tree(child.pid)
            sent, received, _ = wire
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
            end = footprint.tree(child.pid)
            if mode=="hidden":
                assert not user.IsWindowVisible(hwnd)
                bell = doorbell.user32.FindWindowExW(doorbell.ONLY_MESSAGES,None,doorbell.name(),None)
                owner = c.c_ulong()
                doorbell.user32.GetWindowThreadProcessId(bell,c.byref(owner))
                assert owner.value == child.pid
                assert doorbell.user32.PostMessageW(bell,doorbell.TRAY,0,doorbell.WM_LBUTTONUP)
                until = time.monotonic()+5
                while not user.IsWindowVisible(hwnd):
                    assert time.monotonic()<until
                    time.sleep(.1)
            assert measure.window(child.pid) == hwnd.value
            print(json.dumps(dict(version=rev, sessions=n, startup_ms=startup, mode=mode,
                                  reply=round(first_reply,3), duration=round(b-a,3),
                                  cpu=round(100*(after-cpu)/(b-a)/os.cpu_count(),4), private=round(private,2),
                                  ws=round(work,2), max_ws=round(peak,2), child_max=max(children),
                                  ping_ms=round(statistics.median(waits),3), max_ms=round(max(waits),3),
                                  read=r-read,write=w-write,handles=h,queries=len(asks)-before,
                                  tree_start=begin,tree_end=end,
                                  ssh_tx=wire[0]-sent, ssh_rx=wire[1]-received, connections=wire[2]-connections,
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
    relay = remote.wait(asyncio.start_server(meter, fake_node.LOOPBACK, 0), 5)
    port = relay.sockets[0].getsockname()[1]
    (ssh/"known_hosts").write_text(f"[{fake_node.LOOPBACK}]:{port} {fake_node.host_public}\n")
    (ssh/"config").write_text(f"Host {fake_node.LOOPBACK}\n  Port {port}\n")
    (home/".claude/sessions").mkdir(parents=True)
    (home/"claude.cmd").write_text('@if "%1"=="--version" (echo 2.1.358) else (echo [])\n')
    folder.mkdir(parents=True)
    (folder/"config.json").write_text(json.dumps(dict(local=dict(providers=["claude"]),
        vms=[dict(name="VM",ssh=fake_node.address("crowd"),providers=["claude"])],always_on_top=False)))
    for version in sys.argv[1:] or ("base","fix","new","fix","base","new"):
        (folder/"window.json").write_text(json.dumps(dict(x=40,y=40,width=1120,height=950,always_on_top=False)))
        if version == "empty":
            roster.Roster().change(options=dict(mode="수동"))
        elif version == "new" and (folder/"roster.json").exists():
            roster.Roster().change(options=dict(mode="혼합"))
        root = Path() if version in ("new","empty") else Path("build",version)
        run((root/"dist/dot-cat/dot-cat.exe").resolve(),version)
