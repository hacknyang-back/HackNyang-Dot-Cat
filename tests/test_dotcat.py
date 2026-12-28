"""python -m unittest discover tests"""
import json
import os
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import hooks  # noqa: E402
import sender  # noqa: E402
import sessions  # noqa: E402
import sprites  # noqa: E402
from sessions import ProbeError, Session, Tracker  # noqa: E402

sessions.SSH = [sys.executable, os.path.join(HERE, "fake_ssh.py")]


def cat(state, key="1", cwd="/w/api", pid=1, turn=()):
    return Session("vm", key, state, cwd, pid, turn=turn)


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


class HookTest(unittest.TestCase):
    """훅이 있는 세션. turn은 훅이 적은 (상태, 시각)."""

    def setUp(self):
        self.tracker = Tracker("vm")

    def see(self, state, *turn):
        news = self.tracker.update([cat(state, turn=turn)])
        c = self.tracker.cats["1"]
        return c.state, c.detail, len(news)

    def test_done_while_server_runs_behind(self):
        self.assertEqual(self.see("busy", "busy", "10"), ("busy", "", 0))
        self.assertEqual(self.see("busy", "done-bg", "20"), ("done", sessions.BEHIND, 1))
        self.assertEqual(self.see("busy", "done-bg", "20"), ("done", sessions.BEHIND, 0))
        self.assertEqual(self.see("idle", "done-bg", "20"), ("done", "", 0))   # 뒤 명령만 끝났다
        self.assertEqual(self.see("idle", "done", "30"), ("done", "", 1))      # Claude가 한 번 더 답했다

    def test_old_record_is_not_news(self):
        self.assertEqual(self.see("idle", "done-bg", "10"), ("idle", "", 0))
        self.assertEqual(self.see("busy", "done-bg", "10"), ("idle", sessions.BEHIND, 0))

    def test_short_turn_between_polls_is_seen(self):
        self.see("idle", "done", "10")
        self.assertEqual(self.see("idle", "done", "12"), ("done", "", 1))
        self.assertEqual(self.tracker.worked["1"], 1)

    def test_escape_is_not_done(self):
        self.see("busy", "busy", "10")
        self.assertEqual(self.see("idle", "idle", "11"), ("idle", "", 0))
        self.see("busy", "busy", "12")
        self.assertEqual(self.see("idle", "busy", "12"), ("idle", "", 0))      # Interrupt 훅이 없는 옛 버전

    def test_waiting_wins(self):
        self.see("busy", "done-bg", "10")
        self.assertEqual(self.see("waiting", "busy", "20")[0], "waiting")

    def test_finished_during_disconnect_is_told_after(self):
        self.see("busy", "busy", "10")
        self.tracker.fail(ProbeError("lost", ""))
        self.assertEqual(self.see("idle", "done", "20"), ("done", "", 1))

    def test_other_stop_hook_keeps_claude_working(self):
        self.see("busy", "busy", "10")
        self.assertEqual(self.see("busy", "done", "20"), ("busy", "", 0))
        self.assertEqual(self.see("busy", "done", "30"), ("busy", "", 0))
        self.assertEqual(self.see("idle", "done", "30"), ("done", "", 1))

    def test_claude_works_again_by_itself(self):
        self.see("busy", "busy", "10")
        self.see("busy", "done-bg", "20")
        self.assertEqual(self.see("busy", "busy", "25"), ("busy", "", 0))      # 도구를 썼다
        self.assertEqual(self.see("idle", "done", "30"), ("done", "", 1))

    def test_api_error(self):
        self.see("busy", "busy", "10")
        self.assertEqual(self.see("busy", "failed", "11"), ("busy", "", 0))
        self.assertEqual(self.see("idle", "failed", "11"), ("stopped", "오류로 끝났어요", 1))
        self.tracker.seen("1")
        self.assertEqual(self.see("idle", "failed", "11"), ("idle", "", 0))

    def test_clear_does_not_make_done(self):
        self.see("busy", "done-bg", "10")
        self.tracker.seen("1")
        self.assertEqual(self.see("busy"), ("busy", "", 0))                    # /clear: 기록이 사라졌다
        self.assertEqual(self.see("idle"), ("idle", "", 0))


