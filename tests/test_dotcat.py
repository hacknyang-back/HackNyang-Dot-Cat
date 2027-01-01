"""python -m unittest discover tests"""
import ctypes.wintypes
import gc
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tkinter as tk
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import safe  # noqa: E402  반드시 맨 먼저. 진짜 집 폴더를 가린다
import answers  # noqa: E402
import catwindow  # noqa: E402
import config  # noqa: E402
import demo  # noqa: E402
import doorbell  # noqa: E402
import fake_node  # noqa: E402
import helper  # noqa: E402
import helpwindow  # noqa: E402
import hooks  # noqa: E402
import looks  # noqa: E402
import nodewindow  # noqa: E402
import realwindow  # noqa: E402
import register  # noqa: E402
import remote  # noqa: E402
import sender  # noqa: E402
import sessions  # noqa: E402
import sprites  # noqa: E402
from sessions import ProbeError, Session, Tracker  # noqa: E402

fake_node.start()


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
        self.assertEqual(self.see("idle", "failed", "11"), ("failed", "오류로 끝났어요", 1))
        self.tracker.seen("1")
        self.assertEqual(self.see("idle", "failed", "11"), ("idle", "", 0))

    def test_clear_does_not_make_done(self):
        self.see("busy", "done-bg", "10")
        self.tracker.seen("1")
        self.assertEqual(self.see("busy"), ("busy", "", 0))                    # /clear: 기록이 사라졌다
        self.assertEqual(self.see("idle"), ("idle", "", 0))

    def test_after_our_hook_is_removed(self):
        """훅을 빼면 기록이 더 오지 않는다. 훅이 처음부터 없던 세션처럼 봐야 끝난 것도, 들어간 글도 안다."""
        self.see("busy", "busy", "10")
        self.see("idle", "done", "20")
        self.tracker.seen("1")
        self.tracker.unhooked = True
        self.assertEqual(self.see("idle", "done", "20"), ("idle", "", 0))      # 빼기 전에 읽어 둔 것이 늦게 왔다
        self.assertEqual(self.see("idle"), ("idle", "", 0))
        worked = self.tracker.worked["1"]
        self.assertEqual(self.see("busy"), ("busy", "", 0))
        self.assertEqual(self.tracker.worked["1"], worked + 1)
        self.assertEqual(self.see("idle"), ("done", "", 1))

    def test_other_talk_in_same_window_is_not_done(self):
        """/resume로 옮겨 간 세션의 옛 기록을 방금 끝난 일로 보면 안 된다."""
        def see(state, talk, *turn):
            news = self.tracker.update([Session("vm", "1", state, "/w", 1, turn=turn, talk=talk)])
            return self.tracker.cats["1"].state, len(news), self.tracker.worked["1"]
        see("idle", "a", "done", "20")
        self.assertEqual(see("idle", "b", "done", "10"), ("idle", 0, 0))
        self.assertEqual(see("idle", "b", "done", "30"), ("done", 1, 1))       # 옮긴 뒤에 끝난 일은 알린다
        see("busy", "c")
        self.assertEqual(see("idle", "d")[:2], ("idle", 0))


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


class HookChangeTest(unittest.TestCase):
    """단추로 넣고 뺄 때: 먼저 보여 준 것만, 그대로 바꾼다. 임시 폴더의 설정으로만 한다."""

    def setUp(self):
        self.folder = tempfile.mkdtemp(dir=safe.HOME)
        self.path = os.path.join(self.folder, ".claude", "settings.json")
        os.mkdir(os.path.dirname(self.path))
        self.write(json.dumps(HookInstallTest.MINE))
        self.addCleanup(setattr, hooks, "claude_version", hooks.claude_version)
        hooks.claude_version = lambda: (2, 1, 358)

    def write(self, text):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(text)

    def read(self):
        with open(self.path, encoding="utf-8") as f:
            return f.read()

    def test_look_then_change_then_undo(self):
        before = self.read()
        mark, text = hooks.on(None, "preview", self.folder)
        self.assertEqual((self.read(), os.listdir(os.path.dirname(self.path))), (before, ["settings.json"]))
        for event in hooks.EVENTS:
            self.assertIn(f"+ {event}", text)
        self.assertIn("다른 훅 2개", text)
        self.assertNotIn("opus", text)                    # 남의 설정 내용은 보여 주지 않는다
        said = hooks.on(None, "install", self.folder, mark)
        self.assertEqual(json.loads(self.read()), hooks.with_ours(HookInstallTest.MINE, (2, 1, 358)))
        with open(said.partition("원래 설정: ")[2], encoding="utf-8") as f:
            self.assertEqual(f.read(), before)
        self.assertIn("이미 들어 있어요", hooks.on(None, "preview", self.folder)[1])
        mark, text = hooks.on(None, "preview-remove", self.folder)
        self.assertEqual(text.count("\n  - "), len(hooks.EVENTS))
        hooks.on(None, "remove", self.folder, mark)
        self.assertEqual(json.loads(self.read()), HookInstallTest.MINE)
        backups = [n for n in os.listdir(os.path.dirname(self.path)) if "backup" in n]
        self.assertEqual(len(backups), 2)                 # 같은 1초에 해도 앞의 백업을 덮지 않는다

    def test_changed_after_looking_is_refused(self):
        mark, _ = hooks.on(None, "preview", self.folder)
        self.write('{"model": "new"}')
        with self.assertRaises(hooks.HookError):
            hooks.on(None, "install", self.folder, mark)
        self.assertEqual(self.read(), '{"model": "new"}')

    def test_unknown_shape_is_left_alone(self):
        for text in "{", "[]", '{"hooks": []}', '{"hooks": {"Stop": [3]}}', '{"hooks": {"Stop": [{"hooks": ["x"]}]}}':
            with self.subTest(text):
                self.write(text)
                for action in "preview", "install", "remove":
                    with self.assertRaises(hooks.HookError):
                        hooks.on(None, action, self.folder)
                self.assertEqual(self.read(), text)

    def test_through_ssh(self):
        """이 파일을 SSH로 보내 그쪽 python에서 돌린다."""
        node = remote.Node("vm", "py@127.0.0.1")
        self.addCleanup(node.close)
        mark, text = hooks.on(node, "preview", self.folder)
        self.assertIn("+ Stop: 답이 끝날 때", text)
        with self.assertRaises(hooks.HookError) as caught:
            hooks.on(node, "install", self.folder, "다른 지문")
        self.assertIn("아무것도 고치지 않았어요", str(caught.exception))
        self.assertIn("고쳤어요", hooks.on(node, "install", self.folder, mark))
        self.assertEqual(len(hooks.ours(json.loads(self.read()))[0]), 4)   # 거기서는 버전을 몰라 기본 훅 넷만
        for kind in "down", "noanswer":
            other = remote.Node("vm", f"{kind}@127.0.0.1")
            self.addCleanup(other.close)
            self.addCleanup(setattr, remote, "TIMEOUT", remote.TIMEOUT)
            remote.TIMEOUT = 2
            with self.assertRaises(hooks.HookError):
                hooks.on(other, "install", self.folder)


