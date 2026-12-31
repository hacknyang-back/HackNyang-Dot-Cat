"""독립 실행일 수도 있는 최근 기록. 원격에서는 표준 Python만 사용한다.

현재 상태를 판정하지 않는다. 헤더와 사용자가 연 기록의 끝부분만 읽고,
도구 출력, 추론, 사용자 입력이 SSH로 넘어오지 않게 여기서 추린다.
"""
import datetime
import itertools
import json
import os
import re
import sys
from pathlib import Path

UUID = re.compile(r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}")


def user_thread(row):
    """공유 서버와 파일 기록 모두에서 사용자 대화만 고른다."""
    return (row.get("source") in ("cli", "vscode", "appServer")
            and row.get("threadSource", row.get("thread_source")) in (None, "user")
            and not any(row.get(k) for k in ("parentThreadId", "parent_thread_id", "agentRole", "agent_role",
                                            "agentNickname", "agent_nickname", "ephemeral")))


def records(home, target=""):
    if target and not UUID.fullmatch(target):
        return []
    result = []
    for offset in range(14):
        day = datetime.date.today() - datetime.timedelta(days=offset)
        folder = home / "sessions" / day.strftime("%Y/%m/%d")
        for path in sorted(itertools.islice(folder.glob("rollout-*.jsonl"), 128), reverse=True):
            uid = path.stem[-36:]
            if not UUID.fullmatch(uid) or target and uid != target:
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
                    result.append([uid, meta["cwd"][:4096]])
                    if len(result) >= 8:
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


if __name__ == "__main__":
    root = Path(os.environ.get("CODEX_HOME") or Path.home()/".codex")
    print(json.dumps(records(root, sys.argv[1]), ensure_ascii=False))
