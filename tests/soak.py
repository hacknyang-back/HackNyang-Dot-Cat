"""python tests/soak.py dist/dot-cat/dot-cat.exe 7200
실제 EXE와 독립된 시계에서 시험용 SSH 상태를 바꾸고 tasks.sqlite3의 관측만 대조한다.
"""
import ctypes
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import safe
import config
import fake_node
import footprint
import journal
import measure
import mixed
import remote
import roster
from mixed import HOME, fixture

VM = fake_node.address("watch")
states = {"busy": "일하는 중", "waiting": "답 기다려요!", "approval": "승인 대기"}
state = "busy"
fault = False
queries = payload = 0


class Streaming(fixture.Fixture):
    """본문은 시험 끝에만 준다. 연결이 살아 있도록 중간 이벤트를 계속 보낸다."""
    respond_now = threading.Event()

    def end_headers(self):
        super().end_headers()
        while not self.respond_now.wait(5):
            self.wfile.write(b'event: ping\ndata: {"type":"ping"}\n\n')
            self.wfile.flush()


async def respond(proc):
    global queries, payload, fault
    if "claude --version" in proc.command:
        proc.stdout.write("2.1.358\n")
        return proc.exit(0)
    assert "claude agents" in proc.command
    proc.stdout.write("===\n")
    async for _ in proc.stdin:
        if fault:
            fault = False
            proc.get_extra_info("connection").abort()
            return
        entry = fake_node.entry(300, "/lab", status="busy" if state == "busy" else "waiting",
                                waitingFor="permission prompt" if state == "approval" else "input needed")
        data = json.dumps([entry])+"\n--- 0\n===\n"
        queries += 1
        payload += len(data.encode())
        proc.stdout.write(data)


def start_node():
    fake_node.start(respond)
    ssh = HOME/".ssh"
    ssh.mkdir()
    remote.CONNECT["client_keys"][0].write_private_key(ssh/"id_ed25519")
    (ssh/"known_hosts").write_bytes(remote.CONNECT["known_hosts"])
    (ssh/"config").write_text(f"Host 127.0.0.1\n  Port {remote.CONNECT['port']}\n")


def emit(tag, **data):
    print(json.dumps(dict(event=tag, **data), ensure_ascii=False), flush=True)


