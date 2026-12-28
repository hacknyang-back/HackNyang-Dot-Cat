"""python -m unittest discover tests"""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import sender  # noqa: E402
import sessions  # noqa: E402
import sprites  # noqa: E402
from sessions import ProbeError, Session, Tracker  # noqa: E402

sessions.SSH = [sys.executable, os.path.join(HERE, "fake_ssh.py")]


def cat(state, key="1", cwd="/w/api", pid=1):
    return Session("vm", key, state, cwd, pid)


class TrackerTest(unittest.TestCase):
    def setUp(self):
        self.tracker = Tracker("vm")

    def see(self, state, **more):
        """상태 하나를 보여 주고 (화면의 상태, 알림 수)를 받는다."""
        news = self.tracker.update([cat(state, **more)])
        return self.tracker.cats["1"].state, len(news)

    def test_done_only_after_seeing_work(self):
        self.assertEqual(self.see("idle"), ("idle", 0))   # 처음부터 쉬고 있었으면 "다 했어요"가 아니다
        self.assertEqual(self.see("busy"), ("busy", 0))
        self.assertEqual(self.see("idle"), ("done", 1))
        self.assertEqual(self.see("idle"), ("done", 0))   # 되풀이해서 알리지 않는다
        self.assertEqual(self.see("busy"), ("busy", 0))
        self.assertEqual(self.see("idle"), ("done", 1))

    def test_work_then_disconnect_is_not_done(self):
        self.see("busy")
        self.tracker.fail(ProbeError("lost", ""))
        self.assertEqual(self.tracker.cats["1"].state, "lost")
        self.assertEqual(self.see("idle"), ("idle", 0))

    def test_unknown_or_waiting_then_idle_is_not_done(self):
        for state in "unknown", "waiting":
            self.see("busy")
            self.see(state)
            self.assertEqual(self.see("idle")[0], "idle")

    def test_disconnect_does_not_repeat_or_lose_news(self):
        self.assertEqual(self.see("waiting"), ("waiting", 1))
        self.tracker.fail(ProbeError("lost", ""))
        self.assertEqual(self.see("waiting"), ("waiting", 0))
        self.see("busy")
        self.see("idle")
        self.tracker.fail(ProbeError("unknown", ""))
        self.assertEqual(self.see("idle"), ("done", 0))

    def test_new_reason_is_news(self):
        def ask(why):
            return len(self.tracker.update([Session("vm", "1", "waiting", "/w", 1, detail=why)]))
        self.assertEqual([ask("허락"), ask("허락"), ask("질문")], [1, 0, 1])

    def test_click_puts_done_to_rest(self):
        self.see("busy")
        self.see("idle")
        self.tracker.seen("1")
        self.assertEqual(self.see("idle"), ("idle", 0))

    def test_never_connected_shows_one_cat(self):
        self.tracker.fail(ProbeError("lost", "x"))
        self.tracker.fail(ProbeError("lost", "x"))
        self.assertEqual([c.state for c in self.tracker.cats.values()], ["lost"])
        self.tracker.update([])
        self.assertEqual(self.tracker.cats, {})

    def test_old_finished_background_session_is_hidden(self):
        self.tracker.update([cat("idle", pid=0)])
        self.assertEqual(self.tracker.cats, {})
        self.see("busy")
        self.assertEqual(self.see("idle", pid=0), ("done", 1))


class ParseTest(unittest.TestCase):
    def state(self, **entry):
        return sessions.parse("vm", json.dumps([dict(pid=1, cwd="/a", **entry)]))[0].state

    def test_states(self):
        self.assertEqual(self.state(status="busy"), "busy")
        self.assertEqual(self.state(status="idle"), "idle")
        self.assertEqual(self.state(status="waiting", waitingFor="input needed"), "waiting")
        self.assertEqual(self.state(), "unknown")
        self.assertEqual(self.state(status="something-new"), "unknown")

    def test_background_state_wins(self):
        self.assertEqual(self.state(status="idle", state="working"), "busy")
        self.assertEqual(self.state(status="idle", state="blocked"), "waiting")
        self.assertEqual(self.state(status="idle", state="failed"), "stopped")

    def test_garbage(self):
        for text in "Welcome!", "", "{}x", "3", '["a"]':
            with self.assertRaises(ProbeError) as caught:
                sessions.parse("vm", text)
            self.assertEqual(caught.exception.state, "unknown")


class NamesTest(unittest.TestCase):
    def test_same_folder_names(self):
        cats = [cat("idle", "a", "/work/api"), cat("idle", "b", "/lab/api"), cat("idle", "c", "/blog"),
                cat("idle", "d", "/blog"), Session("pc", "e", "idle", "C:\\x\\api")]
        self.assertEqual(list(sessions.folder_names(cats).values()),
                         ["work/api", "lab/api", "blog #1", "blog #2", "api"])

    def test_waiting_comes_first(self):
        cats = [cat(s, s) for s in ("idle", "lost", "busy", "done", "waiting")]
        self.assertEqual([c.state for c in sessions.in_order(cats)], ["waiting", "done", "busy", "lost", "idle"])


class FakeSshTest(unittest.TestCase):
    def test_answers(self):
        self.assertEqual([s.state for s in sessions.probe("vm", "ok@vm")], ["waiting", "busy", "idle", "unknown"])

    def test_failures(self):
        self.addCleanup(setattr, sessions, "TIMEOUT", sessions.TIMEOUT)
        sessions.TIMEOUT = 2
        for kind, state in dict(down="lost", nokey="lost", hang="unknown", noclaude="unknown", garbage="unknown").items():
            with self.subTest(kind), self.assertRaises(ProbeError) as caught:
                sessions.probe("vm", f"{kind}@vm")
            self.assertEqual(caught.exception.state, state)

    def test_send_never_claims_success(self):
        self.addCleanup(setattr, sessions, "TIMEOUT", sessions.TIMEOUT)
        sessions.TIMEOUT = 2
        for kind in "down", "nokey", "hang", "garbage", "noclaude":
            with self.subTest(kind):
                self.assertFalse(sender.send(f"{kind}@vm", 1, "안녕")[0])


class SendTest(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(sender.clean(" 안녕\r\n\x1b[201~고양이\x00🐱\x9b\t끝 "), "안녕\n[201~고양이🐱\t끝")

    def test_prompt_never_reaches_command_line(self):
        with self.assertRaises(ValueError):
            sender.send("ok@vm", "1; rm -rf /", "x")

    def test_ssh_is_strict(self):
        command = " ".join(sessions.remote_command("u@vm", "true"))
        self.assertNotIn("accept-new", command)
        self.assertNotIn("StrictHostKeyChecking=no", command)


class SpriteTest(unittest.TestCase):
    def test_every_frame_is_24x24(self):
        for state in sessions.ORDER:
            for frame in 0, 1:
                rows = sprites.draw(state, frame)
                self.assertEqual({len(rows), *map(len, rows)}, {24}, (state, frame))
                sprites.png(state, frame, sprites.FURS[0], 1)


if __name__ == "__main__":
    unittest.main()
