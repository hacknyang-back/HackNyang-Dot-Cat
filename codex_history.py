"""쓰기 잠금·색인 대조와 최근 기록. 원격에서는 표준 Python만 사용한다.

평상시에는 잠금과 색인 메타데이터만 읽는다. 기록은 사용자가 켜면 헤더를 보고,
직접 연 기록의 끝부분에서 도구 출력, 추론, 사용자 입력을 제외한다.
"""
import datetime
import itertools
import functools
import json
import os
import re
import sqlite3
from contextlib import closing
import sys
import time
from pathlib import Path

UUID = re.compile(r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}")


def user_thread(row):
    """공유 서버와 파일 기록 모두에서 사용자 대화만 고른다."""
    return (row.get("source") in ("cli", "vscode", "appServer")
            and row.get("threadSource", row.get("thread_source")) in (None, "user")
            and not any(row.get(k) for k in ("parentThreadId", "parent_thread_id", "agentRole", "agent_role",
                                            "agentNickname", "agent_nickname", "ephemeral", "attachedThreadParentId",
                                            "attached_thread_parent_id")))


def indexed(home, offset=0, limit=48):
    """읽기 전용 최신순. 본문 열을 가져오지 않는다. 페이지 단위로만 반환."""
    path = home/"state_5.sqlite"
    if (path.with_name(path.name+"-wal")).exists():
        conn = metadata(home, path.name)
    elif path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(home.resolve()):
        conn = sqlite3.connect(path.resolve().as_uri()+"?immutable=1&mode=ro", uri=True)
    else:
        raise ValueError
    with closing(conn) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        return db.execute("""SELECT id,cwd,updated_at FROM threads WHERE archived=0 AND source='cli'
             AND (thread_source IS NULL OR thread_source='user') AND coalesce(agent_role,'')=''
             AND coalesce(agent_nickname,'')='' AND coalesce(attached_thread_parent_id,'')=''
             ORDER BY updated_at DESC,id DESC LIMIT ? OFFSET ?""", (limit,offset)).fetchall()


def page(home, offset=0):
    try:
        return indexed(home, offset)
    except (OSError, sqlite3.Error, ValueError):
        return records(home, offset=offset, limit=48, stamps=True)


def records(home, target="", offset=0, limit=8, stamps=False):
    if target and not UUID.fullmatch(target):
        return []
    result = []
    for days in range(14):
        day = datetime.date.today() - datetime.timedelta(days=days)
        folder = home / "sessions" / day.strftime("%Y/%m/%d")
        for path in folder.glob("rollout-*.jsonl"):
            uid = path.stem[-36:]
            if not UUID.fullmatch(uid) or target and uid != target:
                continue
            if not target and offset:
                offset -= 1
                continue
            try:
                if path.is_symlink() or not path.resolve().is_relative_to(home.resolve()) or not path.is_file():
                    continue
                with path.open("rb") as f:
                    header = json.loads(f.readline(512 * 1024))
                    meta = header["payload"]
                    if (header["type"] != "session_meta" or meta["id"] != uid or
                            meta.get("source") != "cli" or not user_thread(meta) or not isinstance(meta["cwd"], str)):
                        continue
                    if target:
                        return tail(f)
                    result.append([uid, meta["cwd"][:4096]] + ([path.stat().st_mtime] if stamps else []))
                    if len(result) >= limit:
                        return result
            except (KeyError, OSError, ValueError, TypeError, RecursionError):
                continue
    return None if target else result


def tail(f):
    f.seek(max(0, f.seek(0, 2) - 2_000_000))
    answers = []
    for line in f.read(2_000_000).splitlines():
        try:
            item = json.loads(line)
            body = item["payload"]
            if item["type"] != "event_msg" or body["type"] not in ("task_complete", "turn_complete"):
                continue
            text = body.get("last_agent_message")
            if isinstance(text, str) and text.strip():
                stamp = datetime.datetime.fromisoformat(item["timestamp"].replace("Z", "+00:00"))
                answers.append([text, stamp.timestamp()])
        except (KeyError, ValueError, TypeError, AttributeError, RecursionError, OverflowError):
            continue
    return answers[-4:]


@functools.lru_cache(maxsize=1)
def windows_api():
    import ctypes as c
    from ctypes import wintypes as w
    k = c.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = w.HANDLE
    return c, w, k


def windows_locked(path):
    """0바이트 파일에서 ERROR_LOCK_VIOLATION만 인정한다. 잠금을 획득하거나 쓰지 않는다."""
    c, w, k = windows_api()
    handle = k.CreateFileW(str(path), 0x80000000, 7, None, 3, 0x00200000, None)
    if handle == w.HANDLE(-1).value:
        return False
    try:
        byte, size = c.c_char(), w.DWORD()
        ok = k.ReadFile(w.HANDLE(handle), c.byref(byte), 1, c.byref(size), None)
        return not ok and c.get_last_error() == 33
    finally:
        k.CloseHandle(w.HANDLE(handle))


def linux_locks():
    # flock의 소유권을 바꾸지 않는다. 다른 파일 시스템의 같은 inode와 구별한다.
    result = set()
    with open("/proc/locks", encoding="ascii") as stream:
        for line in stream:
            fields = line.split()
            if len(fields) >= 8 and fields[1:4] == ["FLOCK", "ADVISORY", "WRITE"]:
                major, minor, inode = fields[5].split(":")
                result.add((os.makedev(int(major, 16), int(minor, 16)), int(inode)))
    return result


