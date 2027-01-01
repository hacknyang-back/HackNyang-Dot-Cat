"""목록의 결손, 독립 쓰기 잠금, 상태·전송 경계. 사용자 홈을 사용하지 않는다."""
import asyncio
import json
import os
from pathlib import Path
import queue
import sqlite3
import sys
import tempfile
import time
import unittest
import uuid
from contextlib import closing
from dataclasses import replace
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import safe
import codex_history as history
import codex_provider as cx
import codex_rpc
import providers
import sender
import sessions
import win_send
from test_codex import A, B, Fake, cat, row


class Discovery(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.c = cx.Codex("Windows", None, lambda: None)
        self.c.lock = asyncio.Lock()
        self.rpc = self.c.rpc = Fake()
        self.call = self.rpc.call

    async def test_bad_index_is_not_authoritative(self):
        async def call(method, **params):
            if method == "thread/list":
                return dict(data=[row(A, threadSource="guardian_review"), row(B, cwd=None)])
            return await self.call(method, **params)
        self.rpc.call = call
        self.assertEqual({s.talk for s in await self.c.scan()}, {A, B})
        self.rpc.rows[A].update(threadSource="guardian_review")
        self.assertEqual([s.talk for s in await self.c.scan()], [B])
        self.assertEqual(self.c.hidden, {A})

    async def test_single_timeout_and_recovery(self):
        await self.c.scan()
        async def call(method, **params):
            if method == "thread/list":
                raise asyncio.TimeoutError
            if method == "thread/read" and params["threadId"] == B:
                await asyncio.sleep(5)
            return await self.call(method, **params)
        self.rpc.call = call
        start = time.monotonic()
        rows = {s.talk:s for s in await self.c.scan()}
        self.assertLess(time.monotonic()-start, 4)
        self.assertEqual(rows[A].state, "idle")
        self.assertEqual(rows[B].cwd, row(B)["cwd"])
        self.assertEqual(rows[B].state, "unknown")
        self.assertEqual(await self.c.enqueue(rows[B], "test"), "target")
        self.rpc.call = self.call
        self.assertEqual([s.state for s in await self.c.scan()], ["idle", "idle"])

    async def test_first_read_turn_failure_keeps_identity(self):
        async def call(method, **params):
            if method == "thread/turns/list":
                raise codex_rpc.Rejected
            return await self.call(method, **params)
        self.rpc.call = call
        self.assertEqual([s.state for s in await self.c.scan()], ["unknown"]*2)
        self.rpc.call = self.call
        self.assertEqual([s.state for s in await self.c.scan()], ["idle"]*2)

    async def test_same_timestamp_and_compaction(self):
        self.rpc.turns = [dict(id="t1", status="completed")]
        await self.c.scan()
        self.rpc.turns = [dict(id="t2", status="interrupted")]
        proxy = codex_rpc.Proxy(lambda:None, self.c.changed)
        proxy.dispatch(dict(method="thread/compacted", params=dict(threadId=A)))
        proxy.dispatch(dict(method="thread/started", params=dict(thread=dict(id=B))))
        self.assertEqual([s.state for s in await self.c.scan()], ["stopped"]*2)
        self.rpc.turns = [dict(id="t3", status="completed")]
        with patch("codex_provider.time.monotonic", return_value=time.monotonic()+14):
            self.assertEqual([s.latest[0] for s in await self.c.scan()], ["t3"]*2)

    async def test_scale_and_paging(self):
        ids = [str(uuid.uuid4()) for _ in range(120)]
        for n in (1, 5, 10, 20, 60, 120):
            self.rpc.rows = {uid:row(uid) for uid in ids[:n]}
            async def call(method, **params):
                if method == "thread/loaded/list":
                    return (dict(data=ids[99:n]) if params["cursor"]
                            else dict(data=ids[:min(n,100)], nextCursor="next" if n>100 else None))
                if method == "thread/list":
                    return dict(data=[row(uid) for uid in params["includedThreadIds"]])
                return await self.call(method, **params)
            self.rpc.call = call
            rows = await self.c.scan()
            self.assertCountEqual([s.talk for s in rows], ids[:n])
            self.assertEqual(len(set(sessions.folder_names(rows).values())), n)

    async def test_partial_loaded_cursor_never_sends(self):
        async def cycle(method, **params):
            return dict(data=[A], nextCursor="again")
        self.rpc.call = cycle
        self.assertEqual(await self.c.enqueue(cat(), "test"), "target")
        self.assertFalse(self.rpc.submissions)

    async def test_writer_only_queue_and_cancel_locked(self):
        self.c.writing = {A:replace(cat(), state="running", block="writer", capabilities=())}
        self.c.next_writer = time.monotonic()+60
        with patch.object(self.c, "shared", return_value=[cat(B)]):
            rows = {s.talk:s for s in self.c.ask()}
            self.assertEqual(len(rows),2)
            self.assertEqual(await self.c.enqueue(rows[A], "test"), "target")
            self.c.receipts[A,"mid"] = True, 0
            self.assertFalse(await self.c.cancel(rows[A], "mid"))
            self.assertFalse(await self.c.release_missing(rows[A], "mid"))
            self.assertFalse(self.rpc.calls)
        with patch.object(self.c, "shared", return_value=[cat(),cat(B)]):
            self.assertEqual(len(self.c.ask()), 2)


class Recovery(unittest.TestCase):
    def test_long_turn_survives_missing_history_index(self):
        tracker = sessions.Tracker("Windows")
        source = replace(cat(), state="running", block="writer", capabilities=())
        progress = replace(source, latest=("t","inProgress"))
        done = replace(source, latest=("t","completed"))
        self.assertFalse(tracker.update([progress]))
        for _ in range(1600):
            self.assertFalse(tracker.update([source]))
            self.assertEqual(tracker.cats[source.key].state, "running")
        notice, = tracker.update([done])
        self.assertEqual(notice.state, "done")
        self.assertTrue(sender.why_not(notice))
        self.assertFalse(tracker.update([done]))
        self.assertFalse(tracker.update([source]))
        self.assertFalse(tracker.update([done]))
        tracker.seen(source.key)
        self.assertFalse(tracker.update([source]))
        self.assertFalse(tracker.update([done]))
        tracker.update([progress])
        self.assertFalse(tracker.update([replace(done, cwd="another")]))

    def test_first_ssh_snapshot_precedes_slow_writer_only_once(self):
        client = cx.Codex("lab", object(), lambda: None)
        client.has_locks = True
        events = []
        client.first_shared = lambda rows: events.append(rows)
        def slow(*_):
            events.append("checked")
            client.writing = {B:replace(cat(B), state="running", block="writer", capabilities=())}
        with patch.object(client, "shared", side_effect=lambda:[cat()]), patch.object(client, "refresh_writers", slow):
            self.assertEqual(len(client.ask()), 2)
            self.assertEqual(len(client.ask()), 2)
        self.assertEqual(events, [[cat()], "checked", "checked"])

    def test_remote_socket_after_disconnect_and_failed_retries(self):
        class Node:
            probes = 0

            async def codex_probe(self):
                self.probes += 1
                return "codex-cli 0.180.0\nlocks\n"

        node = Node()
        client = cx.Codex("lab", node, lambda: None)
        client.rpc = Fake()
        client.socket = True
        client.next_probe = time.monotonic()+15
        with patch.object(client, "scan", return_value=[cat()]):
            self.assertTrue(client.shared())
            self.assertEqual(node.probes, 0)
            client.rpc.closed = True
            self.assertFalse(client.shared())
            self.assertEqual(node.probes, 1)
        client.socket = True
        client.next_probe = time.monotonic()+4
        deadline = client.next_probe
        with patch.object(client, "scan", side_effect=ConnectionError):
            for _ in range(3):
                with self.assertRaises(sessions.ProbeError):
                    client.shared()
                self.assertEqual(client.next_probe, deadline)

    def test_loss_history_recovery_and_exit(self):
        p = sessions.Presence()
        p.merge([cat(),cat(B)])
        lost = p.merge([cat(B), cx.history("Windows", A, "old")])
        self.assertEqual(sessions.counts(lost), (1,1,0))
        missing, = [s for s in lost if s.talk == A]
        self.assertTrue(sender.why_not(missing))
        self.assertEqual(missing.cwd, cat().cwd)
        self.assertEqual(sessions.counts(p.merge([cat(),cat(B)])), (2,0,0))
        self.assertEqual(len(p.merge([])), 2)
        self.assertFalse(p.merge([]))
        self.assertEqual(p.departures, 2)

    def test_duplicate_and_corrupt_claude_rows(self):
        entry = dict(sessionId="test", pid=211, cwd="C:/work", status="busy")
        rows = sessions.parse("pc", json.dumps([entry, entry, None]))
        self.assertEqual((len(rows), rows.invalid), (1,1))
        dup, = sessions.parse("pc", json.dumps([entry, dict(entry,pid=212)]))
        self.assertTrue(sender.why_not(dup))
        self.assertEqual(dup.state,"unknown")
        bg, = sessions.parse("pc", json.dumps([entry,dict(entry,id="background")]))
        self.assertEqual(bg, rows[0])

    def test_reused_terminal_and_resumed_id(self):
        p = sessions.Presence()
        for pid, talk in [(1,"a"),(1,"b"),(2,"b")]:
            row, = sessions.parse("pc", json.dumps([dict(sessionId=talk, pid=pid, cwd="/w", status="idle")]))
            self.assertEqual(p.merge([row]), [row])

    def test_ambiguous_windows_target_is_locked(self):
        row = dict(pid=222, sessionId="a", cwd="/lab", status="idle")
        for conflict in [dict(row, sessionId="b"), None, dict(row, id="job", status="waiting"),
                         dict(row, id="job", cwd="/changed")]:
            parsed = sessions.parse("pc", json.dumps([row, conflict]))
            with patch.object(sessions, "ask_here", return_value=parsed):
                self.assertFalse(win_send.ready(222, "a"))

    def test_completed_background_is_not_running(self):
        rows = sessions.parse("pc", json.dumps([dict(id="job", state="done")]))
        self.assertEqual(sessions.counts(rows), (0,0,0))

    def test_lock_release_is_never_cached(self):
        cache = {}
        with tempfile.TemporaryDirectory(dir=safe.HOME) as folder:
            home = Path(folder)
            with closing(sqlite3.connect(home/"state_5.sqlite")) as db, \
                    closing(sqlite3.connect(home/"thread_history_1.sqlite")) as turns:
                for conn in db, turns:
                    conn.execute("PRAGMA journal_mode=WAL")
                db.execute("CREATE TABLE threads(id,cwd,source,thread_source,agent_role,agent_nickname,attached_thread_parent_id,archived)")
                db.execute("INSERT INTO threads VALUES(?, '/lab','cli','user',NULL,NULL,NULL,0)", (A,))
                db.commit()
                turns.execute("CREATE TABLE thread_turns(thread_id,turn_id,status,rollout_ordinal)")
                turns.execute("INSERT INTO thread_turns VALUES(?, 't', 'completed', 0)", (A,))
                turns.commit()
                with patch.object(history, "locked_ids", side_effect=[({A},0),({A},256),(set(),0)]):
                    self.assertEqual(history.writers(home, cache=cache)["rows"], [[A,"/lab","t","completed"]])
                    self.assertTrue(cache)
                    with patch.object(history, "metadata", side_effect=AssertionError):
                        self.assertEqual(history.writers(home, cache=cache)["offset"], 256)
                        self.assertFalse(history.writers(home, cache=cache)["rows"])
                self.assertFalse(cache)

    def test_diagnostic_no_identifiers(self):
        w = providers.Watcher("private-node", None, 2, queue.Queue(), lambda:None, ["codex"])
        info = w.diagnose("codex", [cat(),cx.history("private-node", B, safe.HOME)])
        self.assertIn("확인 1", info)
        self.assertIn("기록 1", info)
        for text in (safe.HOME, "private-node", A, B):
            self.assertNotIn(text, info)

    def test_writer_requires_active_lock_user_and_metadata(self):
        with tempfile.TemporaryDirectory(dir=safe.HOME) as folder:
            home = Path(folder)
            locks = home/"thread-writer-locks"
            locks.mkdir()
            for uid in A,B:
                (locks/(uid+".lock")).touch()
            db = sqlite3.connect(home/"state_5.sqlite")
            try:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("CREATE TABLE threads(id,cwd,source,thread_source,agent_role,agent_nickname,attached_thread_parent_id,archived)")
                db.executemany("INSERT INTO threads VALUES(?, '/lab','cli',?,NULL,NULL,NULL,0)",
                               [(A,"user"), (B,"guardian_review")])
                db.commit()
                self.assertFalse(history.writers(home)["rows"])
                with patch.object(history, "windows_locked", return_value=True):
                    data = history.writers(home)
                    self.assertEqual(data["rows"], [[A,"/lab","",""]])
                    self.assertEqual(data["excluded"],1)
            finally:
                db.close()

    def test_extended_path(self):
        self.assertEqual(history.display_path(r"\\?\C:\lab"), r"C:\lab")
        self.assertEqual(history.display_path(r"\\?\UNC\share\lab"), r"\\share\lab")
        for path in (r"\\?\C:\odd. ", "/lab", r"\\?\Volume{1}\lab"):
            self.assertEqual(history.display_path(path),path)
