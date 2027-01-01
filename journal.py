"""선택한 작업만 기록한다. 대화, AI 이름표와 오류 원문은 받지 않는다."""
import hashlib
import os
import sqlite3
import time
import uuid
from pathlib import Path

import config

STATES = ("진행", "보류", "완료", "보관")
DELIVERY = dict(sending="요청 중", uncertain="등록 미확인", queued="예약 등록", started="시작 확인",
                completed="턴 완료", failed="턴 실패", interrupted="턴 중단", cancelled="예약 취소",
                observed="활동 관측 · 입력 미확인", rejected="전달 실패", released="직접 확인 후 잠금 해제")
ACTIVE = ("sending", "uncertain", "queued")
SCHEMA = """
CREATE TABLE IF NOT EXISTS projects(
 node TEXT, cwd TEXT, title TEXT DEFAULT '', link TEXT DEFAULT '', pin INTEGER DEFAULT 0,
 PRIMARY KEY(node,cwd));
CREATE TABLE IF NOT EXISTS tasks(
 id INTEGER PRIMARY KEY AUTOINCREMENT, node TEXT, machine TEXT, cwd TEXT, engine TEXT, talk TEXT,
 title TEXT, stage TEXT, memo TEXT, issues TEXT, evidence TEXT, draft TEXT, expires INTEGER,
 created INTEGER, updated INTEGER, finished INTEGER, watching INTEGER, last TEXT, git TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS target ON tasks(node,engine,talk,cwd,watching);
CREATE INDEX IF NOT EXISTS recent ON tasks(updated DESC,id DESC);
CREATE TABLE IF NOT EXISTS events(
 task INTEGER REFERENCES tasks(id) ON DELETE CASCADE, at INTEGER, source TEXT, label TEXT);
CREATE INDEX IF NOT EXISTS timeline ON events(task,at);
CREATE TABLE IF NOT EXISTS delivery(
 mid TEXT PRIMARY KEY, node TEXT, engine TEXT, talk TEXT, status TEXT, updated INTEGER,
 task INTEGER REFERENCES tasks(id) ON DELETE SET NULL);
CREATE UNIQUE INDEX IF NOT EXISTS guard ON delivery(node,engine,talk)
 WHERE status IN ('sending','uncertain','queued');
"""
SELECT = """SELECT t.*,p.title project,p.link,p.pin FROM tasks t
            JOIN projects p ON t.node=p.node AND t.cwd=p.cwd """


def node_key(address):
    # SSH 별칭/계정을 포함한다. 표시 이름만 고쳐도 이력이 이어진다.
    return hashlib.sha256((address or "local:").encode()).hexdigest()


def stamp():
    return int(time.time())