def locked_ids(home, offset, known):
    folder = home/"thread-writer-locks"
    if not folder.is_dir():
        return set(), 0
    if not folder.resolve().is_relative_to(home.resolve()):
        raise ValueError
    # 오래된 빈 파일이 많이 남는 환경. 살아 있던 것은 매번, 나머지는 돌아가며 확인한다.
    with os.scandir(folder) as entries:
        files = {e.name[:-5]:e for e in entries if e.name.endswith(".lock") and UUID.fullmatch(e.name[:-5])}
    names = sorted(files, reverse=True)
    offset = offset if 0 <= offset < len(names) else 0
    # UUIDv7 새 대화를 먼저 확인한다. 이전 날짜에서 재개된 대화도 차례가 돌아온다.
    batch = set(names[:32]) | set(names[offset:offset+256]) | (files.keys() & set(known))
    locks = linux_locks() if os.name != "nt" and batch else set()
    found = set()
    for uid in batch:
        entry = files[uid]
        try:
            if not entry.is_file(follow_symlinks=False):
                continue
            stat = entry.stat(follow_symlinks=False)
            if stat.st_size:
                continue
            active = (windows_locked(entry.path) if os.name == "nt"
                      else (stat.st_dev, stat.st_ino) in locks)
            if active:
                found.add(uid)
        except FileNotFoundError:
            continue
    return found, offset+256 if offset+256 < len(names) else 0


def metadata(home, filename):
    path = home/filename
    if not path.resolve().is_relative_to(home.resolve()) or path.is_symlink():
        raise ValueError
    # 이미 열린 WAL만 읽는다. 파일이 없을 때 새 DB나 보조 파일을 만들지 않는다.
    for suffix in ("-wal", "-shm"):
        side = path.with_name(path.name+suffix)
        if side.is_symlink() or not side.is_file():
            raise ValueError
    db = sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=.05)
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA query_only=ON")
    return db


def display_path(cwd):
    """Windows 색인의 확장 경로와 RPC의 일반 경로를 대조한다. 특수 경로는 그대로 둔다."""
    if cwd.startswith("\\\\?\\UNC\\"):
        plain = "\\\\" + cwd[8:]
    elif re.match(r"^\\\\\?\\[a-zA-Z]:\\", cwd):
        plain = cwd[4:]
    else:
        return cwd
    if "/" in plain or any(part.endswith((".", " ")) for part in plain.split("\\")):
        return cwd
    return plain


def fingerprint(home):
    # 수정 시각은 추가 재조회에만 쓴다. 실행의 근거는 매번 직접 대조한 쓰기 잠금이다.
    values = []
    for name in ("state_5.sqlite", "thread_history_1.sqlite"):
        for suffix in ("", "-wal", "-shm"):
            path = home/(name+suffix)
            info = path.lstat()
            if path.is_symlink():
                raise ValueError
            if suffix != "-shm":
                values.append((info.st_size, info.st_mtime_ns))
    return values


def writers(home, offset=0, known=(), cache=None, shared=()):
    """0.180.0의 보조 단서. 대화 본문, 제목, 도구 결과, 오류 원문은 SELECT하지 않는다."""
    held, offset = locked_ids(home, offset, known)
    rows = []
    held.difference_update(shared)
    result = dict(rows=rows, offset=offset, held=len(held), excluded=0)
    mark = None
    if cache is not None:
        if not held:
            cache.clear()
        else:
            try:
                mark = held, fingerprint(home)
                if cache.get("mark") == mark and time.monotonic() < cache["until"]:
                    return dict(cache["result"], offset=offset)
            except OSError:
                pass
            cache.clear()
    if not held:
        return result
    with closing(metadata(home, "state_5.sqlite")) as db:
        for uid in sorted(held):
            row = db.execute("""SELECT cwd, source, thread_source, agent_role, agent_nickname,
                                attached_thread_parent_id, archived FROM threads WHERE id=?""", (uid,)).fetchone()
            if not row:
                continue
            cwd, source, origin, role, nick, parent, archived = row
            if (archived != 0 or not isinstance(cwd, str) or not cwd or len(cwd) > 4096
                    or not user_thread(dict(source=source, thread_source=origin, agent_role=role,
                                            agent_nickname=nick, attached_thread_parent_id=parent))):
                result["excluded"] += 1
                continue
            rows.append([uid, display_path(cwd) if os.name == "nt" else cwd, "", ""])
    try:
        with closing(metadata(home, "thread_history_1.sqlite")) as db:
            for row in rows:
                turn = db.execute("""SELECT turn_id, status FROM thread_turns WHERE thread_id=?
                                     ORDER BY rollout_ordinal DESC LIMIT 1""", (row[0],)).fetchone()
                if turn and isinstance(turn[0], str) and turn[1] in ("inProgress", "completed", "failed", "interrupted"):
                    row[2:] = turn
    except (sqlite3.Error, OSError, ValueError):
        result["turns_unavailable"] = True
    if (mark and not result.get("turns_unavailable") and len(rows)+result["excluded"] == len(held)
            and not any(row[3] == "inProgress" for row in rows)):
        cache.update(mark=mark, result=result, until=time.monotonic()+12)
    return result


if __name__ == "__main__":
    root = Path(os.environ.get("CODEX_HOME") or Path.home()/".codex")
    if sys.argv[1] == "--page":
        data = page(root, int(sys.argv[2]))
    elif sys.argv[1] == "--writers":
        data = writers(root, int(sys.argv[2]), sys.argv[3:])
    else:
        data = records(root, sys.argv[1])
    print(json.dumps(data, ensure_ascii=False))
