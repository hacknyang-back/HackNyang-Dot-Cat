"""감시 목록과 분리한 사용자 선택. 예약, 알림, 전송 권한은 여기서 바꾸지 않는다."""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import time

import config
import sessions

MODES = ("혼합", "자동", "수동")
DELAYS = {"꺼짐": -1, "즉시": 0, "5분 후": 300, "30분 후": 1800}
AGES = {"꺼짐": 0, "7일 이전": 7, "30일 이전": 30, "90일 이전": 90}
DEFAULT = dict(mode="혼합", delay="꺼짐", age="꺼짐")


@lru_cache(maxsize=128)
def scope(address, engine):
    home = ""
    if not address:
        var, folder = ("CODEX_HOME", ".codex") if engine == "codex" else ("CLAUDE_CONFIG_DIR", ".claude")
        home = os.path.normcase(os.path.abspath(os.environ.get(var) or Path.home()/folder))
    return hashlib.sha256(json.dumps([address, home]).encode()).hexdigest()


def identity(address, engine, uid):
    return scope(address, engine), engine, uid


def description(s):
    if s.history:
        return "기록 전용", "실행 미확인"
    if s.block == "manual":
        return "연결 대기", "실행 미확인 · 후보 확인"
    if s.block == "writer" and s.state == "running":
        return {"inProgress": ("요청 진행 중", "승인 여부는 원래 창에서 확인"),
                "completed": ("최근 응답 종료", "대화 열림"),
                "interrupted": ("요청 중단", "대화 열림"),
                "failed": ("요청 실패", "대화 열림")}.get(
                    s.latest[1] if s.latest and s.detail != "턴 미확인" else "", ("대화 열림", "요청 상태 미확인"))
    return sessions.LABEL[s.state], s.detail


def evidence(s):
    route = ("기록" if s.history else "쓰기 잠금·색인" if s.block == "writer" else
             "Codex 공유 서버" if s.provider == "codex" else "Claude 목록")
    return " · ".join(filter(None, (*description(s), route, time.strftime("%m/%d %H:%M:%S", time.localtime(s.observed)))))


def summary(rows):
    active, unknown, history = sessions.counts(rows)
    busy = sum(s.state == "busy" for s in rows)
    wait = sum(s.state in sessions.WAIT for s in rows)
    partial = sum(description(s)[0] == "요청 진행 중" for s in rows)
    text = f"표시 {len(rows)}   실행 확인 {active}   작업 {busy}   조치 대기 {wait}   미확인 {unknown}"
    if partial:
        text += f"   승인 여부 미확인 {partial}"
    if history:
        text += f"   기록 {history}"
    return text


class Roster:
    def __init__(self, path=None):
        self.path = Path(path or Path(config.DATA)/"roster.json")
        self.options = DEFAULT.copy()
        self.entries = {}
        self.temporary = set()
        self.undo = None
        self.completed = {}
        self.automatic = set()
        self.next_change = float("inf")
        self.error = False
        try:
            raw = json.loads(self.path.read_text("utf-8"))
            for k, choices in zip(DEFAULT, (MODES, DELAYS, AGES)):
                v = raw.get(k)
                if v in choices:
                    self.options[k] = v
            for node, engine, uid, row in raw["entries"]:
                if (all(isinstance(t, str) and t for t in (node, engine, uid))
                        and engine in config.ENGINES and isinstance(row, dict)
                        and isinstance(row.get("label", ""), str)):
                    self.entries[node, engine, uid] = row
        except FileNotFoundError:
            pass
        except (OSError, TypeError, ValueError, KeyError, AttributeError, RecursionError):
            self.error = True

    def change(self, edits=None, *, temporary=None, options=None, remember=True):
        if self.error:
            raise OSError("목록 파일 확인 필요")
        entries = self.entries.copy()
        for key, row in (edits or {}).items():
            if row:
                entries[key] = row
            else:
                entries.pop(key, None)
        settings = self.options | (options or {})
        if entries != self.entries or settings != self.options:
            config.save(str(self.path), dict(**settings, entries=[[*k, v] for k,v in entries.items()]))
        if remember:
            self.undo = self.entries, self.temporary
        self.entries, self.options = entries, settings
        if temporary is not None:
            self.temporary = temporary

    def revert(self):
        if self.undo is not None:
            old, temp = self.undo
            self.change({k:old.get(k) for k in self.entries.keys() | old.keys()}, temporary=temp, remember=False)
            self.undo = None

    def restore(self, keys):
        edits = {}
        for key in keys:
            row = self.entries.get(key, {}).copy()
            row.pop("hidden", None)
            row.pop("history", None)
            edits[key] = row if row.get("manual") or row.get("keep") else None
        self.change(edits, temporary=self.temporary.difference(keys))

    def key(self, watchers, s):
        return identity(watchers[s.machine].address, s.provider, s.talk or ("?"+s.key))

    def excluded(self, address):
        node = scope(address, "codex")
        return frozenset(k[2] for k, v in self.entries.items() if k[:2] == (node, "codex")
                         and (v.get("hidden") or v.get("history"))) | frozenset(
                             k[2] for k in self.temporary if k[:2] == (node, "codex"))

    def visible(self, rows, watchers, history, protected, now=None):
        now = time.time() if now is None else now
        nodes = {scope(w.address, p): name for name,w in watchers.items() for p in w.engines}
        actual = {}
        for s in rows:
            key = self.key(watchers, s)
            previous = actual.get(key)
            if previous is None or (not s.history, s.block != "writer", s.observed) > (
                    not previous.history, previous.block != "writer", previous.observed):
                actual[key] = s
        mode = self.options["mode"]
        if mode != "자동":
            for k,v in self.entries.items():
                node, engine, uid = k
                if v.get("manual") and node in nodes and (k not in actual or actual[k].history and
                        (not history or v.get("history"))):
                    actual[k] = sessions.Session(nodes[node], "manual:"+engine+":"+uid, "unknown",
                        name=v.get("label") or uid, talk=uid, provider=engine, block="manual", capabilities=())
        result = []
        self.automatic.clear()
        self.next_change = float("inf")
        self.completed = {k:v for k,v in self.completed.items() if k in actual}
        for key,s in actual.items():
            row = self.entries.get(key, {})
            if key in self.temporary or row.get("hidden") or mode == "수동" and not row.get("manual"):
                continue
            if s.history and (not history or row.get("history")):
                continue
            delay, days = DELAYS[self.options["delay"]], AGES[self.options["age"]]
            deadline = float("inf")
            if s.history and days and s.updated:
                deadline = s.updated + days*86400
            finished = (s.state == "done" or not s.history and s.state in ("idle", "running")
                        and s.latest[1:2] == ("completed",) and s.detail != "턴 미확인")
            if finished:
                if self.completed.get(key, (None,))[0] != s.latest:
                    self.completed[key] = s.latest, now
            elif not (s.provider == "claude" and s.state == "idle"):
                self.completed.pop(key, None)
            if delay >= 0 and key in self.completed and (finished or s.provider == "claude" and s.state == "idle"):
                deadline = self.completed[key][1]+delay
            if deadline != float("inf") and not protected(s) and not row.get("keep"):
                if deadline <= now:
                    self.automatic.add(key)
                    continue
                self.next_change = min(self.next_change, deadline)
            result.append(s)
        return result
