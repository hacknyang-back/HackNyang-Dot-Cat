"""Actual Claude CLI, disposable settings and loopback model. Store no hook payloads."""
import http.server
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
import uuid

import safe

HOME = Path(safe.HOME)
EVENTS = ("SessionStart","UserPromptSubmit","PermissionRequest","Stop","Interrupt","SessionEnd","StopFailure")


class Model(http.server.BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length",0)))
        self.send_response(200)
        self.send_header("Content-Type","text/event-stream")
        self.end_headers()
        for event in [
            dict(type="message_start",message=dict(id="msg_fixture",type="message",role="assistant",
                    content=[],model="claude-haiku-4-5",stop_reason=None,stop_sequence=None,
                    usage=dict(input_tokens=1,output_tokens=0))),
            dict(type="content_block_start",index=0,content_block=dict(type="text",text="")),
            dict(type="content_block_delta",index=0,delta=dict(type="text_delta",text="OK")),
            dict(type="content_block_stop",index=0),
            dict(type="message_delta",delta=dict(stop_reason="end_turn",stop_sequence=None),usage=dict(output_tokens=1)),
            dict(type="message_stop")]:
            self.wfile.write(("event: "+event["type"]+"\ndata: "+json.dumps(event)+"\n\n").encode())


def run():
    assert Path(os.environ["CLAUDE_CONFIG_DIR"]).parent == HOME
    marker = HOME/"marker.py"
    marker.write_text("""import sys, json
from pathlib import Path
data=json.load(sys.stdin)
if data.get("session_id")==sys.argv[1] and not data.get("agent_id"):
    event=data.get("hook_event_name")
    if event in sys.argv[2:]:
        with Path(__file__).with_name("events").open("a") as stream:
            stream.write(event+"\\n")
""",encoding="utf8")
    with http.server.ThreadingHTTPServer(("127.0.0.1",0),Model) as server:
        threading.Thread(target=server.serve_forever,daemon=True).start()
        env = dict(os.environ, ANTHROPIC_API_KEY="fixture",
                   ANTHROPIC_BASE_URL=f"http://127.0.0.1:{server.server_port}")
        for enabled in (False,True,True,False):
            session = str(uuid.uuid4())
            event_file = HOME/"events"
            event_file.write_text("")
            cmd = f'"{Path(sys.executable).as_posix()}" "{marker.as_posix()}" {session} '+" ".join(EVENTS)
            group = [{"hooks":[dict(type="command",command=cmd,timeout=3)]}]
            settings = HOME/"fixture.json"
            settings.write_text(json.dumps(dict(hooks={k:group for k in EVENTS}) if enabled else {}))
            started = time.perf_counter()
            result = subprocess.run([shutil.which("claude"),"-p","fixture","--session-id",session,
                                    "--setting-sources","","--settings",str(settings),"--tools","","--model","haiku"],
                                    stdin=-3,capture_output=True,cwd=HOME,env=env,timeout=40)
            print(enabled,result.returncode,round(time.perf_counter()-started,3),
                  "OK" in result.stdout.decode(errors="ignore"),event_file.read_text().splitlines(),flush=True)
        server.shutdown()


if __name__=="__main__":
    run()
