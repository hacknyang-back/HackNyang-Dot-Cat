"""격리된 stdio 서버가 만든 합성 대화만 종료한 뒤 새 프로세스에서 다른 폴더로 재개한다."""
import shutil
import time
from pathlib import Path

import safe
import codex_rpc
import codex_provider
import mixed
import sender
import sessions
from mixed import HOME, fixture


def check():
    if not __debug__:
        raise RuntimeError("검사가 필요합니다")
    exe = codex_rpc.executable(shutil.which("codex.cmd") or shutil.which("codex.exe"))
    fixture.release.set()
    with mixed.servers() as (ids, private, owner):
        assert fixture.requested.wait(10)
        uid = private.uid
        fixture.until(lambda: private.call("thread/read", threadId=uid,
                                           includeTurns=False)["thread"]["status"]["type"] == "idle")
        client = codex_provider.Codex("lab", None, lambda: None)
        presence = sessions.Presence()

        def rows():
            now = presence.merge(client.ask(), client.hidden, client.degraded)
            assert len(now) == len(set(s.talk for s in now))
            assert set(ids) <= {s.talk for s in now}
            return [s for s in now if s.talk == uid]

        try:
            first, = fixture.until(rows)
            assert first.state == "running" and sender.why_not(first)
            private.close()
            start = time.monotonic()
            fixture.until(lambda: not rows(), 18)
            print("exit", round(time.monotonic()-start, 3))
            sub = HOME/"project2"
            sub.mkdir()
            other = mixed.Standalone(exe)
            try:
                other.call("initialize", clientInfo=dict(name="test", version="1"))
                other.child.stdin.write(b'{"method":"initialized"}\n')
                start = time.monotonic()
                result = other.call("thread/resume", threadId=uid, cwd=str(sub))
                assert uid == result["thread"]["id"] and Path(result["thread"]["cwd"]).samefile(sub)
                other.call("turn/start", threadId=uid, input=[dict(type="text", text="resumed")])
                fixture.until(lambda: len(fixture.requests) >= 2)
                fixture.until(lambda: other.call("thread/read", threadId=uid,
                                                 includeTurns=False)["thread"]["status"]["type"] == "idle")
                again, = fixture.until(rows, 20)
                assert again.state == "running" and sender.why_not(again)
                assert Path(again.cwd).samefile(sub) and again.latest and again.latest != first.latest
                print("resumed, new folder, new turn, read-only", round(time.monotonic()-start, 3))
            finally:
                other.close()
        finally:
            client.close()


if __name__ == "__main__":
    check()
