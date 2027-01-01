"""공유 Codex 서버의 읽기와 큐. 새 서버, resume, turn/start, 키 입력은 쓰지 않는다."""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from dataclasses import replace
from pathlib import Path

import answers
import codex_history
import config
import sessions
from codex_history import UUID, user_thread
from sessions import Session, ProbeError

sys.path.append(os.path.join(config.HERE, "libs"))

QUEUE_VERSIONS = {"0.180.0"}
MAX_LOADED = 100
READ = ("read", "resume")
QUEUE = READ + ("send", "queue")


def status(value):
    kind = value.get("type")
    if kind == "active":
        flags = value.get("activeFlags")
        if isinstance(flags, list):
            if "waitingOnApproval" in flags:
                return "approval", "원래 CLI에서 승인하세요"
            if "waitingOnUserInput" in flags:
                return "waiting", "사용자 응답 대기"
            if not flags:
                return "busy", ""
    if kind == "idle":
        return "idle", ""
    if kind == "systemError":
        return "failed", "서버 오류"
    return "unknown", "실행 상태 확인 불가"


class HiddenThread(ValueError):
    pass


def session(machine, uid, row, version):
    if row.get("id") != uid or not UUID.fullmatch(uid) or not isinstance(row.get("cwd"), str):
        raise ValueError
    if not user_thread(row):
        raise HiddenThread
    state, detail = status(row.get("status") or {})
    block = ""
    if version not in QUEUE_VERSIONS:
        block = "version"
    elif state == "failed" or not row["cwd"] or row.get("ephemeral") is not False:
        block = "read-only"
    return Session(machine, "codex:"+uid, state, row["cwd"], talk=uid, provider="codex",
                   detail=detail, block=block, capabilities=READ if block else QUEUE)


def history(machine, uid, cwd):
    if not UUID.fullmatch(uid) or not isinstance(cwd, str):
        raise ValueError
    return Session(machine, "codex:"+uid, "unknown", cwd, talk=uid, provider="codex", history=True,
                   block="history", detail="기록만 · 실행 미확인", capabilities=READ)


def read_turns(turns):
    reading = answers.Reading(now=time.time())
    for turn in reversed(turns):
        reading.unanswered = True
        if turn.get("status") != "completed":
            continue
        # 최종 답으로 명시된 메시지만 허용한다. 도구/시스템/추론/진행 메시지는 제외한다.
        texts = [i["text"] for i in turn["items"] if i.get("type") == "agentMessage"
                 and i.get("phase") == "final_answer" and isinstance(i.get("text"), str)]
        if texts:
            stamp = turn.get("completedAt")
            if type(stamp) not in (float, int) or not 0 < stamp < 32503680000:
                stamp = None
            reading.answers.append(("\n\n".join(texts), stamp))
            reading.unanswered = False
    return reading


async def loaded(rpc):
    ids, cursor = set(), None
    for _ in range(10):
        page = await rpc.call("thread/loaded/list", limit=MAX_LOADED, cursor=cursor)
        for uid in page["data"]:
            if not UUID.fullmatch(uid) or len(ids) >= MAX_LOADED:
                raise ValueError
            ids.add(uid)
        cursor = page.get("nextCursor")
        if not cursor:
            return ids
    raise ValueError


async def read_one(rpc, machine, uid):
    row = (await rpc.call("thread/read", threadId=uid, includeTurns=False))["thread"]
    return session(machine, uid, row, rpc.version), row["updatedAt"]


async def list_turns(rpc, uid, view, limit):
    return (await rpc.call("thread/turns/list", threadId=uid, sortDirection="desc",
                           itemsView=view, limit=limit))["data"]


