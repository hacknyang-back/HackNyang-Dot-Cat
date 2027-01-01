"""모의 HTTP 모델, 실제 Windows Claude와 Codex, 실제 Tk. 실사용 홈·외부 API를 쓰지 않는다."""
import ctypes
import http.server
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time

import safe
import demo
import doorbell
import fake_node
import mixed
import sender
import sessions


class ClaudeModel(http.server.BaseHTTPRequestHandler):
    ready = threading.Event()
    release = threading.Event()

    def log_message(self, *_):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.ready.set()
        self.release.wait(30)
        self.send_error(400)


def run():
    for key in list(os.environ):
        if key.upper().startswith(("CLAUDE", "ANTHROPIC")):
            del os.environ[key]
    with mixed.servers() as (ids, private, owner), http.server.ThreadingHTTPServer(("127.0.0.1",0), ClaudeModel) as api:
        threading.Thread(target=api.serve_forever, daemon=True).start()
        os.environ.update(ANTHROPIC_API_KEY="fixture", ANTHROPIC_BASE_URL=f"http://127.0.0.1:{api.server_port}",
                          CLAUDE_CONFIG_DIR=str(mixed.HOME/".claude"), DISABLE_AUTOUPDATER="1",
                          CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
        fake_node.start()
        started = time.monotonic()
        app = demo.load_app().App(dict(always_on_top=False, local=dict(every=1),
                 vms=[dict(name="lab", ssh=fake_node.address("one"), every=1, providers=["claude"])]))
        app.alerts.set(False)
        child = None

        def wait_for(check):
            mixed.fixture.until(lambda: app.root.update() or check(), 20)
            return round(time.monotonic()-started,3)

        def displayed():
            return {s.talk:s for s in app.seats.values()}

        try:
            expected = {*ids,private.uid,"s201"}
            first = wait_for(lambda: set(displayed()) == expected)
            print("four visible", first, flush=True)
            assert len(app.seats) == 4
            target = displayed()[private.uid]
            assert target.block == "writer" and sender.why_not(target)
            assert target.cwd == str(mixed.HOME)
            diag = app.diagnostics()
            report = diag.report(True)
            assert not any(value in report for value in [str(mixed.HOME),*ids,private.uid,"127.0.0.1"])
            diag.root.destroy()
            started = time.monotonic()
            app.root.withdraw()
            child = subprocess.Popen([shutil.which("claude"), "-p", "isolated", "--model", "haiku", "--tools", "",
                                      "--setting-sources", ""], cwd=safe.HOME, stdin=-3, stdout=-3, stderr=-3,
                                     creationflags=subprocess.CREATE_NO_WINDOW)
            assert ClaudeModel.ready.wait(12)
            elapsed = wait_for(lambda: any(s.pid == child.pid and s.state == "busy" for s in app.cats()))
            assert len(app.seats) == 4 and len(app.cats()) == 5
            print("real Claude busy while hidden", elapsed, flush=True)
            app.come_forward = app.root.deiconify
            assert ctypes.windll.user32.PostMessageW(ctypes.c_void_p(app.bell.window), doorbell.TRAY, 0,
                                                    doorbell.WM_LBUTTONUP)
            wait_for(lambda: app.root.winfo_viewable() and len(app.seats)==5)
            assert len(displayed()) == 5
            print("tray restore, five visible", flush=True)
            ClaudeModel.release.set()
            mixed.fixture.release.set()
            child.wait(timeout=15)
            started = time.monotonic()
            elapsed = wait_for(lambda: set(displayed()) == expected and len(app.seats) == 4)
            print("Claude exit", elapsed, flush=True)
            started = time.monotonic()
            private.close()
            elapsed = wait_for(lambda: len(app.seats) == 3 and private.uid not in displayed())
            assert set(displayed()) == {*ids,"s201"}
            assert len(mixed.fixture.requests) == 1
            print("Codex exit", elapsed, flush=True)
        finally:
            ClaudeModel.release.set()
            app.quit()
            if child and child.poll() is None:
                child.terminate()
                child.wait(timeout=10)
            api.shutdown()


if __name__ == "__main__":
    run()