class Journal:
    """Tk 스레드 하나에서만 열고 쓴다. 새 전송은 디스크에 잠금이 생긴 뒤에만 허용한다."""
    def __init__(self, path=None):
        path = Path(path or os.path.join(config.DATA, "tasks.sqlite3"))
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=.15)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("PRAGMA foreign_keys=ON; PRAGMA secure_delete=ON;" + SCHEMA)
        with self.db:
            self.db.execute("UPDATE delivery SET status='uncertain' WHERE status='sending'")
        self.expire()
        self.reload()

    def reload(self):
        self.projects = {(r["node"], r["cwd"]): r for r in self.db.execute("SELECT * FROM projects")}
        self.watched = {(r["node"], r["engine"], r["talk"], r["cwd"]): (r["id"], r["last"])
                        for r in self.db.execute("SELECT node,engine,talk,cwd,id,last FROM tasks WHERE watching=1")}

    def expire(self):
        now = stamp()
        with self.db:
            self.db.execute("UPDATE tasks SET draft='',expires=NULL WHERE expires<=?", (now,))
            self.db.execute("""DELETE FROM delivery WHERE updated<? AND
                             status NOT IN ('sending','uncertain','queued')""", (now-30*86400,))

    def get(self, task):
        return self.db.execute(SELECT+"WHERE t.id=?", (task,)).fetchone()

    def search(self, text="", stage="", day="", machine="", engine="", offset=0):
        where, values = [], []
        for key, val in (("stage", stage), ("machine", machine), ("engine", engine)):
            if val:
                where.append("t."+key+"=?")
                values.append(val)
        if day:
            where.append("date(t.updated,'unixepoch','localtime')=?")
            values.append(day)
        if text:
            where.append("""instr(lower(t.title||char(10)||t.cwd||char(10)||p.title||char(10)||p.link||
                       char(10)||t.memo||char(10)||t.issues||char(10)||t.evidence||char(10)||t.git||
                       char(10)||t.talk),lower(?))>0""")
            values.append(text)
        summary = SELECT.replace("t.*", "t.id,t.updated,t.stage,t.machine,t.engine,t.cwd,t.title")
        return self.db.execute(summary+("WHERE "+" AND ".join(where) if where else "")+
                               " ORDER BY t.updated DESC,t.id DESC LIMIT 101 OFFSET ?", (*values, offset)).fetchall()

    def event(self, task, source, label):
        if task:
            self.db.execute("INSERT INTO events VALUES(?,?,?,?)", (task, stamp(), source, label))

    def save(self, key, machine, *, title, stage, project="", link="", pin=0, memo="", issues="",
             evidence="", draft="", days=0, task=None):
        node, engine, talk, cwd = key
        if not talk or not cwd or stage not in STATES or days not in (0, 1, 7, 30, 90):
            raise ValueError("대화 ID와 경로, 보관 기간을 확인하세요.")
        now = stamp()
        old = self.get(task) if task else None
        if task and (not old or tuple(old[f] for f in ("node","engine","talk","cwd")) != key):
            raise ValueError("작업이 변경되었어요.")
        watching = int(stage in ("진행", "보류"))
        finished = now if stage == "완료" else None
        if old and stage in ("완료","보관"):
            finished = old["finished"] or finished
        expires = now+days*86400 if days and draft else None
        if old and draft == old["draft"] and days and old["expires"]:
            expires = min(expires, old["expires"])
        with self.db:
            self.db.execute("""INSERT INTO projects VALUES(?,?,?,?,?) ON CONFLICT(node,cwd) DO UPDATE SET
                             title=excluded.title,link=excluded.link,pin=excluded.pin""",
                            (node, cwd, project, link, pin))
            if watching:
                previous = self.watched.get(key)
                if previous and previous[0] != task:
                    self.db.execute("UPDATE tasks SET watching=0 WHERE id=?", (previous[0],))
                    self.event(previous[0], "사용자", "다른 작업으로 관측 전환")
            if not task:
                task = self.db.execute("""INSERT INTO tasks(node,engine,talk,cwd,machine,created,last)
                                       VALUES(?,?,?,?,?,?,'')""", (*key, machine, now)).lastrowid
            self.db.execute("""UPDATE tasks SET title=?,stage=?,memo=?,issues=?,evidence=?,draft=?,
                             expires=?,updated=?,finished=?,watching=? WHERE id=?""",
                            (title, stage, memo, issues, evidence, draft if days else "", expires,
                             now, finished, watching, task))
            self.event(task, "사용자", stage if not old or stage != old["stage"] else "기록 수정")
        self.reload()
        return task

    def observe(self, key, state):
        match = self.watched.get(key)
        if match and match[1] != state:
            task = match[0]
            with self.db:
                self.event(task, "관측", state)
                self.db.execute("UPDATE tasks SET last=?,updated=? WHERE id=?", (state, stamp(), task))
            self.watched[key] = task, state

    def git(self, task, report):
        with self.db:
            self.db.execute("UPDATE tasks SET git=?,updated=? WHERE id=?", (report, stamp(), task))
            self.event(task, "로컬 Git", report)

    def delete(self, task):
        with self.db:
            self.db.execute("DELETE FROM tasks WHERE id=?", (task,))
            self.db.execute("""DELETE FROM projects WHERE NOT EXISTS
                            (SELECT 1 FROM tasks t WHERE t.node=projects.node AND t.cwd=projects.cwd)""")
        self.reload()

    def reserve(self, key):
        mid = str(uuid.uuid4())
        task = self.watched.get(key, (None,))[0]
        with self.db:
            self.db.execute("INSERT INTO delivery VALUES(?,?,?,?,?,?,?)",
                            (mid, *key[:3], "sending", stamp(), task))
            self.event(task, "전달", DELIVERY["sending"])
        return mid

    def pending(self, node):
        return self.db.execute("""SELECT * FROM delivery WHERE node=? AND status IN
                               ('sending','uncertain','queued','started')""", (node,)).fetchall()

    def outcome(self, mid, status):
        with self.db:
            row = self.db.execute("SELECT * FROM delivery WHERE mid=?", (mid,)).fetchone()
            if not row or row["status"] == status or row["status"] not in (*ACTIVE, "started"):
                return
            if row["status"] == "started" and status not in ("completed", "failed", "interrupted"):
                return
            if row["status"] == "queued" and status == "uncertain":
                return
            self.db.execute("UPDATE delivery SET status=?,updated=? WHERE mid=?", (status, stamp(), mid))
            self.event(row["task"], "전달", DELIVERY[status])
