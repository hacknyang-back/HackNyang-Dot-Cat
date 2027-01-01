"""공유 Codex 서버의 읽기와 큐. 새 서버, resume, turn/start, 키 입력은 쓰지 않는다."""
import json
from functools import lru_cache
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
MAX_LOADED = 1000
PAGE = 100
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
    if not row.get("source"):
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
    seen = set()
    for _ in range(32):
        page = await rpc.call("thread/loaded/list", limit=PAGE, cursor=cursor)
        if not isinstance(page["data"], list):
            raise ValueError
        for uid in page["data"]:
            if not UUID.fullmatch(uid):
                raise ValueError
            ids.add(uid)
        if len(ids) > MAX_LOADED:
            raise ValueError
        cursor = page.get("nextCursor")
        if cursor is None:
            return ids
        if not isinstance(cursor, str) or not cursor or cursor in seen:
            raise ValueError
        seen.add(cursor)
    raise ValueError


async def read_one(rpc, machine, uid):
    row = (await rpc.call("thread/read", threadId=uid, includeTurns=False))["thread"]
    return session(machine, uid, row, rpc.version), row["updatedAt"]


async def list_turns(rpc, uid, view, limit):
    return (await rpc.call("thread/turns/list", threadId=uid, sortDirection="desc",
                           itemsView=view, limit=limit))["data"]


