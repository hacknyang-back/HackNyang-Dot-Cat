"""설치된 Codex의 로컬 IPC 통합 시험. 새 홈에서만 동작한다.

실제 App Server 두 대화와 루프백 모의 Responses API를 사용한다.
"""
import asyncio
from dataclasses import replace
import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import safe
import config
import codex_rpc
import remote
import fake_node
import demo
import sessions
from codex_provider import Codex

HOME = Path(safe.HOME)
WORDS = " 첫 글 한글 👋\n두 번째 \"$(echo %PATH%)\" &|<>\t" + "여러 줄\n"*800
NEXT = "다음 일\n완료"
release = threading.Event()
requested = threading.Event()
requests = []


class Fixture(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        if not self.path.endswith("/responses"):
            return self.send_error(404)
        requests.append(1)
        n = len(requests)
        requested.set()
        if n == 1:
            release.wait(30)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        message = dict(type="message", id=f"msg-{n}", role="assistant", phase="final_answer",
                       content=[dict(type="output_text", text=f"시험 답변 {n}")])
        for event, payload in [
            ("response.created", dict(response=dict(id=f"r{n}"))),
            ("response.output_item.done", dict(output_index=0, item=message)),
            ("response.completed", dict(response=dict(id=f"r{n}", status="completed", output=[message]))),
        ]:
            line = json.dumps(dict(type=event, **payload))
            self.wfile.write(f"event: {event}\ndata: {line}\n\n".encode())


def until(fn, seconds=15):
    end = time.monotonic()+seconds
    while time.monotonic() < end:
        if result := fn():
            return result
        time.sleep(.15)
    raise TimeoutError(fn)


async def start_pair(exe):
    owner = codex_rpc.Proxy(lambda: None)
    await owner.open(None, exe)
    assert Path(os.environ["CODEX_HOME"]).parent == HOME
    assert owner.version == "0.180.0"
    assert (await owner.call("thread/loaded/list"))["data"] == []
    codex_rpc.METHODS.update({"thread/start", "hooks/list"})
    try:
        info = (await owner.call("hooks/list", cwds=[str(HOME)]))["data"][0]
        print("격리된 Codex 훅", [(h["eventName"], h["trustStatus"]) for h in info["hooks"]], flush=True)
        ids = [(await owner.call("thread/start", cwd=str(HOME)))["thread"]["id"] for _ in range(2)]
    finally:
        codex_rpc.METHODS.remove("thread/start")
        codex_rpc.METHODS.remove("hooks/list")
    return owner, ids


def remote_fixture(exe):
    """실제 SSH 연결과 원격 채널을 쓴다. Linux 셸만 Windows 시험용 프록시로 대체한다."""

    async def relay(process):
        if "claude --version" in process.command:
            process.stdout.write(b"2.1.358 (Claude Code)\n")
            return process.exit(0)
        if "codex --version" in process.command:
            process.stdout.write(b"codex-cli 0.180.0\nsocket\n")
            return process.exit(0)
        if not process.command.endswith("exec codex app-server proxy"):
            assert "claude agents" in process.command
            process.stdout.write(b"===\n")
            async for _ in process.stdin:
                process.stdout.write(json.dumps(fake_node.MANY).encode()+b"\n--- 0\n===\n")
            return process.exit(0)
        child = await asyncio.create_subprocess_exec(exe, "app-server", "proxy", cwd=HOME,
                                                     stdin=-1, stdout=-1, stderr=-3)

        async def copy(source, target):
            while part := await source.read(65536):
                target.write(part)
                await target.drain()

        tasks = [asyncio.create_task(copy(src, dest)) for src, dest in
                 [(process.stdin, child.stdin), (child.stdout, process.stdout)]]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                if task.exception() and not isinstance(task.exception(), (remote.asyncssh.Error, ConnectionError)):
                    raise task.exception()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if child.returncode is None:
                child.terminate()
            await child.wait()
            process.close()

    fake_node.start(relay, encoding=None)
    node = remote.Node("ssh", fake_node.address("ok"))
    assert len(node.ask()) == 4
    return node


def ui_check(ids):
    # Claude는 모의 응답. Codex는 실제 proxy와 서버.
    original = sessions.ask_here
    sessions.ask_here = lambda machine: sessions.parse(machine, json.dumps(fake_node.MANY))
    vms = [{"name": "VM", "ssh": fake_node.address("ok"), "every": 1},
           {"name": "OFF", "ssh": fake_node.address("down"), "every": 1}]
    app = demo.load_app().App(dict(always_on_top=False, local=dict(every=1), vms=vms))
    try:
        def wait_for(check):
            until(lambda: app.root.update() or check())

        wait_for(lambda: len(app.trackers["VM"].cats) == 6 and len(app.trackers["내 PC"].cats) == 6
                 and any(s.state == "lost" for s in app.trackers["OFF"].cats.values()))
        app.engine.set("Codex")
        app.scope.set("Windows")
        app.redraw()
        assert len(app.seats) == 2
        assert app.root.title() == f"dot-cat {config.VERSION}"
        fresh = next(s for s in app.visible() if s.talk == ids[1])
        app.open(fresh)
        empty = app.windows[fresh.machine, fresh.key]
        wait_for(lambda: not empty.reading)
        assert empty.when["text"] == "아직 답이 없어요. 첫 글을 보내 보세요", empty.when["text"]
        empty.loaded(None, "시험용 오류")
        assert empty.when["text"].startswith("읽지 못했어요")
        app.trackers[fresh.machine].cats[fresh.key] = replace(fresh, state="busy")
        empty.refresh()
        assert empty.send_button["text"] == "보내기 (지금 일 끝나면 시작)"
        app.trackers[fresh.machine].cats[fresh.key] = fresh
        empty.close()
        assert {s.provider for s in app.trackers["VM"].cats.values()} == {"claude", "codex"}
        print("Windows와 SSH 혼합 표시, 오프라인 노드 격리 확인", flush=True)
        cat = next(s for s in app.visible() if s.talk == ids[0])
        app.open(cat)
        win = app.windows[cat.machine, cat.key]
        wait_for(lambda: not win.reading)
        assert win.answers[-1][0] == "시험 답변 2"
        # 이 VM의 연결만 끊어도 호스트는 계속 동작해야 한다.
        vm = app.watchers["VM"].node
        old = vm.connection
        remote.LOOP.call_soon_threadsafe(old.abort)
        win.text.insert("1.0", NEXT)
        win.send()
        wait_for(lambda: not app.receipts and not app.sending)
        assert win.text.get("1.0", "end-1c") == ""
        wait_for(lambda: len(requests) == 3 and win.session().latest != cat.latest)
        win.load()
        wait_for(lambda: not win.reading)
        assert win.answers[-1][0] == "시험 답변 3"
        wait_for(lambda: vm.connection and vm.connection is not old and
                 len([s for s in app.trackers["VM"].cats.values() if s.state != "lost"]) == 6 and
                 any(s.talk == ids[0] and s.latest == win.session().latest for s in app.trackers["VM"].cats.values()))
        print("SSH 단절 뒤 재접속, 새 턴 동기화 확인", flush=True)
        print("실제 Tk 답변 창 · AI 필터 · 보내기 · 시작 확인 · 새로고침", flush=True)
    finally:
        app.quit()
        sessions.ask_here = original


def exe_check(path):
    """포장된 GUI와 전용 proxy의 생명 주기를 확인한다."""
    import config
    import ctypes
    import measure
    import realwindow

    assert Path(config.CONFIG).is_relative_to(HOME)
    config.save(config.CONFIG, dict(always_on_top=False, local=dict(providers=["codex"])))
    child = subprocess.Popen([Path(path).resolve()], cwd=HOME)
    try:
        hwnd = until(lambda: measure.window(child.pid))
        # 먼저 보이는 codex.exe는 --version일 수 있다. 두 번 연속 남은 자식만 고른다.
        seen = set()

        def persistent():
            now = {pid for pid, (parent, name) in realwindow._processes().items()
                   if parent == child.pid and name.lower()=="codex.exe"}
            overlap = seen & now
            if seen-now:
                print("단기 Codex 자식 종료", len(seen-now), flush=True)
            seen.clear()
            seen.update(now)
            return next(iter(overlap), None)

        proxy = until(persistent)
        time.sleep(5)
        assert measure.window(child.pid) == hwnd, "창이 닫혔거나 바뀜"
        assert proxy in realwindow._processes(), "공유 proxy 종료"
        assert len(requests) == 4
        ctypes.windll.user32.PostMessageW(ctypes.wintypes.HWND(hwnd), 0x10, 0, 0)
        assert child.wait(timeout=10) == 0
        until(lambda: proxy not in realwindow._processes())
        print("EXE 단독 Codex 감시, 창과 전용 프록시 종료 확인", flush=True)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()


def main():
    exe = codex_rpc.executable(shutil.which("codex.cmd") or shutil.which("codex.exe"))
    assert exe.lower().endswith(".exe")
    if os.environ.get("DOTCAT_TEST_NPM") == "1":
        # npm과 node가 PATH에 없는 GUI 환경. 실제 설치 폴더에 쓰지 않는다.
        root = Path(os.environ["APPDATA"])/"npm"
        assert root.is_relative_to(HOME)
        native = (root/"node_modules/@openai/codex/node_modules/@openai/codex-win32-x64"
                  /"vendor/x86_64-pc-windows-msvc/bin/codex.exe")
        native.parent.mkdir(parents=True)
        shutil.copyfile(exe, native)
        (root/"codex.cmd").write_text("@exit /b 1")
        os.environ["PATH"] = os.path.join(os.environ["SystemRoot"], "System32")
        assert not any(shutil.which(k) for k in ("codex.exe", "codex.cmd", "node.exe"))
        print("npm PATH 없음 · 임시 APPDATA 시험", flush=True)
    for key in list(os.environ):
        if key.upper().startswith(("OPENAI", "CODEX_", "ANTHROPIC")):
            del os.environ[key]
    home = HOME/".codex"
    home.mkdir()
    os.environ["CODEX_HOME"] = str(home)
    group = [{"hooks": [{"type": "command", "command": "echo dotcat-isolated-test"}]}]
    (home/"hooks.json").write_text(json.dumps({"hooks": {k:group for k in
                                  ("SessionStart", "PermissionRequest", "UserPromptSubmit", "Stop", "Interrupt", "SessionEnd")}}))
    server = http.server.ThreadingHTTPServer((fake_node.LOOPBACK, 0), Fixture)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    (home/"config.toml").write_text(f'''model_provider = "dotcat_test"
model = "test"
[model_providers.dotcat_test]
name = "test"
base_url = "http://{fake_node.LOOPBACK}:{server.server_port}/v1"
wire_api = "responses"
request_max_retries = 0
stream_max_retries = 0
''')
    process = subprocess.Popen([exe, "app-server", "--listen", "unix://"], cwd=HOME, stdin=-3, stdout=-3, stderr=-3)
    client = Codex("시험", None, lambda: None)
    owner = vm = node = None
    try:
        until((home/"app-server-control/app-server-control.sock").exists)
        owner, ids = remote.wait(start_pair(exe), 20)

        def first():
            rows = {s.talk:s for s in client.ask()}
            assert set(rows) == set(ids)
            return rows[ids[0]]

        assert not client.read(first()).answers
        remote.wait(client.rpc.close(), 5)
        assert first().state == "idle"
        print("공유 대화 2개 · 로컬 proxy 재연결 확인", flush=True)
        print("첫 글 전의 대화 확인", flush=True)
        assert not requests
        assert client.send(first(), WORDS) == "queued"
        assert requested.wait(10), first()
        assert first().state == "busy"
        until(lambda: first() and client.confirmed)
        print("첫 작업 시작 확인", client.confirmed, flush=True)
        node = remote_fixture(exe)
        connection = node.connection
        vm = Codex("ssh", node, lambda: None)
        target = next(s for s in vm.ask() if s.talk == ids[0])
        assert target.state == "busy"
        assert vm.send(target, "취소할 글") == "queued"
        mid = next(iter(vm.receipts))[1]
        assert remote.wait(vm.cancel(target, mid), 10)
        assert not remote.wait(owner.call("thread/queue/list", threadId=ids[0]), 5)["data"]
        print("잘못된 작업 중단 없이 대기 중인 글만 취소", flush=True)
        assert vm.send(target, "원래 CLI에서 삭제할 예약") == "queued"
        external = next(iter(vm.receipts))[1]
        entry, = remote.wait(owner.call("thread/queue/list", threadId=ids[0]), 5)["data"]
        assert entry["clientUserMessageId"] == external
        assert remote.wait(owner.call("thread/queue/delete", threadId=ids[0], queuedSubmissionId=entry["id"]),5)["deleted"]
        assert not remote.wait(vm.release_missing(target,external),10)
        assert vm.send(target, NEXT) == "pending"
        missing = vm
        vm = Codex("ssh", node, lambda: None)
        assert vm.ask()
        assert vm.send(target, NEXT) == "queued"
        saved = dict(vm.receipts)
        vm.close()
        vm = Codex("ssh", node, lambda: None)
        vm.receipts.update(saved)
        assert vm.ask()
        assert connection is node.connection
        queued = remote.wait(owner.call("thread/queue/list", threadId=ids[0]), 5)["data"]
        assert len(queued) == 1 and queued[0]["input"][0]["text"] == NEXT
        assert not remote.wait(owner.call("thread/queue/list", threadId=ids[1]), 5)["data"]
        assert len(requests) == 1
        print("작업 중 예약 확인", flush=True)
        release.set()
        until(lambda: len(requests) == 2 and first().state == "idle" and vm.ask() and vm.confirmed)
        try:
            idle = next(s for s in missing.ask() if s.talk==ids[0])
            assert remote.wait(missing.release_missing(idle,external),10)
            assert not missing.receipts and len(requests)==2
            print("외부 삭제 뒤 활동 중 잠금 유지, 대조 후 해제, 재전송 없음",flush=True)
        finally:
            missing.close()
        data = remote.wait(owner.call("thread/turns/list", threadId=ids[0], itemsView="full", limit=2), 6)["data"]
        assert [i["content"][0]["text"] for turn in data for i in turn["items"]
                if i["type"] == "userMessage"] == [NEXT, WORDS]
        reading = client.read(first())
        assert vm.read(target).answers == reading.answers
        assert connection is node.connection
        print("SSH 프록시, Claude와 연결 재사용, 원격 답변 확인", flush=True)
        vm.close()
        node.close()
        assert [text for text, _ in reading.answers] == ["시험 답변 1", "시험 답변 2"], reading
        print("전송 원문, 예약 시작, 마지막 답변, 다른 UUID 격리 확인", flush=True)
        client.close()
        ui_check(ids)
        # CLI 자체 비교 시험. 명령줄에는 시험용 고정 문자열만 넣는다.
        done = subprocess.run([exe, "queue", "--remote", "unix://", "--thread", ids[1],
                               "--message", "dotcat-constant-test"], cwd=HOME, capture_output=True, timeout=12)
        assert done.returncode == 0, done.returncode
        until(lambda: len(requests) == 4)
        print("codex queue --remote unix:// 시험 확인", flush=True)
        if len(sys.argv) == 2:
            exe_check(sys.argv[1])
        time.sleep(1.5)
        assert process.poll() is None
        assert set(remote.wait(owner.call("thread/loaded/list"), 6)["data"]) == set(ids)
    finally:
        release.set()
        if not client.stopped:
            client.close()
        if vm and not vm.stopped:
            vm.close()
        if node:
            node.close()
        if owner:
            remote.wait(owner.close(), 5)
        process.terminate()
        process.wait(timeout=5)
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
