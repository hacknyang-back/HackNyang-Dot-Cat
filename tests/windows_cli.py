"""실제 Windows Codex TUI --no-daemon과 같은 폴더의 공유 대화 두 개. 모델은 루프백이다."""
import os
import shutil
import sqlite3
import subprocess
import threading
import time
from contextlib import contextmanager

import safe
import codex_rpc
import mixed
import remote
import sender
from codex_provider import Codex
from mixed import HOME, fixture


class Slow(fixture.Fixture):
    finish_turns = threading.Event()
    closed = 0

    def do_POST(self):
        try:
            super().do_POST()
        except ConnectionError:
            # CLI가 네 번째 요청 외에 별도 요청을 내고 먼저 닫을 수 있다.
            # HTTP 개수와 별도로 대상 세 턴이 모두 진행 중인지 verify()에서 검사한다.
            Slow.closed += 1

    def end_headers(self):
        super().end_headers()
        # mixed의 최초 stdio 확인만 바로 끝내고, 나머지는 확인할 때까지 유지한다.
        if len(fixture.requests) > 1:
            while not self.finish_turns.wait(2):
                self.wfile.write(b': ping\n\n')
                self.wfile.flush()


@contextmanager
def active():
    if not __debug__:
        raise RuntimeError("검사가 필요합니다")
    fixture.release.set()
    with mixed.servers(Slow) as (ids, private, owner):
        assert fixture.requested.wait(15)
        fixture.until(lambda: private.call("thread/read", threadId=private.uid,
                                           includeTurns=False)["thread"]["status"]["type"] == "idle")
        private.close()
        assert len(fixture.requests) == 1
        settings = HOME/".codex/config.toml"
        assert HOME == HOME.resolve() and os.environ["CODEX_HOME"] == str(settings.parent)
        settings.write_text("check_for_update_on_startup = false\n" + settings.read_text() + f"""
[projects.'{HOME}']
trust_level = "trusted"
[analytics]
enabled = false
[features]
in_app_updates = false
daemon_updates = false
[windows]
sandbox = "unelevated"
""")
        # 공유 서버의 소유자만 시험 턴을 만든다. 감시기에는 메서드를 열지 않는다.
        codex_rpc.METHODS.add("turn/start")
        try:
            for uid in ids:
                remote.wait(owner.call("turn/start", threadId=uid, input=[dict(type="text", text="test")]), 10)
        finally:
            codex_rpc.METHODS.remove("turn/start")
        exe = codex_rpc.executable(shutil.which("codex.cmd") or shutil.which("codex.exe"))
        si = subprocess.STARTUPINFO()
        si.dwFlags = subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = subprocess.SW_HIDE
        child = subprocess.Popen([exe,"--no-daemon","--sandbox","read-only","--no-alt-screen","synthetic"],
                                 cwd=HOME, env=dict(os.environ, TERM="xterm-256color", NO_COLOR="1"),
                                 creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=si)
        def cli():
            db = sqlite3.connect((settings.parent/"state_5.sqlite").as_uri()+"?mode=ro", uri=True)
            try:
                return db.execute("SELECT id FROM threads WHERE source='cli' AND thread_source='user'").fetchall()
            finally:
                db.close()

        try:
            fixture.until(lambda: len(fixture.requests) >= 4 and cli(), 25)
            (uid,), = cli()

            def in_progress():
                db = sqlite3.connect((settings.parent/"thread_history_1.sqlite").as_uri()+"?mode=ro", uri=True)
                try:
                    return db.execute("""SELECT status FROM thread_turns WHERE thread_id=?
                                         ORDER BY rollout_ordinal DESC LIMIT 1""", (uid,)).fetchone() == ("inProgress",)
                finally:
                    db.close()

            fixture.until(in_progress)

            def verify():
                assert child.poll() is None, child.returncode
                print("local requests", len(fixture.requests), "closed", Slow.closed, flush=True)
                assert len(fixture.requests) - Slow.closed >= 4 and in_progress()
                assert set(remote.wait(owner.call("thread/loaded/list"), 7)["data"]) == set(ids)
                assert uid not in ids
                for shared in ids:
                    thread = remote.wait(owner.call("thread/read", threadId=shared, includeTurns=False), 7)
                    assert thread["thread"]["status"]["type"] == "active"
            verify()
            yield [*ids, uid], verify
        finally:
            Slow.finish_turns.set()
            time.sleep(1)
            if child.poll() is None:
                child.terminate()
            child.wait(timeout=10)


if __name__ == "__main__":
    with active() as (targets, verify):
        client = Codex("lab", None, lambda: None)
        try:
            def detected():
                cats = client.ask()
                if len(cats) == 3:
                    assert {s.talk for s in cats} == set(targets)
                    assert sum(s.state == "busy" for s in cats) == 2
                    extra, = [s for s in cats if s.talk == targets[-1]]
                    assert sender.why_not(extra) == "writer"
                    return extra.latest and extra.latest[1] == "inProgress"
            fixture.until(detected)
            verify()
            print("Windows CLI --no-daemon + shared 2, all active, independent read-only")
        finally:
            client.close()