class Codex:
    name = "codex"

    def __init__(self, machine, node, wake):
        self.machine, self.node, self.wake = machine, node, wake
        self.rpc = self.lock = None
        self.info = "확인 중"
        self.path = self.version = ""
        self.socket = False
        self.home = Path(os.environ.get("CODEX_HOME") or Path.home()/".codex")
        self.next_probe = self.next_history = 0
        self.show_history = False
        self.history_rows = []
        self.cache = {}
        self.changed = set()
        self.stopped = False
        self.receipts = {}  # (UUID, clientUserMessageId) -> (등록 여부, 다음 조회 시각)
        self.confirmed = []
        self.running = {}
        self.finished = []

    def executable(self):
        # GUI에서 npm이나 node가 PATH에 없을 수 있다. 버전 검사와 proxy에 같은 파일을 쓴다.
        from codex_rpc import executable
        self.path = ""
        candidates = [shutil.which("codex.exe"), shutil.which("codex.cmd")]
        roaming = os.environ.get("APPDATA")
        if roaming and Path(roaming).is_absolute():
            shim = Path(roaming)/"npm/codex.cmd"
            if shim.is_file():
                candidates.append(str(shim))
        seen = set()
        for candidate in filter(None, candidates):
            path = executable(candidate)
            if path in seen:
                continue
            seen.add(path)
            self.path = path
            try:
                result = subprocess.run([path, "--version"], stdin=-3, stdout=-1, stderr=-3,
                                        timeout=4, creationflags=sessions.NO_WINDOW)
            except (OSError, subprocess.TimeoutExpired):
                continue
            report = result.stdout[:100].decode("ascii", "ignore").strip()
            if result.returncode == 0 and re.match(r"^codex-cli [\w.+-]+", report):
                return report
        return ""

    def ask(self):
        now = time.monotonic()
        if not self.rpc or self.rpc.closed:
            if now >= self.next_probe:
                if self.node:
                    import remote
                    report = remote.wait(self.node.codex_probe(), sessions.TIMEOUT)
                else:
                    report = self.executable()
                match = re.search(r"^codex-cli ([\w.+-]+)", report, re.M)
                self.version = match[1] if match else ""
                self.socket = "socket" in report.splitlines()
                self.next_probe = now + (15 if self.node or not self.version else 120)
            if not self.node:
                self.socket = (self.home/"app-server-control/app-server-control.sock").exists()
            if not self.socket or not self.version:
                if self.version:
                    self.info = f"CLI {self.version} · 공유 소켓 미확인 · 같은 계정의 CODEX_HOME 확인"
                elif self.path:
                    self.info = "CLI 실행 실패 · codex --version과 npm 설치 확인"
                else:
                    self.info = "CLI 미감지 · 설치와 PATH 확인"
                if self.cache and not self.show_history:
                    raise ProbeError("unknown", self.info)
                return self.recent([]) if self.show_history else []
        import remote
        try:
            active = remote.wait(self.scan(), sessions.TIMEOUT)
        except ProbeError:
            raise
        except Exception:
            self.next_probe = 0
            self.info = f"CLI {self.version} · 서버 미연결 · 공유 서버와 proxy 지원 확인"
            if self.show_history:
                return self.recent([])
            raise ProbeError("unknown", self.info)
        return active + (self.recent(active) if self.show_history else [])

    def offline(self, target=""):
        if self.node:
            code = Path(config.HERE, "codex_history.py").read_bytes()
            raw = self.node.run('exec python3 -I -X utf8 - "$1"', target, data=code)
            return json.loads(raw)
        return codex_history.records(self.home, target)

    def recent(self, active):
        if time.monotonic() >= self.next_history:
            self.next_history = time.monotonic() + 30
            rows = []
            try:
                if self.rpc and not self.rpc.closed:
                    import remote
                    recent = remote.wait(self.rpc.call("thread/list", limit=8, sourceKinds=["cli"],
                                                     useStateDbOnly=True, sortKey="updated_at"), 8)
                    rows = [(r["id"], r["cwd"]) for r in recent["data"] if user_thread(r)]
            except Exception:
                pass
            try:
                rows += self.offline()
            except Exception:
                self.info += " · 기록 일부 미확인"
            self.history_rows = rows[:16]
        ids = {s.talk for s in active}
        result = []
        for pair in self.history_rows:
            try:
                uid, cwd = pair
                if uid not in ids:
                    result.append(history(self.machine, uid, cwd))
                    ids.add(uid)
            except (TypeError, ValueError):
                continue
        return result[:8]

    async def scan(self):
        import asyncio
        from codex_rpc import Proxy, Rejected
        if self.stopped:
            return []
        if not self.rpc or self.rpc.closed:
            if self.rpc:
                await self.rpc.close()
            self.rpc = Proxy(self.wake, self.changed)
            try:
                await self.rpc.open(self.node, self.path)
            except BaseException:
                await self.rpc.close()
                raise
            self.cache.clear()
            self.lock = asyncio.Lock()
        rpc = self.rpc
        self.info = f"CLI {self.version} · 서버 {rpc.version or '버전 미상'}"
        try:
            ids = await loaded(rpc)
            dirty = self.changed.copy()
            self.changed.clear()
            # 여러 대화가 있으면 영구 저장된 메타데이터를 한 번에 받는다.
            # 저장 전이거나 인덱스에 없는 대화는 개별 조회로 확인한다.
            indexed = {}
            if len(ids) > 1:
                try:
                    page = await rpc.call("thread/list", includedThreadIds=sorted(ids),
                                          limit=len(ids), useStateDbOnly=True)
                    indexed = {r["id"]: r for r in page["data"] if r["id"] in ids
                               and r.get("status", {}).get("type") in ("active", "idle", "systemError")}
                except (Rejected, KeyError, TypeError, AttributeError):
                    pass
            found = []
            for uid in sorted(ids):
                try:
                    if uid in indexed:
                        s = session(self.machine, uid, indexed[uid], rpc.version)
                        stamp = indexed[uid]["updatedAt"]
                    else:
                        s, stamp = await read_one(rpc, self.machine, uid)
                    last = self.cache.get(uid)
                    if s.state == "idle":
                        if (uid not in dirty and last and last[0] == stamp and
                                (not last[1] or last[1][1] != "inProgress")
                                and uid not in {u for u, _ in self.receipts}):
                            s = replace(s, latest=last[1])
                        else:
                            try:
                                turns = await list_turns(rpc, uid, "notLoaded", 1)
                                if turns:
                                    turn = turns[0]
                                    s = replace(s, latest=(turn["id"], turn["status"]))
                            except Rejected:
                                pass  # 첫 글 전에는 턴 자체가 없다
                        if s.latest and s.latest[1] in ("failed", "interrupted"):
                            s = replace(s, state="failed" if s.latest[1] == "failed" else "stopped")
                        elif s.latest and s.latest[1] == "inProgress":
                            s = replace(s, state="unknown", detail="상태 동기화 중")
                    self.cache[uid] = stamp, s.latest
                except HiddenThread:
                    self.cache.pop(uid, None)
                    continue
                except (Rejected, KeyError, ValueError, TypeError, AttributeError):
                    if uid not in self.cache:
                        continue
                    s = replace(history(self.machine, uid, ""), history=False, block="read-only",
                                detail="상태 확인 불가")
                found.append(s)
            self.cache = {k:v for k,v in self.cache.items() if k in ids}
            await self.check_receipts(rpc, ids)
            if not found:
                self.info += " · 공유 대화 없음 · 독립 실행은 감지 불가"
            return found
        except (ConnectionError, asyncio.TimeoutError, asyncio.CancelledError):
            await rpc.close()
            raise

    def read(self, s):
        if self.rpc and not self.rpc.closed:
            import remote
            try:
                return remote.wait(self._read(s), sessions.TIMEOUT)
            except Exception:
                if not s.history:
                    raise answers.Unreadable("Codex 대화를 원래 창에서 확인하세요.")
        if s.history:
            found = self.offline(s.talk)
            if found is None:
                raise answers.Unreadable("대화 기록을 찾거나 열 수 없어요.")
            return answers.Reading(answers=found, now=time.time())
        raise answers.Unreadable("공유 서버 연결을 확인하세요.")

    async def _read(self, s):
        from codex_rpc import BeforeFirstMessage
        rpc = self.rpc
        current, _ = await read_one(rpc, self.machine, s.talk)
        if current.cwd != s.cwd:
            raise ValueError
        try:
            turns = await list_turns(rpc, s.talk, "full", 4)
        except BeforeFirstMessage:
            turns = []
        return read_turns(turns)

    def send(self, s, words, mid=None):
        import remote
        if not self.rpc or self.rpc.closed:
            return "target"
        try:
            return remote.wait(self.enqueue(s, words, mid), 24)
        except Exception:
            return "uncertain"

    async def enqueue(self, s, words, mid=None):
        from codex_rpc import Rejected
        import sender
        if len(words.encode("utf-8")) > 512_000 or not words.strip() or "\0" in words:
            return "size"
        async with self.lock:
            rpc = self.rpc
            if (self.stopped or self.machine != s.machine or s.key != "codex:"+s.talk or
                    s.provider != self.name or sender.why_not(s) or not UUID.fullmatch(s.talk)):
                return "target"
            if any(uid == s.talk for uid, _ in self.receipts) or len(self.receipts) >= MAX_LOADED:
                return "pending"
            try:
                if s.talk not in await loaded(rpc):
                    return "target"
                now, _ = await read_one(rpc, self.machine, s.talk)
                if (now.cwd != s.cwd or sender.why_not(now) or self.stopped or self.rpc is not rpc
                        or self.machine != s.machine):
                    return "target"
            except Exception:
                return "target"
            key = s.talk, mid or str(uuid.uuid4())
            self.receipts[key] = False, time.monotonic()+1
            try:
                result = await rpc.call("thread/queue/add", threadId=s.talk, clientUserMessageId=key[1],
                                        input=[dict(type="text", text=words)])
                echo = result["queuedSubmission"]
                if (not echo["id"] or echo["clientUserMessageId"] != key[1] or
                        len(echo["input"]) != 1 or echo["input"][0]["text"] != words):
                    return "uncertain"
                self.receipts[key] = True, 0
                return "queued"
            except Rejected:
                self.receipts.pop(key, None)
                return "rejected"
            except Exception:
                return "uncertain"
            finally:
                self.wake()

    async def queue_ids(self, rpc, uid, mid):
        """취소·잠금 해제 시 마지막 쪽까지 확인한다. 일부만 봤으면 미확인이다."""
        cursor = None
        matches = []
        for _ in range(10):
            page = await rpc.call("thread/queue/list", threadId=uid, limit=50, cursor=cursor)
            if not isinstance(page["data"], list):
                raise ValueError
            for entry in page["data"]:
                if (not isinstance(entry["id"], str) or not entry["id"] or
                        not isinstance(entry["clientUserMessageId"], str) or not entry["clientUserMessageId"]):
                    raise ValueError
                if entry.get("clientUserMessageId") == mid:
                    matches.append(entry["id"])
            cursor = page.get("nextCursor")
            if cursor is None:
                return matches
            if not isinstance(cursor, str) or not cursor:
                break
        raise ValueError

    async def release_missing(self, s, mid):
        """사용자가 원래 CLI를 대조한 뒤에만 호출. 큐를 변경하거나 글을 보내지 않는다."""
        from codex_rpc import BeforeFirstMessage
        import sender
        async with self.lock:
            rpc = self.rpc
            key = s.talk, mid
            if (self.stopped or key not in self.receipts or s.machine != self.machine
                    or s.provider != "codex" or s.key != "codex:"+s.talk or not UUID.fullmatch(s.talk)
                    or sender.why_not(s) or s.state not in ("idle", "done", "stopped")
                    or rpc.version not in QUEUE_VERSIONS or s.talk not in await loaded(rpc)):
                return False
            current, _ = await read_one(rpc, self.machine, s.talk)
            if current.cwd != s.cwd or current.block or current.state != "idle":
                return False
            if await self.queue_ids(rpc, s.talk, mid):
                return False
            try:
                turns = await list_turns(rpc, s.talk, "summary", 8)
            except BeforeFirstMessage:
                turns = []
            if any(item.get("type") == "userMessage" and item.get("clientId") == mid
                   for turn in turns for item in turn["items"]):
                self.wake()
                return False
            latest, _ = await read_one(rpc, self.machine, s.talk)
            if (latest.state != "idle" or latest.cwd != s.cwd or latest.block
                    or await self.queue_ids(rpc, s.talk, mid) or self.stopped or self.rpc is not rpc
                    or rpc.closed or key not in self.receipts):
                return False
            del self.receipts[key]
            return True

    async def cancel(self, s, mid):
        """실제로 아직 줄에 서 있는 내 요청만 지운다. 이미 시작한 턴은 중단하지 않는다."""
        async with self.lock:
            rpc = self.rpc
            key = s.talk, mid
            if (self.stopped or key not in self.receipts or s.machine != self.machine or s.history
                    or s.provider != "codex" or s.key != "codex:"+s.talk or rpc.version not in QUEUE_VERSIONS
                    or s.talk not in await loaded(rpc)):
                return False
            current, _ = await read_one(rpc, self.machine, s.talk)
            if current.cwd != s.cwd or current.block:
                return False
            ids = await self.queue_ids(rpc, s.talk, mid)
            if len(ids) != 1 or key not in self.receipts or self.stopped or rpc is not self.rpc:
                return False
            reply = await rpc.call("thread/queue/delete", threadId=s.talk, queuedSubmissionId=ids[0])
            if reply.get("deleted") is True:
                self.receipts.pop(key, None)
                return True
            return False

    async def check_receipts(self, rpc, ids):
        from codex_rpc import BeforeFirstMessage
        if self.lock.locked():
            return
        for key, due in list(self.running.items()):
            uid, mid = key
            if uid not in ids or time.monotonic() < due:
                continue
            self.running[key] = time.monotonic()+8
            try:
                turns = await list_turns(rpc, uid, "summary", 8)
                self.check_terminal(key, turns)
            except Exception:
                continue
        for key, (queued, due) in list(self.receipts.items()):
            uid, mid = key
            if uid not in ids or time.monotonic() < due:
                continue
            self.receipts[key] = queued, time.monotonic()+4
            try:
                try:
                    turns = await list_turns(rpc, uid, "summary", 4)
                except BeforeFirstMessage:
                    turns = []
                if key not in self.receipts or self.rpc is not rpc or self.lock.locked():
                    continue
                if any(item.get("type") == "userMessage" and item.get("clientId") == mid
                       for turn in turns for item in turn["items"]):
                    del self.receipts[key]
                    self.running[key] = time.monotonic()+4
                    self.check_terminal(key, turns)
                    self.confirmed.append(("codex:"+uid, mid, "started"))
                elif not queued:
                    page = await rpc.call("thread/queue/list", threadId=uid, limit=50)
                    if (key in self.receipts and self.rpc is rpc and not self.lock.locked()
                            and any(row.get("clientUserMessageId") == mid for row in page["data"])):
                        self.receipts[key] = True, time.monotonic()+4
                        self.confirmed.append(("codex:"+uid, mid, "queued"))
            except Exception:
                continue  # 연결이 돌아오면 읽기만 재시도한다.

    def check_terminal(self, key, turns):
        for turn in turns:
            if turn.get("status") in ("completed", "failed", "interrupted") and any(
                    item.get("type") == "userMessage" and item.get("clientId") == key[1]
                    for item in turn["items"]):
                self.finished.append((key[1], turn["status"]))
                self.running.pop(key, None)
                break

    def close(self):
        self.stopped = True
        if self.rpc:
            import asyncio
            import remote
            asyncio.run_coroutine_threadsafe(self.rpc.close(), remote.LOOP)
