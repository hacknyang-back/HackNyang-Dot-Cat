"""공유 서버, 기록, 잘못된 전송 대상과 전송 도중 단절에 대한 모의 시험."""
import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
import uuid
from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest.mock import patch, AsyncMock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import safe  # noqa: F401
import codex_history
import codex_provider as cx
import config
import demo
import providers
import sender
import sessions
from codex_rpc import METHODS, Rejected, BeforeFirstMessage, Proxy

A, B = str(uuid.uuid4()), str(uuid.uuid4())
WORDS = "  테스트 & $(echo noop)\n\t두 번째 줄 👋\n"
VERSION = "0.180.0"


def row(uid=A, **changes):
    return dict(dict(id=uid, cwd=os.path.join(safe.HOME, "같은 폴더"), status=dict(type="idle"), source="cli", ephemeral=False,
                     updatedAt=1), **changes)


def cat(uid=A, **changes):
    return cx.session("Windows", uid, row(uid, **changes), VERSION)


class Fake:
    closed = False
    version = VERSION

    def __init__(self):
        self.rows = {i:row(i) for i in (A, B)}
        self.calls, self.submissions, self.turns = [], [], []
        self.failure = None

    async def call(self, method, **params):
        self.calls.append(method)
        if method == "thread/loaded/list":
            return dict(data=list(self.rows))
        if method == "thread/list":
            assert params["useStateDbOnly"]
            return dict(data=[self.rows[A]])
        if method == "thread/read":
            assert params["includeTurns"] is False
            return dict(thread=self.rows[params["threadId"]])
        if method == "thread/turns/list":
            return dict(data=self.turns)
        if method == "thread/queue/list":
            return dict(data=self.submissions)
        if method == "thread/queue/add":
            if self.failure is Rejected:
                raise Rejected
            self.submissions.append(dict(id="Q", **params))
            if self.failure:
                raise self.failure
            return dict(queuedSubmission=self.submissions[-1])
        raise AssertionError(method)


class QueueTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.provider = cx.Codex("Windows", None, lambda: None)
        self.provider.rpc = self.rpc = Fake()
        self.provider.lock = asyncio.Lock()

    async def test_monitor_does_not_start_a_model_or_read_answers(self):
        found = await self.provider.scan()
        self.assertEqual({s.talk for s in found}, {A,B})
        self.assertTrue(set(self.rpc.calls) <= {"thread/loaded/list", "thread/list", "thread/read", "thread/turns/list"})
        self.assertFalse({"turn/start", "thread/resume", "turn/steer", "thread/start"} & METHODS)
        self.assertEqual(len(sessions.folder_names(found)), 2)

    async def test_two_user_threads_same_folder(self):
        self.rpc.rows[A].update(source="vscode", threadSource="user")
        self.rpc.rows[B].update(source="cli", threadSource="user")
        found = await self.provider.scan()
        self.assertCountEqual([s.talk for s in found], [A, B])
        self.assertEqual(len(set(sessions.folder_names(found).values())), 2)

    async def test_hide_helpers_in_index_and_individual_reads(self):
        for uid, keep in [(A,B), (B,A)]:
            for fields in [dict(source={"subagent":{"other":"guardian"}}, threadSource="guardian_review"),
                           dict(source="vscode", threadSource="guardian_review"),
                           dict(source={"subagent":"review"}), dict(parentThreadId=keep),
                           dict(source="exec"), dict(ephemeral=True)]:
                with self.subTest(uid=uid, fields=fields):
                    self.rpc.rows[uid] = row(uid, **fields)
                    self.assertEqual([s.talk for s in await self.provider.scan()], [keep])
                    self.assertEqual(await self.provider.enqueue(cat(uid), WORDS), "target")
            self.rpc.rows[uid] = row(uid)
        self.assertFalse(self.rpc.submissions)

    async def test_first_message_and_real_errors(self):
        proxy = Proxy(lambda: None)
        for message, expected in [
            (f"thread {A} is not materialized yet; thread/turns/list is unavailable before first user message",
             BeforeFirstMessage), ("permission denied", Rejected)]:
            future = proxy.pending[1] = asyncio.get_running_loop().create_future()
            proxy.dispatch(dict(id=1, error=dict(code=-32600, message=message)))
            self.assertIs(type(future.exception()), expected)
            with patch.object(cx, "list_turns", AsyncMock(side_effect=future.exception())):
                if expected is BeforeFirstMessage:
                    self.assertFalse((await self.provider._read(cat())).answers)
                else:
                    with self.assertRaises(Rejected):
                        await self.provider._read(cat())

    async def test_correct_target_and_raw_input(self):
        self.assertEqual(await self.provider.enqueue(cat(B), WORDS), "queued")
        submission, = self.rpc.submissions
        self.assertEqual(submission["threadId"], B)
        self.assertEqual(submission["input"], [dict(type="text", text=WORDS)])
        self.assertFalse(self.provider.confirmed)
        self.assertEqual(await self.provider.enqueue(cat(B), WORDS), "pending")
        self.assertEqual(len(self.rpc.submissions), 1)

    async def test_foreign_start_does_not_count(self):
        self.assertEqual(await self.provider.enqueue(cat(), WORDS), "queued")
        self.rpc.turns = [dict(id="turn", status="inProgress", items=[dict(type="userMessage", clientId="other")])]
        await self.provider.check_receipts(self.rpc, {A})
        self.assertFalse(self.provider.confirmed)
        self.rpc.turns[0]["items"][0]["clientId"] = self.rpc.submissions[0]["clientUserMessageId"]
        self.provider.receipts[next(iter(self.provider.receipts))] = True, 0
        await self.provider.check_receipts(self.rpc, {A})
        self.assertEqual(self.provider.confirmed, [(cat().key,self.rpc.submissions[0]["clientUserMessageId"],"started")])

    async def test_receipt_terminal_and_unrelated_cancellation(self):
        self.assertEqual(await self.provider.enqueue(cat(), WORDS), "queued")
        mid = self.rpc.submissions[0]["clientUserMessageId"]
        self.assertFalse(await self.provider.cancel(cat(B),mid))
        self.assertFalse(await self.provider.cancel(cat(),"other"))
        self.assertNotIn("thread/queue/delete", self.rpc.calls)
        self.rpc.turns = [dict(status="failed", items=[dict(type="userMessage",clientId=mid)])]
        await self.provider.check_receipts(self.rpc,{A})
        self.assertEqual(self.provider.finished, [(mid,"failed")])
        self.assertFalse(self.provider.running)

    async def test_queue_busy(self):
        self.rpc.rows[A]["status"] = dict(type="active", activeFlags=[])
        self.assertEqual(await self.provider.enqueue(cat(), WORDS), "queued")

    async def test_approval_changed_during_send(self):
        self.rpc.rows[A]["status"] = dict(type="active", activeFlags=["waitingOnApproval"])
        self.assertEqual(await self.provider.enqueue(cat(), WORDS), "target")
        self.assertFalse(self.rpc.submissions)

    async def test_unloaded_moved_or_wrong_identity(self):
        for wrong in [replace(cat(), talk=B), replace(cat(), machine="다른 VM"), replace(cat(), cwd="/else"),
                      replace(cat(), provider="claude"), replace(cat(), key=cat(B).key), cx.history("Windows",A,safe.HOME)]:
            self.assertEqual(await self.provider.enqueue(wrong, WORDS), "target")
        self.rpc.rows[A] = row(B)
        self.assertEqual(await self.provider.enqueue(cat(), WORDS), "target")
        del self.rpc.rows[A]
        self.assertEqual(await self.provider.enqueue(cat(), WORDS), "target")
        self.assertNotIn("thread/queue/add", self.rpc.calls)

    async def test_disconnect_after_registration(self):
        self.rpc.failure = ConnectionError
        self.assertEqual(await self.provider.enqueue(cat(), WORDS), "uncertain")
        self.assertEqual(await self.provider.enqueue(cat(), WORDS), "pending")
        with patch("codex_provider.time.monotonic", return_value=time.monotonic()+5):
            await self.provider.check_receipts(self.rpc, {A})
        self.assertEqual(self.provider.confirmed, [(cat().key, self.rpc.submissions[0]["clientUserMessageId"], "queued")])
        self.assertEqual(len(self.rpc.submissions), 1)

    async def test_external_deletion_requires_empty_queue_and_idle(self):
        mid = str(uuid.uuid4())
        await self.provider.enqueue(cat(), WORDS, mid)
        self.assertFalse(await self.provider.release_missing(cat(), mid))
        self.rpc.submissions.clear()
        self.rpc.rows[A] = row(status=dict(type="active", activeFlags=["waitingOnApproval"]))
        self.assertFalse(await self.provider.release_missing(cat(), mid))
        self.rpc.rows[A] = row()
        self.assertFalse(await self.provider.release_missing(cat(B), mid))
        self.assertFalse(await self.provider.release_missing(replace(cat(),cwd="/other"), mid))
        self.assertTrue(await self.provider.release_missing(cat(), mid))
        self.assertFalse(self.provider.receipts)
        self.assertEqual(self.rpc.calls.count("thread/queue/add"),1)
        self.assertNotIn("thread/queue/delete",self.rpc.calls)

    async def test_no_unlock_if_started_or_in_another_page(self):
        mid = str(uuid.uuid4())
        await self.provider.enqueue(cat(), WORDS, mid)
        original = self.rpc.call

        async def paged(method, **params):
            if method == "thread/queue/list" and not params.get("cursor"):
                return dict(data=[], nextCursor="more")
            return await original(method, **params)
        self.rpc.call = paged
        self.assertFalse(await self.provider.release_missing(cat(), mid))
        self.rpc.submissions.clear()
        self.rpc.turns = [dict(status="completed",items=[dict(type="userMessage",clientId=mid)])]
        self.assertFalse(await self.provider.release_missing(cat(), mid))
        self.assertIn((A,mid),self.provider.receipts)

    async def test_incomplete_queue_never_unlocks(self):
        mid = str(uuid.uuid4())
        await self.provider.enqueue(cat(), WORDS, mid)
        self.rpc.submissions[:] = [dict(id="Q")]
        with self.assertRaises(KeyError):
            await self.provider.release_missing(cat(), mid)
        self.assertIn((A,mid),self.provider.receipts)

    async def test_old_confirmation_does_not_unlock_new_request(self):
        from types import SimpleNamespace
        key = ("Windows",cat().key)
        app = SimpleNamespace(mids={key:"new"},sending={key:"new text"},receipts={key:("sending","new text")})
        demo.load_app().App.codex_result(app,key,"previous","started",True)
        self.assertEqual(app.sending[key],"new text")
        self.assertEqual(app.receipts[key],("sending","new text"))

    async def test_explicit_rejection(self):
        self.rpc.failure = Rejected
        self.assertEqual(await self.provider.enqueue(cat(), WORDS), "rejected")
        self.assertFalse(self.provider.receipts)

    async def test_size_limits(self):
        for text in ("", " ", "\x00", "한"*180000):
            self.assertEqual(await self.provider.enqueue(cat(), text), "size")
        self.assertFalse(self.rpc.calls)

    async def test_changed_server_version(self):
        self.rpc.version = "0.181.0"
        self.assertEqual(await self.provider.enqueue(cat(), WORDS), "target")
        self.assertFalse(self.rpc.submissions)