class HookInstallTest(unittest.TestCase):
    MINE = {"model": "opus", "hooks": {
        "Stop": [{"hooks": [{"type": "command", "command": "my-stop"}]}],
        "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "x"}]}]}}

    def test_merge_and_remove(self):
        for mine in {}, {"model": "opus"}, self.MINE:
            added = hooks.with_ours(mine, (2, 1, 358))
            self.assertIn("Interrupt", added["hooks"])
            self.assertEqual(added, hooks.with_ours(added, (2, 1, 358)))       # 두 번 넣어도 하나
            self.assertEqual(hooks.without_ours(added), mine)
        self.assertEqual(hooks.with_ours(self.MINE, (2, 1, 358))["hooks"]["Stop"][0], self.MINE["hooks"]["Stop"][0])

    def test_shared_group_keeps_the_other_hook(self):
        added = hooks.with_ours({}, (0,))
        added["hooks"]["Stop"][0]["hooks"].append({"type": "command", "command": "my-stop"})
        self.assertEqual(hooks.without_ours(added), {"hooks": {"Stop": [
            {"hooks": [{"type": "command", "command": "my-stop"}]}]}})

    def test_someone_elses_dot_cat_is_kept(self):
        theirs = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "sh ~/src/dot-cat/hook.sh"}]}]}}
        self.assertEqual(hooks.without_ours(theirs), theirs)
        with tempfile.TemporaryDirectory() as home:
            os.mkdir(os.path.join(home, "state"))
            for name in "hook.sh", "my-notes.txt":
                open(os.path.join(home, name), "w").close()
            hooks.clear(home)
            self.assertEqual(os.listdir(home), ["my-notes.txt"])

    def test_old_version_gets_no_unknown_hook(self):
        self.assertNotIn("Interrupt", hooks.with_ours({}, (2, 1, 300))["hooks"])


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


class LinkTest(unittest.TestCase):
    """가짜 ssh로 접속 하나를 열어 두고 묻는다."""

    def link(self, kind):
        link = sessions.Link("vm", f"{kind}@vm")
        self.addCleanup(link.close)
        return link

    def quick(self):
        self.addCleanup(setattr, sessions, "TIMEOUT", sessions.TIMEOUT)
        sessions.TIMEOUT = 2

    def test_one_link_answers_many_times(self):
        link = self.link("ok")
        for _ in range(3):
            self.assertEqual([s.state for s in link.ask()], ["waiting", "busy", "idle", "unknown"])
            pid = link.ssh.pid
        link.ask()
        self.assertEqual(link.ssh.pid, pid)

    def test_reconnects_after_cut(self):
        link = self.link("cut")
        link.ask()
        link.ask()
        with self.assertRaises(ProbeError) as caught:
            link.ask()
        self.assertEqual(caught.exception.state, "lost")
        self.assertEqual(len(link.ask()), 1)

    def test_warnings_do_not_block_the_link(self):
        self.quick()
        link = self.link("noisy")
        for _ in range(3):
            self.assertEqual(len(link.ask()), 1)

    def test_hook_record_is_read(self):
        self.assertEqual(self.link("hook").ask()[0].turn, ("busy", "1700000000"))

    def test_failures(self):
        self.quick()
        for kind, state in dict(down="lost", nokey="lost", hang="unknown", noclaude="unknown", garbage="unknown").items():
            with self.subTest(kind), self.assertRaises(ProbeError) as caught:
                self.link(kind).ask()
            self.assertEqual(caught.exception.state, state)

    def test_closing_leaves_nothing(self):
        link = self.link("ok")
        link.ask()
        ssh, start = link.ssh, time.time()
        link.close()
        self.assertIsNotNone(ssh.returncode)
        self.assertLess(time.time() - start, 1.5)  # 죽일 필요 없이 스스로 끝났다

    def test_send_never_claims_success(self):
        self.quick()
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
