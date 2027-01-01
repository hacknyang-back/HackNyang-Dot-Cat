"""같은 임시 홈에 실제 Codex unix://와 stdio://를 함께 띄운다. 응답은 루프백 전용."""
import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import safe
import codex_check as fixture
import codex_history
import codex_rpc
import remote
import sender
from codex_provider import Codex

HOME = Path(safe.HOME)


class Standalone:
    def __init__(self, exe):
        self.child = subprocess.Popen([exe, "app-server", "--listen", "stdio://"], cwd=HOME, stdin=-1, stdout=-1,
                                      stderr=-3, creationflags=subprocess.CREATE_NO_WINDOW)
        self.number = 0

    def call(self, method, **params):
        self.number += 1
        message = dict(id=self.number, method=method, params=params)
        self.child.stdin.write(json.dumps(message).encode()+b"\n")
        self.child.stdin.flush()
        for line in self.child.stdout:
            packet = json.loads(line)
            if packet.get("id") == self.number and "method" not in packet:
                assert "result" in packet, method
                return packet["result"]
        raise ConnectionError(method)

    def start(self):
        self.call("initialize", clientInfo=dict(name="dotcat_test", version="1.0"))
        self.child.stdin.write(b'{"method":"initialized"}\n')
        thread = self.call("thread/start", cwd=str(HOME))["thread"]
        self.uid = thread["id"]
        self.call("turn/start", threadId=self.uid, input=[dict(type="text", text="isolated")])
        return self.uid

    def close(self):
        if self.child.poll() is None:
            self.child.terminate()
        self.child.wait(timeout=10)


@contextmanager
def servers(handler=fixture.Fixture):
    exe = codex_rpc.executable(shutil.which("codex.cmd") or shutil.which("codex.exe"))
    for key in list(os.environ):
        if key.upper().startswith(("OPENAI", "CODEX_", "ANTHROPIC", "CLAUDE_CODE_OAUTH")):
            del os.environ[key]
    home = HOME/".codex"
    home.mkdir()
    os.environ["CODEX_HOME"] = str(home)
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        (home/"config.toml").write_text(f'''model_provider = "dotcat_test"
model = "test"
[model_providers.dotcat_test]
name = "test"
base_url = "http://127.0.0.1:{server.server_port}/v1"
wire_api = "responses"
request_max_retries = 0
stream_max_retries = 0
''')
        shared = subprocess.Popen([exe, "app-server", "--listen", "unix://"], cwd=HOME, stdin=-3, stdout=-3,
                                  stderr=-3, creationflags=subprocess.CREATE_NO_WINDOW)
        owner = private = None
        try:
            fixture.until((home/"app-server-control/app-server-control.sock").exists)
            owner, ids = remote.wait(fixture.start_pair(exe), 20)
            private = Standalone(exe)
            uid = private.start()
            assert set(remote.wait(owner.call("thread/loaded/list"), 8)["data"]) == set(ids)
            assert uid not in ids
            yield ids, private, owner
        finally:
            fixture.release.set()
            if private:
                private.close()
            if owner:
                remote.wait(owner.close(), 5)
            shared.terminate()
            shared.wait(timeout=10)
            server.shutdown()


def check():
    with servers() as (ids, private, owner):
        uid = private.uid
        assert fixture.requested.wait(8)
        client = Codex("lab", None, lambda: None)

        def current():
            rows = client.ask()
            assert len(rows) == len({s.talk for s in rows})
            assert set(ids) <= {s.talk for s in rows}
            return next((s for s in rows if s.talk == uid), None)

        try:
            target = fixture.until(current)
            assert target.state == "running" and target.latest[1] == "inProgress", target
            assert sender.why_not(target) == "writer"
            assert client.send(target, "blocked") == "target"
            assert len(fixture.requests) == 1
            print("shared 2 + independent 1, inProgress, no queue", flush=True)
            fixture.release.set()
            fixture.until(lambda: current().latest[1] == "completed")
            assert private.call("thread/read", threadId=uid, includeTurns=False)["thread"]["status"]["type"] == "idle"
            print("completed", flush=True)
            started = time.monotonic()
            private.close()
            fixture.until(lambda: current() is None)
            print("writer released", round(time.monotonic()-started, 3), flush=True)
            assert len(fixture.requests) == 1
        finally:
            client.close()


if __name__ == "__main__":
    check()