def run(path, seconds, stream=False, baseline=False):
    global state, fault
    assert Path(config.DATA).is_relative_to(HOME)
    start_node()
    fixture.release.set()
    with mixed.servers(Streaming if stream else fixture.Fixture) as (ids, private, owner):
        phase = "active" if stream else "idle"
        assert fixture.requested.wait(15)
        fixture.until(lambda: private.call("thread/read", threadId=private.uid,
                                           includeTurns=False)["thread"]["status"]["type"] == phase)
        config.save(config.CONFIG, dict(always_on_top=False, local=dict(name="PC", providers=["codex"]),
                    vms=[dict(name="lab", ssh=VM, providers=["claude"])]))
        config.save(config.WINDOW, dict(x=40, y=40, width=500, alerts=False, always_on_top=False))
        book = journal.Journal()
        for uid in ids:
            row = remote.wait(owner.call("thread/read", threadId=uid, includeTurns=False), 7)["thread"]
            assert row["status"]["type"] == "idle"
            book.save((journal.node_key(None), "codex", uid, row["cwd"]), "PC", title="shared", stage="진행")
        cwd = private.call("thread/read", threadId=private.uid, includeTurns=False)["thread"]["cwd"]
        emit("cwd", normalized=(cwd != str(HOME)), same=Path(cwd).samefile(HOME))
        book.save((journal.node_key(None), "codex", private.uid, cwd), "PC", title="writer", stage="진행")
        book.save((journal.node_key(VM), "claude", "s300", "/lab"), "lab", title="remote", stage="진행")
        book.db.close()
        hidden = roster.Roster()
        key = roster.identity(None,"codex",ids[0])
        hidden.change({key:dict(hidden=True)})
        db = sqlite3.connect((Path(config.DATA)/"tasks.sqlite3").as_uri()+"?mode=ro", uri=True)
        expected = ["쉬는 중", "쉬는 중", "실행 중", states[state]]
        if baseline:
            # 0.4.0에는 독립 대화를 확인할 경로가 없다. 빈 관측을 그대로 누락으로 센다.
            expected[2] = ""
        start = time.monotonic()
        child = subprocess.Popen([str(Path(path).resolve())], cwd=HOME)
        try:
            hwnd = ctypes.c_void_p(fixture.until(lambda: measure.window(child.pid), 20))
            user = ctypes.WinDLL("user32")
            assert user.SetWindowTextW(hwnd, "dot-cat · 격리 시험 중 · 자동 종료")
            emit("startup", elapsed=round(time.monotonic()-start, 3))
            initial = [None]*4
            last = [""]*4
            n = misses = false = samples = 0
            due = flip = 0
            pending = start
            delays = []
            recoveries = []
            recovering = False
            while True:
                now = time.monotonic()
                elapsed = now-start
                if child.poll() is not None or not user.IsWindow(hwnd):
                    emit("interrupted", elapsed=round(elapsed, 3), code=child.poll(),
                         window=bool(user.IsWindow(hwnd)), samples=samples, misses=misses, local_mismatch=false)
                    raise AssertionError("시험 창이 먼저 닫혔습니다")
                actual = [r[0] for r in db.execute("SELECT last FROM tasks ORDER BY id")]
                if actual != last:
                    emit("change", t=round(elapsed, 3), actual=actual)
                    last = actual
                for i in range(4):
                    if expected[i] and actual[i] == expected[i] and initial[i] is None:
                        initial[i] = round(elapsed, 3)
                if not all(t for i,t in enumerate(initial) if expected[i]):
                    assert elapsed < 30, (initial, actual)
                elif not flip:
                    emit("ready", latency=initial)
                    user.ShowWindow(hwnd, 7)
                    flip = now+30
                    pending = None
                if flip and pending and actual == expected and not fault:
                    delay = round(now-pending, 3)
                    (recoveries if recovering else delays).append(delay)
                    emit("recovered" if recovering else "latency", elapsed=delay)
                    pending = None
                if flip and now >= flip and elapsed < seconds-15:
                    assert pending is None, actual
                    n += 1
                    state = list(states)[n % 3]
                    expected[-1] = states[state]
                    fault = recovering = n % 20 == 0
                    pending = now
                    flip += 30
                    emit("stimulus", t=round(elapsed, 3), expected=expected[-1], cut=fault)
                if flip:
                    samples += 1
                    misses += sum(not s or "목록 이탈" in s for s in actual)
                    false += sum(a != b for a, b in zip(actual[:3], expected[:3]))
                if elapsed >= due:
                    assert roster.Roster().entries[key]["hidden"]
                    assert set(remote.wait(owner.call("thread/loaded/list"), 7)["data"]) == set(ids)
                    assert private.child.poll() is None
                    assert private.call("thread/read", threadId=private.uid, includeTurns=False)["thread"]["status"]["type"] == phase
                    assert user.SendMessageTimeoutW(hwnd, 0, 0, 0, 2, 3000, None)
                    emit("resources", t=round(elapsed, 3), asks=queries, payload=payload,
                         turn_wal=(HOME/".codex/thread_history_1.sqlite-wal").is_file(), **footprint.tree(child.pid))
                    due += 60
                if flip and elapsed > seconds+max(filter(None, initial)):
                    break
                time.sleep(.2 if pending else 1)
            emit("monitor", elapsed=round(elapsed, 3), samples=samples, misses=misses,
                 local_mismatch=false, changes=len(delays), peak=max(delays, default=0), recoveries=recoveries)
            assert queries > seconds/4 and len(fixture.requests) == 1
            if stream and not baseline:
                then = time.monotonic()
                Streaming.respond_now.set()
                fixture.until(lambda: private.call("thread/read", threadId=private.uid,
                                                   includeTurns=False)["thread"]["status"]["type"] == "idle")
                fixture.until(lambda: db.execute("SELECT last FROM tasks ORDER BY id").fetchall()[2][0] == "응답 종료")
                emit("finished", elapsed=round(time.monotonic()-then, 3))
            assert db.execute("pragma integrity_check").fetchone()[0] == "ok"
            user.ShowWindow(hwnd, 4)
            time.sleep(1.5)
            assert user.IsWindowVisible(hwnd)
            assert user.PostMessageW(hwnd, 0x10, 0, 0)
            assert child.wait(timeout=12) == 0
            emit("end", elapsed=round(elapsed, 3), samples=samples, misses=misses, local_mismatch=false,
                 changes=len(delays), peak=max(delays, default=0), recoveries=recoveries, queries=queries)
            assert misses == (samples if baseline else 0) and not false and pending is None
        finally:
            Streaming.respond_now.set()
            db.close()
            if child.poll() is None:
                child.kill()
                child.wait()


if __name__ == "__main__":
    run(sys.argv[1], int(sys.argv[2]), "--stream" in sys.argv[3:], "--baseline" in sys.argv[3:])