class AppTest(unittest.TestCase):
    """창을 진짜로 띄워 가짜 노드에 붙인다. 이 PC의 세션은 없는 것으로 한다."""

    def setUp(self):
        gc.collect()  # 이전 Tk 창은 반드시 메인 스레드에서 정리한다.
        shutil.rmtree(config.DATA, ignore_errors=True)
        self.addCleanup(setattr, sessions, "ask_here", sessions.ask_here)
        sessions.ask_here = lambda machine: []
        self.dotcat = demo.load_app()

    def start(self, *kinds):
        vms = [{"name": kind, "ssh": f"{kind}@127.0.0.1", "every": 1} for kind in kinds]
        config.save(config.CONFIG, {"vms": vms})
        self.app = self.dotcat.App(config.load())
        self.addCleanup(self.stop)
        self.until(lambda: all(self.app.trackers[k].cats for k in kinds))
        return self.app

    def stop(self):
        for timer in self.app.root.tk.splitlist(self.app.root.tk.call("after", "info")):
            self.app.root.after_cancel(timer)
        self.app.quit()

    def until(self, true, seconds=15):
        limit = time.monotonic() + seconds
        while not true():
            self.assertLess(time.monotonic(), limit, "기다려도 되지 않았다")
            self.app.root.update()
            time.sleep(0.02)

    def test_rename_keeps_what_we_know(self):
        app = self.start("hook")
        self.until(lambda: any(c.state == "done" for c in app.cats()))
        s = app.cats()[0]
        app.open(s)
        # 첫 답의 비동기 읽기가 끝나고 읽음 표시가 반영된 다음 새 미확인 완료를 넣는다.
        # 노드 창을 여는 동안 첫 답의 콜백이 새 시험 상태를 지우는 경쟁을 없앤다.
        self.until(lambda: not app.windows[s.machine, s.key].reading)
        self.assertNotIn(s.key, app.trackers["hook"].done)
        app.windows[s.machine, s.key].text.insert("1.0", "쓰던 글")
        app.trackers["hook"].done.add(s.key)
        app.trackers["hook"].cats[s.key] = s              # 아직 안 본 "다 했어요"
        window = app.open_nodes()
        window.show_one("hook")
        window.name.delete(0, "end")
        window.name.insert(0, "학교")
        window.save("hook")
        self.assertEqual(config.load()["vms"], [{"name": "학교", "ssh": "hook@127.0.0.1", "every": 1}])
        self.assertEqual([(c.machine, c.state) for c in app.cats()], [("학교", "done")])
        self.assertEqual(app.drafts, {("학교", s.key): "쓰던 글"})
        time.sleep(1.5)
        self.until(lambda: app.results.empty())
        self.assertEqual([(c.machine, c.state) for c in app.cats()], [("학교", "done")])
        self.assertEqual(list(app.watchers), ["내 PC", "학교"])

    def test_change_address_and_remove(self):
        app = self.start("ok", "long")
        window = app.open_nodes()
        window.show_one("ok")
        window.address.delete(0, "end")
        window.address.insert(0, "down@127.0.0.1")       # 닿지 않는 주소로는 바꾸지 않는다
        window.save("ok")
        self.until(lambda: "바꾸지 않았어요" in window.note["text"])
        self.assertEqual(config.load()["vms"][0]["ssh"], "ok@127.0.0.1")
        window.address.delete(0, "end")
        window.address.insert(0, "crowd@127.0.0.1")
        window.save("ok")
        self.until(lambda: len(app.trackers["ok"].cats) == 12)
        self.assertEqual(config.load()["vms"][0], {"name": "ok", "ssh": "crowd@127.0.0.1", "every": 1})
        app.remove_machine("ok")
        config.remove_node("ok")
        self.until(lambda: app.results.empty())
        self.assertEqual({c.machine for c in app.cats()}, {"long"})

    def test_removing_the_hook_is_remembered(self):
        app = self.start("hook")
        window = app.open_nodes()
        self.addCleanup(setattr, hooks, "on", hooks.on)
        hooks.on = lambda *given, **more: "고쳤어요"
        for action, unhooked in ("remove", True), ("install", False):
            window.show_one("hook")
            window.hook("hook", action, "지문")
            self.until(lambda: not window.busy)
            self.assertEqual(app.trackers["hook"].unhooked, unhooked)

    def test_hook_button_never_means_this_pc_by_mistake(self):
        """asyncssh가 없으면 노드의 node도 None이다. hooks.on에게 None은 "이 PC"라서 넘기면 안 된다."""
        app = self.start("hook")
        window = app.open_nodes()
        asked = []
        self.addCleanup(setattr, hooks, "on", hooks.on)
        hooks.on = lambda *given, **more: asked.append(given) or ("지문", "글")
        app.watchers["hook"].node = None
        window.show_one("hook")
        window.hook("hook", "install")
        self.until(lambda: not window.busy)
        self.assertEqual(asked, [])
        self.assertIn("asyncssh", window.note["text"])

    def test_sending_while_asked_about_removing(self):
        app = self.start("ok")
        window = app.open_nodes()
        s = app.cats()[0]

        def yes(*_, **__):                                # 묻는 창이 떠 있는 동안 답 창에서 [보내기]를 눌렀다
            app.sending[s.machine, s.key] = "글"
            return True
        self.addCleanup(setattr, nodewindow.messagebox, "askyesno", nodewindow.messagebox.askyesno)
        nodewindow.messagebox.askyesno = yes
        window.remove("ok")
        self.assertIn("ok", app.watchers)
        self.assertEqual(len(config.load()["vms"]), 1)
        self.assertIn("보내는 중", window.note["text"])

    def test_click_after_many_redraws(self):
        """다시 그릴 때마다 무엇을 등록하면 켜 둔 동안 계속 쌓인다 (exe의 파이썬 3.13에서 샜다)."""
        app = self.start("ok")

        def commands():
            return len(app.root.tk.splitlist(app.root.tk.call("info", "commands")))
        before = commands()
        for _ in range(20):
            app.redraw()
        self.assertEqual(commands(), before)
        app.root.update()
        for number, s in enumerate(sessions.in_order(app.cats())[:2]):   # 눌린 자리의 고양이가 열린다
            left, top, right, bottom = app.canvas.bbox(f"cat{number}")
            app.canvas.event_generate("<Button-1>", x=(left + right) // 2, y=(top + bottom) // 2)
            app.root.update()
            self.assertEqual(list(app.windows)[number:], [(s.machine, s.key)])

    def test_empty_window_says_what_to_do(self):
        app = self.start()
        self.assertEqual(app.canvas.find_all(), ())       # 아직 물어보는 중이면 "없다"고 하지 않는다
        self.until(lambda: app.canvas.find_all())
        self.assertIn("고양이가 없어요", app.canvas.itemcget(app.canvas.find_all()[0], "text"))

    def test_dress_up_stays_after_restart(self):
        app = self.start("ok")
        s = next(c for c in app.cats() if c.cwd.endswith("blog"))
        window = app.dress(s)
        window.name.insert(0, "나비")
        window.pick("fur", "#f4efe6")
        window.pick("wear", "bow")
        window.save()
        self.assertEqual(app.called(s), "나비")
        self.assertIn(("idle", "#f4efe6", "bow"), [item[1:] for item in app.layout])
        app.change_machine("ok", "학교", "ok@127.0.0.1")
        self.assertFalse(window.root.winfo_exists())      # 옛 이름으로 적지 않게 닫는다
        window = app.dress(next(c for c in app.cats() if c.cwd.endswith("blog")))
        pictures = window.pictures
        window.close()
        self.assertEqual(pictures, {})
        config.change_node("ok", "학교", "ok@127.0.0.1")
        self.stop()                                       # 껐다가 다시 켠다
        self.app = again = self.dotcat.App(config.load())
        self.until(lambda: len(again.cats()) == 4)
        self.assertIn("나비", [again.called(c) for c in again.cats()])

    def test_second_start_calls_the_first_window(self):
        app = self.start("ok")
        app.root.iconify()
        app.root.update()
        self.assertTrue(doorbell.ring())                  # 두 번째로 켜진 프로그램이 하는 일
        self.until(lambda: app.root.state() == "normal")
        window = app.bell.window
        app.quit()
        app.quit = lambda: None
        self.assertFalse(doorbell.user32.IsWindow(window))
        self.assertFalse(doorbell.ring(0.3))              # 꺼진 뒤에는 들을 창이 없다

    def test_only_one_per_settings_folder(self):
        code = "import safe, config, sys, doorbell; config.DATA = sys.argv[1]; print(bool(doorbell.first()))"

        def another(folder):
            return subprocess.run([sys.executable, "-c", code, folder], cwd=safe.HERE, capture_output=True,
                                  text=True).stdout.strip()
        mine = doorbell.first()
        self.assertTrue(mine)
        self.assertEqual((another(config.DATA), another(config.DATA + "-other")), ("False", "True"))
        doorbell.kernel.CloseHandle(ctypes.wintypes.HANDLE(mine))
        self.assertEqual(another(config.DATA), "True")    # 끝나면 다시 켤 수 있다

    def test_clicking_the_toast_opens_that_cat(self):
        app = self.start("ok", "long")
        shown = []
        self.addCleanup(setattr, app.toaster, "show", app.toaster.show)
        real = app.toaster.show
        app.toaster.show = lambda *given: (shown.append(given), real(*given))
        waiting, other = (next(c for c in app.cats() if c.machine == m) for m in ("ok", "long"))

        def click():                                      # Windows가 알림을 눌렀다고 알려 주는 말
            doorbell.user32.PostMessageW(app.bell.window, doorbell.TRAY, 1, doorbell.TOAST_CLICKED)
        app.notify([waiting])
        click()
        self.until(lambda: app.windows)
        self.assertEqual(list(app.windows), [(waiting.machine, waiting.key)])
        app.notify([waiting, other])                      # 여러 마리면 어느 것인지 몰라 냥이 창만 나온다
        app.root.iconify()
        click()
        self.until(lambda: app.root.state() == "normal")
        self.assertEqual(len(app.windows), 1)
        self.assertIn("2마리", shown[-1][0])
        app.notify([other])
        app.remove_machine("long")                        # 그 사이에 없어진 고양이
        app.root.iconify()
        click()
        self.until(lambda: app.root.state() == "normal")

    def test_task_stays_when_the_session_leaves(self):
        app = self.start("ok")
        cat = next(c for c in app.cats() if c.cwd.endswith("blog"))
        words = "  한글 👋\n"*100
        window = app.edit_task(cat, draft=words)
        window.title.insert(0, "회귀 확인")
        window.days.current(2)
        window.pin.current(1)
        window.save()
        self.assertEqual(app.book.get(window.task)["draft"], words)
        app.remove_machine("ok")
        archive = app.archive()
        self.assertTrue(archive.table.selection())
        archive.find()
        self.assertIn("미확인", archive.summary["text"])
        edit = app.edit_task(task=window.task)
        edit.stage.set("완료")
        edit.save()
        self.assertEqual(app.book.get(window.task)["stage"], "완료")

    def test_view_settings_survive_close(self):
        app = self.start("ok")
        app.motion.set("멈춤")
        app.scale.set("작게")
        app.toggle_mini()
        app.root.update()
        app.remember()
        app.remember()
        self.assertTrue(config.load_window()["mini"])
        self.assertEqual(config.load_window()["motion"], "멈춤")
        app.toggle_mini()
        app.root.update()
        self.assertTrue(app.bar.winfo_viewable())

    def test_twins_with_one_name_are_told_apart(self):
        app = self.start("ok")
        cats = [cat("idle", "a", "/blog"), cat("idle", "b", "/blog")]
        app.names = sessions.folder_names(cats)
        app.looks.choose(cats[0], name="나비", fur="", wear="")
        self.assertEqual([app.called(c) for c in cats], ["나비 #1", "나비 #2"])

    def test_help_copies_the_command_as_it_is(self):
        app = self.start("ok")
        window = app.open_help()
        self.assertIs(app.open_help(), window)            # 두 번 눌러도 창은 하나
        for number, (_, _, steps) in enumerate(helpwindow.PAGES):
            window.show(number)
            for _, command in filter(lambda step: step[1], steps):
                window.copy(command)
                self.assertEqual(window.root.clipboard_get(), command)
                self.assertNotIn("\n", command)           # 여러 줄을 붙이면 암호를 묻는 곳에 다음 줄이 들어간다

    def test_add_by_one_line(self):
        app = self.start("ok")
        window = app.open_nodes()
        for bad in "", "student", "a b@c", "u@h:22", "ok@127.0.0.1", "-oProxyCommand=x@h":
            window.add(bad)
            self.assertFalse(window.busy, bad)
            self.assertTrue(window.note["text"], bad)
        window.add("hook@127.0.0.1")
        self.until(lambda: "127.0.0.1" in app.watchers)
        self.assertEqual(config.load()["vms"][1], {"name": "127.0.0.1", "ssh": "hook@127.0.0.1"})
        self.assertIn("더했어요", window.note["text"])


class ParseTest(unittest.TestCase):
    def state(self, **entry):
        return sessions.parse("vm", json.dumps([dict(pid=1, cwd="/a", **entry)]))[0].state

    def test_states(self):
        self.assertEqual(self.state(status="busy"), "busy")
        self.assertEqual(self.state(status="idle"), "idle")
        self.assertEqual(self.state(status="waiting", waitingFor="input needed"), "waiting")
        self.assertEqual(self.state(status="waiting", waitingFor="permission prompt"), "approval")
        self.assertEqual(self.state(), "unknown")
        self.assertEqual(self.state(status="something-new"), "unknown")

    def test_background_state_wins(self):
        self.assertEqual(self.state(status="idle", state="working"), "busy")
        self.assertEqual(self.state(status="idle", state="blocked"), "waiting")
        self.assertEqual(self.state(status="idle", state="failed"), "failed")

    def test_garbage(self):
        entry = '[{"pid": 1, "status": "busy", "cwd": "/a"}]'
        broken = [entry.replace(a, b) for a, b in (
            ("1", '"1"'), ("1", "true"), ('"/a"', "7"), ('"busy"', "[]"), ("}]", ""), ("[{", "{"))]
        for text in "Welcome!", "", "{}x", "3", '["a"]', "null", "[" * 100000, *broken:
            with self.assertRaises(ProbeError) as caught:
                sessions.parse("vm", text)
            self.assertEqual(caught.exception.state, "unknown")


class UncheckedTest(unittest.TestCase):
    """노드가 "모르겠다"고 하면 "tmux 밖"이라고 하지 않는다."""

    def test_unchecked_is_not_outside_tmux(self):
        text = json.dumps([dict(pid=1, cwd="/a", status="idle"), dict(pid=2, cwd="/b", status="idle")])
        found = sessions.parse("vm", text, 0, "unchecked 1\nno-tmux 2\n")
        self.assertEqual([sender.why_not(s) for s in found], ["unchecked", "no-tmux"])
        short, how = sender.WHY_NOT["unchecked"]
        self.assertEqual(short, "확인하지 못했어요")
        self.assertNotIn("밖", short + how)

    def test_the_node_may_answer_unchecked_while_sending(self):
        class Node:
            def run(self, script, *args, data=b""):
                return "NO unchecked\n"
        self.assertEqual(sender.send(Node(), 1, "안녕", "s"), "unchecked")

    def test_real_window_button_does_not_say_outside(self):
        said = []

        class Window:
            node = object()
            note = type("Note", (), {"config": lambda self, text: said.append(text)})()

            def session(self):
                return Session("vm", "1", "idle", "/a", 1, block="unchecked")
        opened = []
        self.addCleanup(setattr, realwindow, "open_tmux", realwindow.open_tmux)
        realwindow.open_tmux = lambda *a: opened.append(a)
        catwindow.CatWindow.open_real(Window())
        self.assertEqual(opened, [])
        self.assertIn("확인하지 못", said[0])
        self.assertNotIn("밖", said[0])


class NamesTest(unittest.TestCase):
    def test_same_folder_names(self):
        cats = [cat("idle", "a", "/work/api"), cat("idle", "b", "/lab/api"), cat("idle", "c", "/blog"),
                cat("idle", "d", "/blog"), Session("pc", "e", "idle", "C:\\x\\api")]
        self.assertEqual(list(sessions.folder_names(cats).values()),
                         ["work/api", "lab/api", "blog #1", "blog #2", "api"])

    def test_waiting_comes_first(self):
        cats = [cat(s, s) for s in ("idle", "lost", "busy", "done", "waiting")]
        self.assertEqual([c.state for c in sessions.in_order(cats)], ["waiting", "done", "busy", "lost", "idle"])


class NodeTest(unittest.TestCase):
    """이 PC 안의 가짜 노드(진짜 SSH 서버)에 접속 하나를 열어 두고 묻는다."""

    def node(self, kind):
        node = remote.Node("vm", f"{kind}@127.0.0.1")
        self.addCleanup(node.close)
        return node

    def quick(self):
        self.addCleanup(setattr, remote, "TIMEOUT", remote.TIMEOUT)
        remote.TIMEOUT = 2

    def refused(self, node):
        with self.assertRaises(ProbeError) as caught:
            node.ask()
        return caught.exception.state

    def test_one_link_answers_many_times(self):
        node = self.node("ok")
        for _ in range(3):
            self.assertEqual([s.state for s in node.ask()], ["approval", "busy", "idle", "unknown"])
        connection = node.connection
        node.ask()
        self.assertIs(node.connection, connection)

    def test_reconnects_after_cut(self):
        node = self.node("cut")
        node.ask()
        node.ask()
        self.assertIn(self.refused(node), ("lost", "unknown"))
        self.assertEqual(len(node.ask()), 1)

    def test_notes_are_read(self):
        self.assertEqual(self.node("hook").ask()[0].turn, ("busy", "1700000000"))
        self.assertEqual([s.block for s in self.node("ok").ask()], ["", "no-tmux", "", ""])

    def test_failures(self):
        self.quick()
        for kind, state in dict(down="lost", nokey="lost", hang="unknown", noclaude="unknown",
                                garbage="unknown").items():
            with self.subTest(kind):
                self.assertEqual(self.refused(self.node(kind)), state)

    def test_unknown_computer_is_never_trusted(self):
        for known in b"", "C:/없는/파일":
            old = remote.CONNECT["known_hosts"]
            self.addCleanup(remote.CONNECT.update, known_hosts=old)
            remote.CONNECT["known_hosts"] = known
            self.assertEqual(self.refused(self.node("ok")), "lost")

    def test_send_never_claims_success(self):
        self.quick()
        for kind, why in dict(ok="", down="lost", nokey="lost", noanswer="no-answer").items():
            with self.subTest(kind):
                self.assertEqual(sender.send(self.node(kind), 1, "안녕", "s"), why)


class SendTest(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(sender.clean(" 안녕\r\n\x1b[201~고양이\x00🐱\x9b\t끝 "), "안녕\n[201~고양이🐱\t끝")

    def test_only_numbers_reach_the_command_line(self):
        with self.assertRaises(ValueError):
            sender.send(None, "1; rm -rf /", "x", "s")

    def test_why_not_is_known_before_clicking(self):
        self.assertEqual([sender.why_not(cat(s)) for s in ("idle", "done", "busy", "waiting", "unknown", "lost")],
                         ["", "", "busy", "waiting", "unknown", "lost"])
        self.assertEqual(sender.why_not(cat("idle", pid=0)), "ended")
        self.assertEqual(sender.why_not(Session("vm", "1", "idle", "/a", 1, block="no-tmux")), "no-tmux")


class AnswerTest(unittest.TestCase):
    @staticmethod
    def line(kind, *blocks, id="m1", stop="end_turn", when="2026-12-28T10:00:00.000Z", **more):
        return json.dumps(dict(type=kind, timestamp=when, message=dict(
            id=id, role=kind, content=list(blocks), stop_reason=stop), **more), ensure_ascii=False)

    def text(self, words, **more):
        return self.line("assistant", {"type": "text", "text": words}, **more)

    def test_last_finished_answer(self):
        user = self.line("user", {"type": "text", "text": "물음"})
        found = answers.parse([user, self.text("앞"), user, self.text("도구를 쓰기 전 말", id="m2", stop="tool_use"),
                               self.text("한 답이", id="m3"), self.text("두 줄로", id="m3"),
                               self.text("하위 에이전트", id="m4", isSidechain=True)])
        self.assertEqual([a[0] for a in found.answers], ["앞", "한 답이\n\n두 줄로"])
        self.assertFalse(found.unanswered)

    def test_new_prompt_without_answer_is_noticed(self):
        found = answers.parse([self.text("앞"), self.line("user", {"type": "text", "text": "새 물음"})])
        self.assertTrue(found.unanswered)

    def test_answer_before_unfinished_work_is_old(self):
        """훅이 시킨 일은 user 줄이 isMeta라서 건너뛴다. 그래도 그 뒤에 더 일했으면 앞의 답이다."""
        asks = {"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}
        found = answers.parse([self.text("앞"), self.line("user", {"type": "text", "text": "훅"}, isMeta=True),
                               self.line("assistant", asks, id="m2", stop="tool_use")], {"t1"})
        self.assertTrue(found.unanswered)

    def test_cut_off_reading_is_not_shown(self):
        """접속이 도중에 끊겨 앞부분만 왔는데 그것을 마지막 답이라고 하면 안 된다."""
        class Cut:
            said = f"어서 오세요\n=== dot-cat\n1700000000.5\n\n{self.text('답')}\n"

            def run(self, *_):
                return self.said
        with self.assertRaises(answers.Unreadable):
            answers.read("s1", Cut())
        Cut.said += "=== end\n"
        self.assertEqual(answers.read("s1", Cut()).answers[0][0], "답")

    def test_shown_text_equals_source(self):
        """화면의 글을 골라 복사해도 원문과 같아야 한다. 맞추려고 넣은 빈칸은 글자가 아니다."""
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        view = catwindow.AnswerView(tk.Frame(root), None, 1)
        for source in (fake_node.SAMPLE, "", "\n\n끝\n", "| a | b |\n| - | - |\n| x | C:\\\n| 한글 \\| 🐱 | 👩‍💻 |",
                       "```\n닫히지 않은 블록\t탭", "~~~\n┌─┐\n│냥│\n~~~\n1. 가\n   ```sh\n   ls\n   ```"):
            with self.subTest(source[:20]):
                view.fill(source)
                self.assertEqual(view.text.get("1.0", "end-1c"), source)
        view.fill(fake_node.SAMPLE)
        root.update_idletasks()
        view.text.destroy()
        view.forget()  # 창을 닫을 때처럼. 빈 그림이 남으면 여닫을 때마다 쌓인다
        self.assertFalse([name for name in root.image_names() if name.startswith("pyimage")])

    def test_pending_question(self):
        asks = {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "rm x"}}
        lines = [self.line("assistant", asks, stop="tool_use")]
        self.assertEqual(answers.parse(lines).question, "Bash: rm x")
        self.assertEqual(answers.parse(lines, {"t1"}).question, "")

    def test_unknown_shape_is_not_guessed(self):
        good = self.text("답")
        self.assertEqual(len(answers.parse([good[9:], good]).answers), 1)  # 앞이 잘린 첫 줄
        for bad in good[:-5], good.replace('"content"', '"parts"'), good.replace("2026-", "이천-"), "[1]":
            with self.subTest(bad[-30:]), self.assertRaises(answers.Unreadable):
                answers.parse([good, bad])


class ConfigTest(unittest.TestCase):
    def load(self, text, encoding="utf-8"):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "config.json")
            with open(path, "w", encoding=encoding) as f:
                f.write(text)
            return config.load(path)

    def test_mistakes_are_explained(self):
        node = '{"name": "a", "ssh": "u@h"}'
        for bad in ("", "{", "[]", '{"vms": {}}', '{"local": 3}', '{"always_on_top": "네"}', '{"vms": [{"name": "a"}]}',
                    f'{{"vms": [{node}, {node}]}}', '{"vms": [{"name": "내 PC", "ssh": "h"}]}',
                    '{"vms": [{"name": "a", "ssh": "-oProxyCommand=calc"}]}', '{"vms": [{"name": "a", "ssh": "u h"}]}',
                    '{"vms": [{"name": "a", "ssh": "h", "every": 60}]}', '{"local": {"every": 0}}', '{"local": {"every": "2"}}', '{"local": {"every": NaN}}'):
            with self.subTest(bad), self.assertRaises(config.ConfigError):
                self.load(bad)
        with self.assertRaises(config.ConfigError):
            self.load('{"local": {"name": "내 컴퓨터"}}', "cp949")

    def test_add_node_keeps_the_rest(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "config.json")
            config.add_node("a", "u@h", path)
            with open(path, "rb") as original:
                before = original.read()
            config.save(path, dict(config.load(path), always_on_top=False))
            config.add_node("b", "u@h2", path)
            with self.assertRaises(config.ConfigError):
                config.add_node("b", "u@h3", path)
            self.assertEqual(config.load(path), {"always_on_top": False, "vms": [
                {"name": "a", "ssh": "u@h"}, {"name": "b", "ssh": "u@h2"}]})
            self.assertCountEqual(os.listdir(folder), ["config.json", "config.json.pre-0.3.0.bak"])
            with open(path+".pre-0.3.0.bak", "rb") as backup:
                self.assertEqual(backup.read(), before)

    def test_default_path_is_looked_up_each_time(self):
        """기본 경로가 함수를 만들 때 굳으면, 시험이 진짜 config.json에 적는다 (정말 그런 적이 있다)."""
        with tempfile.TemporaryDirectory() as folder:
            self.addCleanup(setattr, config, "CONFIG", config.CONFIG)
            config.CONFIG = os.path.join(folder, "config.json")
            config.add_node("a", "u@h")
            self.assertEqual(config.load()["vms"], [{"name": "a", "ssh": "u@h"}])
            self.assertEqual(os.listdir(folder), ["config.json"])

    def test_broken_window_place_is_ignored(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "window.json")
            for text in "", "[]", '{"x": 1}', '{"x": 1, "y": "2", "width": 3}':
                with open(path, "w") as f:
                    f.write(text)
                self.assertEqual(config.load_window(path), {})


class ThisPcTest(unittest.TestCase):
    """이 PC의 콘솔에 글 넣기와 창 찾기. 가짜 claude를 새 콘솔에 띄운다.

    환경 변수 DOTCAT_EXE가 있으면 그 exe로 한다 (묶은 뒤에도 되는지 본다).
    """

    def setUp(self):
        folder = tempfile.mkdtemp(dir=safe.HOME)
        self.got, self.list = os.path.join(folder, "got.txt"), os.path.join(folder, "list.json")
        # Windows의 venv 실행기는 별도 자식을 만든다. 콘솔을 직접 소유한 PID로 시험한다.
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 4 if self._testMethodName == "test_window_is_found" else subprocess.SW_HIDE
        mode = "visible" if startup.wShowWindow else "hidden"
        self.claude = subprocess.Popen([sys._base_executable, os.path.join(safe.HERE, "fake_claude.py"), self.got, mode],
                                       creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=startup)
        self.addCleanup(self.claude.wait)
        self.addCleanup(self.claude.kill)
        self.say("idle")
        with open(os.path.join(folder, "claude.cmd"), "w") as f:
            f.write(f'@type "{self.list}"')
        self.addCleanup(os.environ.update, PATH=os.environ["PATH"])
        os.environ["PATH"] = folder + os.pathsep + os.environ["PATH"]
        exe = os.environ.get("DOTCAT_EXE")
        if exe:
            self.addCleanup(setattr, helper, "command", helper.command)
            helper.command = lambda name, *args: [exe, "--" + name, *args]
        limit = time.monotonic() + 10
        while not os.path.exists(self.got) or not os.path.getsize(self.got):
            self.assertLess(time.monotonic(), limit)
            time.sleep(0.05)

    def say(self, status):
        with open(self.list, "w") as f:
            json.dump([dict(pid=self.claude.pid, cwd="C:/w", status=status, sessionId="s", startedAt=1)], f)

    def read(self):
        time.sleep(0.5)
        with open(self.got, encoding="utf-8", newline="") as f:
            return f.read()

    def test_words_arrive_as_they_are(self):
        self.assertEqual(sender.send(None, self.claude.pid, "안녕 🐱\n둘째 \"줄\" $(x)", "s"), "")
        self.assertEqual(self.read(), "|\x1b[200~안녕 🐱\r둘째 \"줄\" $(x)\x1b[201~\x18\r")

    def test_markdown_keeps_indentation(self):
        text = "  코드 👋\n\tprint('한글 $ & %')  \n"*80
        self.assertEqual(sender.send(None, self.claude.pid, text, "s"), "")
        self.assertEqual(self.read(), "|\x1b[200~"+text.replace("\n","\r")+"\x1b[201~\x18\r")

    def test_nothing_is_typed_while_it_waits_for_permission(self):
        self.say("waiting")
        self.assertEqual(sender.send(None, self.claude.pid, "안녕", "s"), "not-idle")
        self.assertEqual(self.read(), "|")

    def test_same_console_different_talk(self):
        self.assertEqual(sender.send(None, self.claude.pid, "안녕", "stale"), "not-idle")
        self.assertEqual(self.read(), "|")

    def test_window_is_found(self):
        window = realwindow.find(self.claude.pid)
        self.assertTrue(realwindow.user32.IsWindowVisible(window))


class SettingsFolderTest(unittest.TestCase):
    """설정은 %LOCALAPPDATA%에 있고, 0.1.0의 설정은 원본을 두고 베껴 온다."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app, data = os.path.join(folder.name, "app"), os.path.join(folder.name, "data")
        os.mkdir(self.app)
        for name in "APP", "DATA", "CONFIG", "WINDOW":
            self.addCleanup(setattr, config, name, getattr(config, name))
        config.APP, config.DATA = self.app, data
        config.CONFIG, config.WINDOW = os.path.join(data, "config.json"), os.path.join(data, "window.json")

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def read(self, path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_tests_cannot_reach_the_real_home(self):
        for path in os.path.expanduser("~"), sessions.HOME, os.environ["LOCALAPPDATA"]:
            self.assertTrue(path.startswith(safe.HOME), path)
        self.assertIn(b"127.0.0.1", remote.CONNECT["known_hosts"])

    def test_old_settings_are_copied_once_and_kept(self):
        old, text = os.path.join(self.app, "config.json"), '{"vms": [{"name": "a", "ssh": "u@h", "every": 5}]}'
        self.assertEqual(config.bring_old(), "")          # 옮길 것이 없다
        self.write(old, text)
        self.write(os.path.join(self.app, "window.json"), '{"x": 1, "y": 2, "width": 3}')
        self.assertEqual(config.bring_old(), old)
        self.assertEqual((self.read(old), self.read(config.CONFIG)), (text, text))
        self.assertEqual(config.load_window()["x"], 1)
        self.write(old, "{}")
        self.assertEqual(config.bring_old(), "")          # 새 자리의 것을 덮어쓰지 않는다
        self.assertEqual(self.read(config.CONFIG), text)

    def test_broken_old_settings_are_not_copied(self):
        old = os.path.join(self.app, "config.json")
        self.write(old, "{")
        with self.assertRaises(config.ConfigError) as caught:
            config.bring_old()
        self.assertEqual(caught.exception.path, old)      # 어느 파일을 고칠지 알려 준다
        self.assertFalse(os.path.exists(config.CONFIG))

    def test_change_remove_and_bring_nodes(self):
        self.write(config.CONFIG, '{"always_on_top": false, "vms": [{"name": "a", "ssh": "u@h", "every": 5}]}')
        config.change_node("a", "b", "u@h2")
        self.assertEqual(config.load(), {"always_on_top": False, "vms": [{"name": "b", "ssh": "u@h2", "every": 5}]})
        config.change_node("내 PC", "책상", "")
        self.assertEqual(config.load()["local"], {"name": "책상"})
        with self.assertRaises(config.ConfigError):
            config.change_node("b", "책상", "u@h2")
        other = os.path.join(self.app, "other.json")
        self.write(other, '{"vms": [{"name": "b", "ssh": "u@x"}, {"name": "c", "ssh": "u@h2"}, {"name": "d", "ssh": "u@d"}]}')
        self.assertEqual([vm["name"] for vm in config.bring_nodes(other)], ["d"])
        self.assertEqual(config.bring_nodes(other), [])
        config.remove_node("b")
        self.assertEqual([vm["name"] for vm in config.load()["vms"]], ["d"])

    def test_free_name(self):
        self.assertEqual([config.free_name("a", t) for t in ([], ["a"], ["a", "a 2"])], ["a", "a 2", "a 3"])


class RegisterTest(unittest.TestCase):
    """열쇠 등록. 진짜 ssh.exe와 ssh-keygen을 임시 폴더의 파일로만 부른다."""

    def setUp(self):
        self.ssh = os.path.join(safe.HOME, ".ssh")
        shutil.rmtree(self.ssh, ignore_errors=True)
        kept = dict(remote.CONNECT)
        self.addCleanup(lambda: (remote.CONNECT.clear(), remote.CONNECT.update(kept)))
        self.addCleanup(setattr, register, "OPTIONS", [])
        register.OPTIONS = fake_node.use_files(safe.HOME)
        fake_node.registered.clear()
        self.path = os.path.join(self.ssh, "id_ed25519")

    def files(self):
        found = {}
        for name in os.listdir(self.ssh):
            with open(os.path.join(self.ssh, name), "rb") as f:
                found[name] = f.read()
        return found

    def test_key_is_made_only_when_there_is_none(self):
        public, locked, made = register.key("new@127.0.0.1")
        self.assertEqual((public.split()[0], locked, made), ("ssh-ed25519", False, True))
        before = self.files()
        self.assertEqual(register.key("new@127.0.0.1"), (public, False, False))
        self.assertEqual(self.files(), before)

    def test_existing_files_are_never_overwritten(self):
        for name in "id_ed25519", "id_ed25519.pub":      # 읽지 못하는 열쇠, 또는 반쪽만 남은 열쇠
            with self.subTest(name):
                shutil.rmtree(self.ssh)
                fake_node.remote.CONNECT.update(port=1, client_keys=None, config=None)
                fake_node.use_files(safe.HOME)
                with open(os.path.join(self.ssh, name), "w") as f:
                    f.write("mine")
                before = self.files()
                with self.assertRaises(register.CannotRegister):
                    register.key("new@127.0.0.1")
                self.assertEqual(self.files(), before)

    def test_locked_key_is_noticed(self):
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "secret", "-C", "x", "-f", self.path], check=True,
                       stdin=subprocess.DEVNULL)
        self.assertEqual(register.key("new@127.0.0.1")[1:], (True, False))

    def test_missing_named_key_is_not_replaced(self):
        register.OPTIONS = ["-F", "NUL", "-o", "IdentityFile=C:/no/such/key"]
        with self.assertRaises(register.CannotRegister):
            register.key("new@127.0.0.1")
        self.assertFalse(os.path.exists(self.path))

    def test_connect_opens_the_terminal_only_when_needed(self):
        opened, told = [], []

        class Done:
            code = 0

            def wait(self):
                return self.code

        def terminal(address, public, startup=None):
            opened.append(address)
            if Done.code == 0:
                fake_node.registered.add(" ".join(public.split()[:2]))
                port = self.files()["config"].decode().split("Port ")[1].split()[0]
                with open(os.path.join(self.ssh, "known_hosts"), "w") as f:
                    f.write(f"[127.0.0.1]:{port} {fake_node.host_public}\n")
            return Done()
        self.addCleanup(setattr, register, "terminal", register.terminal)
        register.terminal = terminal
        Done.code = 255                                   # 비밀번호가 틀렸거나 창을 닫았다
        with self.assertRaises(register.CannotRegister):
            register.connect("new@127.0.0.1", told.append)
        Done.code = 0
        self.assertEqual(register.connect("new@127.0.0.1", told.append), 1)
        self.assertEqual(opened, ["new@127.0.0.1"] * 2)
        self.assertEqual(register.connect("new@127.0.0.1", told.append), 1)
        self.assertEqual(len(opened), 2)                  # 이미 되는 노드에는 터미널을 띄우지 않는다
        with self.assertRaises(register.CannotRegister):  # 꺼진 컴퓨터에도 띄우지 않는다
            register.connect("down@127.0.0.1", told.append)
        self.assertEqual(len(opened), 2)

    def test_only_a_key_can_reach_the_command(self):
        for bad in "ssh-ed25519 AAAA;touch", "ssh-$(x) AAAA", "ssh-ed25519 `x`":
            with self.assertRaises(register.CannotRegister):
                register.terminal("new@127.0.0.1", bad)

    def test_computers_in_ssh_config(self):
        path = os.path.join(safe.HOME, "some-config")
        with open(os.path.join(safe.HOME, "more"), "w", encoding="utf-8") as f:
            f.write("host inner\n  user me\n")
        with open(path, "w", encoding="utf-8") as f:
            f.write(f'# Host no\nInclude "{os.path.join(safe.HOME, "more")}"\nHost a b *.lab !c\n  HostName 10.0.0.1\n'
                    'Host=eq\nHost github.com\n  User git\nMatch user x\n  Port 3\nHost *\n  Port 22\nHost -oBad "sp ace"\n')
        self.assertEqual(register.computers(path), ["inner", "a", "b", "eq"])
        self.assertEqual(register.computers(os.path.join(safe.HOME, "없는 파일")), [])

    def test_script_on_the_node(self):
        """노드에서 돌 글을 진짜 sh로 돌려 본다. 있던 줄은 그대로이고, 두 번 해도 한 줄이다."""
        core = subprocess.run(["git", "--exec-path"], capture_output=True, text=True).stdout.strip()
        sh = os.path.normpath(os.path.join(core, "../../../bin/sh.exe"))   # Git for Windows에 들어 있는 것
        self.assertTrue(os.path.exists(sh), sh)
        home = tempfile.mkdtemp(dir=safe.HOME)
        file = os.path.join(home, ".ssh", "authorized_keys")

        def run():
            subprocess.run([sh, "-c", register.REMOTE, "dot-cat", "ssh-ed25519", "AAAA+/="], check=True,
                           env=dict(os.environ, HOME=home.replace("\\", "/")))
            with open(file, newline="") as f:
                return f.read()
        self.assertEqual(run(), "ssh-ed25519 AAAA+/= dot-cat\n")
        self.assertEqual(run(), "ssh-ed25519 AAAA+/= dot-cat\n")
        with open(file, "w", newline="") as f:
            f.write("ssh-rsa BBBB 줄바꿈이 없는 끝")
        self.assertEqual(run(), "ssh-rsa BBBB 줄바꿈이 없는 끝\nssh-ed25519 AAAA+/= dot-cat\n")


class HelperTest(unittest.TestCase):
    def test_exe_calls_itself(self):
        self.addCleanup(setattr, config, "FROZEN", config.FROZEN)
        self.assertEqual(helper.command("win_send", "1"), [sys.executable, os.path.join(config.HERE, "win_send.py"), "1"])
        self.assertTrue(os.path.exists(helper.command("realwindow")[1]))
        config.FROZEN = True
        self.assertEqual(helper.command("win_send", "1"), [sys.executable, "--win_send", "1"])

    def test_self_check_passes_and_says_so(self):
        done = subprocess.run([sys.executable, os.path.join(config.HERE, "dotcat.pyw"), "--check"], capture_output=True,
                              timeout=60)
        text = done.stdout.decode("utf-8")
        self.assertEqual((done.returncode, text.count("PASS"), text.count("FAIL")), (0, 3, 0), text)


class SpriteTest(unittest.TestCase):
    def test_every_frame_is_24x24(self):
        for state in sessions.ORDER:
            for frame in 0, 1:
                for wear in sprites.WEARS:
                    rows = sprites.draw(state, frame, wear)
                    self.assertEqual({len(rows), *map(len, rows)}, {24}, (state, frame, wear))
                    sprites.png(state, frame, sprites.FURS[0], 1, wear)

    def test_colors_of_plain_cats_stay(self):
        """고르지 않은 고양이는 0.1.0과 같은 색이어야 한다."""
        self.assertEqual([f[0] for f in sprites.FURS], ["#f0a04b", "#8d99ae", "#5b5560", "#f4efe6", "#a9744f",
                                                        "#e9c46a", "#c58fa0", "#7fa88b"])


class LooksTest(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(dir=safe.HOME), "looks.json")

    def test_chosen_look_comes_back(self):
        mine, other = cat("idle"), cat("idle", cwd="/w/other")
        first = looks.Looks(self.path)
        first.choose(mine, name=" 나비\n\u202e ", fur="#f4efe6", wear="scarf")
        again = looks.Looks(self.path)
        self.assertEqual(again.of(mine), {"name": "나비", "fur": "#f4efe6", "wear": "scarf"})
        self.assertEqual(again.of(other), looks.PLAIN)
        again.rename("vm", "학교")
        self.assertEqual(looks.Looks(self.path).of(Session("학교", "2", "busy", "/w/api"))["name"], "나비")
        again.choose(Session("학교", "2", "busy", "/w/api"), **looks.PLAIN)
        self.assertEqual(looks.Looks(self.path).looks, {})

    def test_broken_file_is_kept_aside(self):
        for text in "{", "[]", '{"cats": [3]}', '{"cats": 1}':
            with self.subTest(text):
                with open(self.path, "w") as f:
                    f.write(text)
                found = looks.Looks(self.path)
                self.assertEqual(found.of(cat("idle")), looks.PLAIN)
                found.choose(cat("idle"), name="콩이", fur="없는 색", wear="없는 옷")
                self.assertEqual(looks.Looks(self.path).of(cat("idle")), {"name": "콩이", "fur": "", "wear": ""})
                with open(self.path + ".broken") as f:
                    self.assertEqual(f.read(), text)


if __name__ == "__main__":
    unittest.main()
