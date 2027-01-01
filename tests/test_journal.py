import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch

import safe
from journal import Journal, node_key


class JournalTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(safe.HOME)/self._testMethodName
        self.j = Journal(self.path)
        self.addCleanup(lambda: self.j.db.close())
        self.key = node_key(None), "codex", "A", "D:/한글"
        self.secret = " 원문\n```한글\n🐱&%$ \n"*300

    def reopen(self):
        self.j.db.close()
        self.j = Journal(self.path)

    def save(self, key=None, **kw):
        return self.j.save(key or self.key, "노트북", title="검색", **dict({"stage":"진행"}, **kw))

    def test_isolation(self):
        keys = [self.key, (node_key("u@linux"), *self.key[1:]),
                (self.key[0], "claude", *self.key[2:]), (*self.key[:2], "B", self.key[-1])]
        for key in keys:
            self.save(key, link="고양이")
        self.reopen()
        self.assertEqual(len(self.j.watched), 4)
        self.assertEqual(len(self.j.search("고양이")), 4)
        self.assertEqual(len(self.j.search(engine="claude")), 1)
        self.assertEqual(len(self.j.search("%")), 0)

    def test_user_state(self):
        task = self.save(stage="보류", issues="검색 실패")
        for state in ("응답 종료", "응답 종료", "연결 끊김"):
            self.j.observe(self.key, state)
        self.assertEqual(self.j.get(task)["stage"], "보류")
        self.assertEqual(len(self.j.db.execute("SELECT * FROM events").fetchall()), 3)
        other = self.save()
        self.assertFalse(self.j.get(task)["watching"])
        self.save(task=other, stage="완료")
        self.assertTrue(self.j.get(other)["finished"])
        self.assertFalse(self.j.watched)
        self.save(task=task)
        self.assertEqual(self.j.watched[self.key][0], task)

    def test_no_text_by_default(self):
        task = self.save(draft=self.secret)
        self.reopen()
        self.assertFalse(self.j.get(task)["draft"])
        self.assertNotIn(self.secret[:12].encode(), self.path.read_bytes())

    def test_expiry_and_delete(self):
        with patch("journal.stamp", return_value=1):
            task = self.save(days=1, draft=self.secret)
            self.assertEqual(self.j.get(task)["draft"], self.secret)
        self.reopen()
        self.assertFalse(self.j.get(task)["draft"])
        self.j.delete(task)
        self.assertFalse(self.j.search())
        self.assertFalse(self.j.projects)
        self.assertFalse(list(self.j.db.execute("SELECT * FROM events")))

    def test_reconnect_only_observes_the_matching_node(self):
        from continuity import Continuity
        from types import SimpleNamespace
        import sessions

        self.save()
        mid = self.j.reserve(self.key)
        self.j.outcome(mid, "queued")
        self.reopen()
        app = Continuity()
        app.book, app.mids, app.receipts = self.j, {}, {}
        watcher = SimpleNamespace(address="u@linux", providers={"codex":SimpleNamespace(receipts={}, running={})})
        app.restore(watcher)
        self.assertFalse(watcher.pending)
        watcher.address = None
        app.watchers = {"local": watcher}
        app.restore(watcher)
        cat = sessions.Session("local", "codex:A", "busy", self.key[-1], talk="A", provider="codex")
        app.observe(watcher, {}, {cat.key:cat})
        self.assertEqual(watcher.providers["codex"].receipts, {("A",mid):(True,0)})
        self.assertEqual(app.receipts, {("local",cat.key):("queued","")})
        app.record_result(("local", cat.key), "started")
        self.assertFalse(watcher.pending)
        self.assertEqual(self.j.pending(self.key[0])[0]["status"], "started")

    def test_no_replay_after_crash(self):
        task = self.save()
        mid = self.j.reserve(self.key)
        self.j.delete(task)
        self.reopen()
        self.assertEqual(self.j.pending(self.key[0])[0]["status"], "uncertain")
        with self.assertRaises(sqlite3.IntegrityError):
            self.j.reserve(self.key)
        self.j.outcome(mid, "queued")
        self.reopen()
        self.assertEqual(self.j.pending(self.key[0])[0]["mid"], mid)
        self.j.outcome(mid, "started")
        self.j.outcome(mid, "queued")
        self.j.outcome(mid, "interrupted")
        self.assertFalse(self.j.pending(self.key[0]))
        self.assertNotEqual(self.j.reserve(self.key), mid)
