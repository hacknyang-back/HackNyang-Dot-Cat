"""GitHub Ubuntu에서만. 실제 stdio Codex의 보조 감지를 SSH를 통해 확인한다."""
import base64
import hashlib
import http.server
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time

if not os.environ.get("GITHUB_ACTIONS") or sys.platform != "linux" or not __debug__:
    sys.exit("격리된 Ubuntu CI에서만 실행하세요.")

URL = "https://registry.npmjs.org/@openai/codex/-/codex-0.180.0-linux-x64.tgz"
DIGEST = "J4NDVus5omTCK+onN+a8KFUcXmP2ddc3FB/FPikrGQfIU5eJyMZ/5gu5bvp49+9pbbvx2YwO6VDMqmT+arcyQg=="
started, release = threading.Event(), threading.Event()


def install(folder):
    archive = folder/"codex.tgz"
    subprocess.run(["curl", "--fail", "--silent", "--show-error", "--retry", "2", "--max-time", "90",
                    "--output", archive, URL], check=True)
    with archive.open("rb") as stream:
        assert hashlib.file_digest(stream, "sha512").digest() == base64.b64decode(DIGEST)
    exe = folder/"codex"
    with tarfile.open(archive) as package:
        item, = [f for f in package if f.isfile() and f.name.endswith("/codex")]
        with package.extractfile(item) as data, exe.open("wb") as target:
            shutil.copyfileobj(data, target)
    exe.chmod(0o700)
    return exe


class Model(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        started.set()
        release.wait(25)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        item = dict(type="message", role="assistant", id="m", phase="final_answer",
                    content=[dict(type="output_text", text="ok")])
        for event, payload in [
            ("response.created", dict(response=dict(id="r"))),
            ("response.output_item.done", dict(output_index=0, item=item)),
            ("response.completed", dict(response=dict(id="r", status="completed", output=[item]))),
        ]:
            line = json.dumps(dict(type=event, **payload))
            self.wfile.write(f"event: {event}\ndata: {line}\n\n".encode())


def check(folder, server):
    exe = install(folder)
    home = folder/".codex"
    home.mkdir()
    (home/"config.toml").write_text(f'''model_provider = "test"
model = "fixture"
[model_providers.test]
name = "test"
base_url = "http://127.0.0.1:{server.server_port}/v1"
wire_api = "responses"
request_max_retries = 0
stream_max_retries = 0
''')
    env = dict(PATH="/usr/bin:/bin", HOME=str(folder), CODEX_HOME=str(home))
    print(subprocess.check_output([exe, "--version"], env=env).decode().strip(), flush=True)
    child = subprocess.Popen([exe, "app-server", "--listen", "stdio://"], cwd=folder, env=env,
                             stdin=-1, stdout=-1, stderr=-3)
    def call(number, method, **params):
        child.stdin.write(json.dumps(dict(method=method, id=number, params=params)).encode()+b"\n")
        child.stdin.flush()
        for line in child.stdout:
            msg = json.loads(line)
            if msg.get("id") == number and "method" not in msg:
                assert "result" in msg, method
                return msg["result"]
        raise ConnectionError(method)

    def via_ssh(expected):
        command = shlex.join(["env", "CODEX_HOME="+str(home), "python3", "-I", "-X", "utf8", "-", "--writers", "0"])
        for _ in range(8):
            data = json.loads(subprocess.check_output(["ssh", "-o", "BatchMode=yes", "localhost", command],
                              input=Path("codex_history.py").read_bytes(), timeout=8))
            if expected is None and data["held"] == 0 and not data["rows"]:
                return
            if expected and any(row[0] == uid and row[1] == str(folder) and row[3] == expected for row in data["rows"]):
                print("Ubuntu SSH", expected, flush=True)
                return
            time.sleep(.4)
        raise AssertionError((expected, data["held"], len(data["rows"])))

    try:
        call(1, "initialize", clientInfo=dict(name="dotcat_test", version="1"))
        child.stdin.write(b'{"method":"initialized"}\n')
        uid = call(2, "thread/start", cwd=str(folder))["thread"]["id"]
        call(3, "turn/start", threadId=uid, input=[dict(type="text", text="isolated")])
        assert started.wait(12)
        via_ssh("inProgress")
        release.set()
        via_ssh("completed")
        assert call(4, "thread/read", threadId=uid, includeTurns=False)["thread"]["status"]["type"] == "idle"
    finally:
        release.set()
        child.terminate()
        child.wait(timeout=10)
    via_ssh(None)
    print("Ubuntu SSH writer released PASS")


with tempfile.TemporaryDirectory() as temp, http.server.ThreadingHTTPServer(("127.0.0.1",0), Model) as api:
    threading.Thread(target=api.serve_forever, daemon=True).start()
    try:
        check(Path(temp), api)
    finally:
        api.shutdown()