class StateTest(unittest.TestCase):
    def test_status(self):
        for flag, state in [("waitingOnApproval","approval"), ("waitingOnUserInput","waiting"), ("new","unknown")]:
            current = cat(status=dict(type="active", activeFlags=[flag]))
            self.assertEqual(current.state, state)
            self.assertTrue(sender.why_not(current))
        for kind, state in [("idle","idle"),("active","unknown"),("systemError","failed"),("notLoaded","unknown")]:
            self.assertEqual(cat(status=dict(type=kind)).state, state)

    def test_done_only_when_confirmed_and_once(self):
        tracker = sessions.Tracker("Windows")
        tracker.update([replace(cat(), state="busy")])
        self.assertEqual(tracker.update([cat()]), [])
        tracker.update([replace(cat(), state="busy")])
        done = replace(cat(), latest=("abc", "completed"))
        self.assertEqual(tracker.update([done])[0].state, "done")
        self.assertFalse(tracker.update([done]))
        tracker.seen(done.key)
        self.assertFalse(tracker.update([done]))
        self.assertEqual(tracker.cats[done.key].state, "idle")

    def test_engine_outage_isolation_and_deduplication(self):
        tracker = sessions.Tracker("Windows")
        claude = sessions.Session("Windows","claude:1","busy",pid=123)
        tracker.update([claude], "claude")
        waiting = cat(status=dict(type="active", activeFlags=["waitingOnApproval"]))
        self.assertEqual(tracker.update([waiting], "codex"), [waiting])
        tracker.fail(sessions.ProbeError("lost","연결 끊김"), "codex")
        self.assertEqual(tracker.cats[claude.key], claude)
        self.assertFalse(tracker.update([waiting], "codex"))
        tracker.update([], "claude")
        self.assertEqual(list(tracker.cats), [waiting.key])

    def test_only_final_answer(self):
        hidden = [dict(type=t, phase=p, text="제외") for t,p in
                  [("reasoning",None),("commandExecution",None),("agentMessage","commentary"),
                   ("agentMessage","partial_answer"),("agentMessage",None)]]
        final = dict(type="agentMessage",phase="final_answer",text="정답")
        turns = [dict(status="inProgress", items=[final]),
                 dict(status="completed",items=[*hidden, final],completedAt=123)]
        r = cx.read_turns(turns)
        self.assertTrue(r.unanswered)
        self.assertEqual(r.answers, [("정답",123)])

    def test_offline_history_does_not_guess_state(self):
        with tempfile.TemporaryDirectory() as root:
            day = Path(root)/"sessions"/date.today().strftime("%Y/%m/%d")
            day.mkdir(parents=True)
            path = day/f"rollout-test-{A}.jsonl"
            records = [dict(type="session_meta",payload=row()), dict(type="reasoning",payload=dict(text="비공개")),
                       dict(type="event_msg",timestamp="2026-12-30T11:00:00Z",
                            payload=dict(type="task_complete",last_agent_message="마지막"))]
            path.write_text("\n".join(map(json.dumps, records)),encoding="utf8")
            self.assertEqual(codex_history.records(Path(root)), [[A,row()["cwd"]]])
            self.assertEqual(codex_history.records(Path(root),A)[0][0], "마지막")
            records[0]["payload"]["thread_source"] = "guardian_review"
            path.write_text("\n".join(map(json.dumps, records)),encoding="utf8")
            self.assertEqual(codex_history.records(Path(root)), [])
            self.assertIsNone(codex_history.records(Path(root), A))
            self.assertFalse(codex_history.records(Path(root),"../"))
            s = cx.history("Windows", A, row()["cwd"])
            self.assertEqual((s.state,sender.why_not(s)), ("unknown","history"))
            self.assertEqual(providers.resume_command(s), "codex resume "+A)

    def test_provider_settings(self):
        for engines in (["claude"],["codex"],["claude","codex"]):
            config.check({"local":{"providers":engines}})
        for engines in (["unknown"],[],["codex","codex"],"claude"):
            with self.assertRaises(config.ConfigError):
                config.check({"local":{"providers":engines}})

    def test_filters(self):
        module = demo.load_app()
        from types import SimpleNamespace
        app = SimpleNamespace(cats=lambda:[cat(),replace(cat(B),machine="VM"),sessions.Session("VM","c","idle")],
                              watchers={"VM":SimpleNamespace(address="host"),"Windows":SimpleNamespace(address=None)},
                              history=SimpleNamespace(get=lambda:False))
        for scope, engine, count in [("Windows","Claude",0),("VM","모든 AI",2),("모든 노드","Codex",2),
                                     ("모든 노드","모든 AI",3),("VM","Claude",1)]:
            app.scope, app.engine = SimpleNamespace(get=lambda:scope), SimpleNamespace(get=lambda:engine)
            self.assertEqual(len(module.App.visible(app)), count)


class DiscoveryTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=safe.HOME)
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.enterContext(patch.dict(os.environ, APPDATA=str(root), CODEX_HOME=str(root/".codex")))
        self.which = self.enterContext(patch("codex_provider.shutil.which", return_value=None))
        self.run = self.enterContext(patch("codex_provider.subprocess.run"))
        self.run.return_value.returncode = 0
        self.run.return_value.stdout = b"codex-cli 0.180.0\n"
        self.shim = root/"npm/codex.cmd"
        self.shim.parent.mkdir()
        self.client = cx.Codex("Windows", None, lambda: None)

    def test_npm_without_path_or_node(self):
        self.shim.touch()
        native = (self.shim.parent/"node_modules/@openai/codex/node_modules/@openai/"
                  "codex-win32-x64/vendor/x86_64-pc-windows-msvc/bin/codex.exe")
        native.parent.mkdir(parents=True)
        native.touch()
        self.assertEqual(self.client.ask(), [])
        self.assertEqual(self.run.call_args.args[0], [str(native), "--version"])
        self.assertEqual(self.client.path, str(native))
        self.assertIn("공유 소켓 미확인", self.client.info)

    def test_missing_cli(self):
        self.assertEqual(self.client.ask(), [])
        self.assertIn("CLI 미감지", self.client.info)
        self.run.assert_not_called()

    def test_failed_cli(self):
        self.shim.touch()
        self.run.side_effect = OSError()
        self.assertEqual(self.client.ask(), [])
        self.assertIn("CLI 실행 실패", self.client.info)

    def test_rejected_proxy_with_history(self):
        self.shim.touch()
        socket = self.client.home/"app-server-control/app-server-control.sock"
        socket.parent.mkdir(parents=True)
        socket.touch()
        self.client.show_history = True
        with patch.object(self.client, "scan", new=lambda: None), patch("remote.wait", side_effect=ConnectionError):
            self.assertEqual(self.client.ask(), [])
        self.assertIn("서버 미연결", self.client.info)

    def test_history_does_not_duplicate_live(self):
        self.client.history_rows = [(A, "a"), (A, "a"), (B, "b"), (B, "b")]
        self.client.next_history = time.monotonic()+10
        rows = self.client.recent([cat()])
        self.assertEqual([(s.talk, sender.why_not(s)) for s in rows], [(B, "history")])