@lru_cache(maxsize=1)
def probe_code():
    return Path(config.HERE, "codex_history.py").read_bytes()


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
        self.empty_batch = None, 0
        self.excluded = frozenset()
        self.history_page = 0
        self.history_offsets = [0]
        self.show_history = False
        self.history_rows = []
        self.cache = {}
        self.hidden = set()
        self.last_rows = {}
        self.checked = {}
        self.next_writer = self.offset = 0
        self.writing = {}
        self.writer_cache = {}
        self.writer_info = ""
        self.has_locks = False
        self.writer_ok = 0
        self.writer_error = False
        self.first_shared = None
        self.read_errors = 0
        self.degraded = False
        self.last_ok = 0
        self.rotation = 0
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
        self.degraded = False
        previous = self.last_rows
        self.read_errors = 0
        try:
            active = self.shared()
        except ProbeError as exc:
            self.info = exc.detail
            self.degraded = True
            if exc.state == "lost":
                self.writing.clear()
                self.next_writer = 0
                raise
            active = []
        # 첫 SSH 목록은 보조 Python이 준비되는 동안 먼저 보여 준다.
        # 두 번째부터는 이전 대화를 지우지 않도록 완전한 결과만 보낸다.
        first, self.first_shared = self.first_shared, None
        if first and active and self.node and self.has_locks:
            first(list(active))
        seen = {s.talk for s in active} | self.hidden
        if previous.keys() - seen and not self.degraded:
            self.next_writer = 0
        self.refresh_writers(seen, previous)
        shared_failed = self.degraded
        if self.writer_error:
            self.degraded = True
        extra = [s for uid, s in self.writing.items() if uid not in seen]
        if self.writer_info:
            self.info += f" · 보조 {len(extra)} · {self.writer_info}"
        if shared_failed and not extra and (self.last_rows or not self.show_history):
            raise ProbeError("unknown", self.info)
        active.extend(extra)
        if self.show_history:
            active.extend(self.recent(active))
        return active

    def refresh_writers(self, seen, previous):
        now = time.monotonic()
        if self.node and not self.has_locks:
            self.writing.clear()
            self.writer_info = ""
            self.writer_error = False
            return
        if now < self.next_writer:
            return
        self.next_writer = now + (8 if self.node else 4)
        try:
            if self.node:
                import remote
                code = probe_code()
                data = json.loads(remote.wait(self.node.writer_probe(code, self.offset, self.writing), 3))
                data["held"] -= sum(1 for row in data["rows"] if row[0] in seen)
                data["rows"] = [row for row in data["rows"] if row[0] not in seen]
            else:
                known = self.writing.keys() | previous.keys()
                data = codex_history.writers(self.home, self.offset, known, self.writer_cache, seen)
            rows = {}
            for uid, cwd, tid, result in data["rows"]:
                if (not UUID.fullmatch(uid) or not isinstance(cwd, str) or not cwd
                        or not isinstance(tid, str) or not isinstance(result, str)):
                    raise ValueError
                detail = {"inProgress": "턴 진행 · 대기 미상", "completed": "최근 턴 완료",
                          "failed": "최근 턴 실패", "interrupted": "최근 턴 중단"}.get(result, "턴 미확인")
                rows[uid] = Session(self.machine, "codex:"+uid, "running", cwd, talk=uid, provider="codex",
                                    latest=(tid, result) if tid else (), block="writer", detail=detail, capabilities=())
            self.offset = int(data["offset"])
            missing = max(0, int(data["held"]) - len(rows) - int(data["excluded"]))
            self.writer_info = (f"추가 잠금 {int(data['held'])} · 비대상 {int(data['excluded'])} · 색인 전 {missing}"
                                + (" · 순환 조회 중" if self.offset else "")
                                + (" · 턴 미확인" if data.get("turns_unavailable") else ""))
            self.writing = rows
            self.writer_error = False
            self.writer_ok = time.time()
        except Exception:
            self.writer_error = True
            self.writer_info = "쓰기 잠금·색인 확인 불가"
            self.writing = {}

    def shared(self):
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
                self.has_locks = "locks" in report.splitlines()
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
                self.hidden.clear()
                self.last_rows = {}
                self.degraded = False
                return []
        import remote
        try:
            active = remote.wait(self.scan(), sessions.TIMEOUT)
        except ProbeError:
            raise
        except Exception:
            # 짧은 간격으로 계속 실패해도 소켓 재확인 시각이 뒤로 밀리면 안 된다.
            self.next_probe = min(self.next_probe, time.monotonic()+10)
            self.info = f"CLI {self.version} · 서버 미연결 · 공유 서버와 proxy 지원 확인"
            raise ProbeError("unknown", self.info)
        if self.node:
            # 살아 있는 동안은 묻지 않는다. 정상 연결이 끊긴 첫 회에만 소켓부터 대조한다.
            self.next_probe = 0
        if not self.read_errors:
            self.last_ok = time.time()
        return active

    def offline(self, target=""):
        if self.node:
            code = probe_code()
            raw = self.node.run('exec python3 -I -X utf8 - "$1"', target, data=code)
            return json.loads(raw)
        return codex_history.records(self.home, target)

    def recent(self, active):
        skip = self.excluded | {s.talk for s in active}
        if time.monotonic() >= self.next_history:
            self.next_history = time.monotonic()+30
            page = min(self.history_page, len(self.history_offsets)-1)
            offset = self.history_offsets[page]
            rows = []
            # 48개씩. 숨긴 구간은 건너뛰되 감시 스레드를 무한히 점유하지 않는다.
            for _ in range(4):
                try:
                    if self.node:
                        batch = json.loads(self.node.run('exec python3 -I -X utf8 - --page "$1"',
                                                         str(offset), data=probe_code()))
                    else:
                        batch = codex_history.page(self.home, offset)
                    if not isinstance(batch, list):
                        raise ValueError
                except Exception:
                    self.info += " · 기록 일부 미확인"
                    break
                rows.extend(batch[:48])
                offset += len(batch[:48])
                if len(batch)<48 or any(isinstance(v,(list,tuple)) and v and isinstance(v[0],str)
                                         and v[0] not in skip for v in batch):
                    break
            self.history_offsets[page+1:] = [offset]
            if not rows and not page and self.rpc and not self.rpc.closed:
                import remote
                try:
                    data = remote.wait(self.rpc.call("thread/list", limit=48, sourceKinds=["cli"],
                                                       useStateDbOnly=True, sortKey="updated_at"), 8)
                    rows = [(r["id"],r["cwd"],r.get("updatedAt",0)) for r in data["data"] if user_thread(r)]
                except Exception:
                    self.info += " · 기록 일부 미확인"
            self.history_rows = rows
        ids = set(skip)
        result = []
        for pair in self.history_rows:
            try:
                uid, cwd, *stamp = pair
                if uid not in ids:
                    updated = float(stamp[0]) if stamp else 0
                    result.append(replace(history(self.machine,uid,cwd), updated=updated))
                    ids.add(uid)
            except (TypeError, ValueError, OverflowError):
                continue
        return result

    async def scan(self):
        import asyncio
        from codex_rpc import Proxy, Rejected, BeforeFirstMessage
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
            self.checked.clear()
            self.empty_batch = None, 0
            if self.lock is None:
                self.lock = asyncio.Lock()
        rpc = self.rpc
        self.info = f"CLI {self.version} · 서버 {rpc.version or '버전 미상'}"
        try:
            ids = await loaded(rpc)
            dirty = self.changed.copy()
            self.changed.clear()
            ordered = sorted(ids)
            if ordered:
                # 느린 앞쪽 대화가 뒤쪽 대화의 차례를 계속 빼앗지 못하게 한다.
                start = self.rotation % len(ordered)
                ordered = ordered[start:] + ordered[:start]
                self.rotation = start + 8
            indexed, hidden = {}, set()
            deadline = time.monotonic()+9
            # 첫 입력 전에는 일괄 색인이 계속 비어도 개별 조회는 유효하다.
            empty, retry = self.empty_batch
            if len(ids) > 1 and (ids != empty or dirty or time.monotonic() >= retry):
                for index in range(0, len(ids), PAGE):
                    if time.monotonic() > deadline-7:
                        break
                    batch = ordered[index:index+PAGE]
                    try:
                        page = await asyncio.wait_for(rpc.call("thread/list", includedThreadIds=batch,
                                                                limit=len(batch), useStateDbOnly=True), 2)
                        for row in page["data"]:
                            if isinstance(row, dict) and row.get("id") in ids:
                                indexed[row["id"]] = row
                    except (Rejected, asyncio.TimeoutError, TimeoutError, KeyError, TypeError, ValueError):
                        self.info += " · 일괄 실패 → 개별 조회"
                        break
                self.empty_batch = (None, 0) if indexed else (ids, time.monotonic()+12)
            gate = asyncio.Semaphore(8)
            errors = set()
            direct = set()
            pending = {u for u, _ in self.receipts}

            async def inspect(uid):
                s = None

                def remaining():
                    return min(2.5, deadline-time.monotonic())

                try:
                    async with gate:
                        if time.monotonic() >= deadline:
                            raise TimeoutError
                        row = indexed.get(uid)
                        last = self.last_rows.get(uid)
                        try:
                            s = session(self.machine, uid, row, rpc.version)
                            stamp = row["updatedAt"]
                            if (uid in dirty or not last or s.state == "unknown" or s.cwd != last.cwd
                                    or last.state == "unknown" or s.state != last.state
                                    or time.monotonic() >= self.checked.get(uid, 0)):
                                raise ValueError
                        except (KeyError, TypeError, ValueError, AttributeError):
                            # 색인의 출처·폴더·상태는 늦을 수 있다. 제외하기 전에도 원본을 대조한다.
                            direct.add(uid)
                            s, stamp = await asyncio.wait_for(read_one(rpc, self.machine, uid), remaining())
                            self.checked[uid] = time.monotonic()+18
                        if s.state == "idle":
                            cached = self.cache.get(uid)
                            if (cached and cached[0] == stamp and uid not in dirty and uid not in pending
                                    and time.monotonic() < cached[2]):
                                s = replace(s, latest=cached[1])
                            else:
                                try:
                                    turns = await asyncio.wait_for(list_turns(rpc, uid, "notLoaded", 1), remaining())
                                    if not isinstance(turns, list):
                                        raise ValueError
                                    if turns:
                                        turn = turns[0]
                                        s = replace(s, latest=(turn["id"], turn["status"]))
                                except BeforeFirstMessage:
                                    pass
                                self.cache[uid] = stamp, s.latest, time.monotonic()+12
                            if s.latest and s.latest[1] in ("failed", "interrupted"):
                                s = replace(s, state="failed" if s.latest[1] == "failed" else "stopped")
                            elif s.latest and s.latest[1] == "inProgress":
                                self.cache.pop(uid, None)
                                s = replace(s, state="unknown", detail="상태 동기화 중")
                        else:
                            self.cache.pop(uid, None)
                        return s
                except HiddenThread:
                    hidden.add(uid)
                except (Rejected, asyncio.TimeoutError, TimeoutError, KeyError, ValueError, TypeError, AttributeError):
                    errors.add(uid)
                    self.cache.pop(uid, None)
                    old = self.last_rows.get(uid) or s
                    if old:
                        return sessions.unconfirmed(old, "개별 조회 실패")
                return None

            rows = await asyncio.gather(*(inspect(uid) for uid in ordered), return_exceptions=True)
            for result in rows:
                if isinstance(result, BaseException):
                    raise result
            found = sorted((s for s in rows if s), key=lambda s: s.key)
            self.last_rows = {s.talk:s for s in found}
            self.hidden = hidden
            self.read_errors = len(errors)
            for memory in self.cache, self.checked:
                for uid in memory.keys() - self.last_rows.keys():
                    del memory[uid]
            # 영수증 조회가 느려도 이미 확인한 다른 고양이의 소식은 보낸다.
            try:
                await asyncio.wait_for(self.check_receipts(rpc, ids), 2)
            except asyncio.TimeoutError:
                self.info += " · 예약 재확인 중"
            self.info += (f" · 로드 {len(ids)} · 개별 {len(direct)} · 보조·비대상 {len(hidden)}"
                          f" · 조회 실패 {len(errors)}")
            if not ids:
                self.info += " · 공유 대화 없음"
            return found
        except (ConnectionError, asyncio.TimeoutError, asyncio.CancelledError):
            await rpc.close()
            raise

    def read(self, s):
        if s.block == "writer":
            raise answers.Unreadable("쓰기 잠금으로만 확인했어요. 답은 원래 창에서 확인하세요.")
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
                    or s.state in ("lost", "unknown") or s.block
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
