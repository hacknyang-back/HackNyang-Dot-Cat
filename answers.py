"""세션의 마지막 답과, 무엇을 묻고 있는지를 읽는다. 사용자가 고양이를 누를 때만 부른다.

공식 길은 Stop 훅의 last_assistant_message지만 훅이 있어야 하고, 우리 훅은 글 내용을 적지 않기로 했다.
그래서 Claude Code의 대화 기록 파일(~/.claude/projects/*/세션번호.jsonl)을 읽는다.
이 파일의 모양은 약속된 것이 아니다. 아는 모양이 아니면 짐작하지 않고 Unreadable을 낸다.
읽은 글은 메모리에만 있고 파일이나 로그에 적지 않는다.
"""
import glob
import json
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime

SIZES = 4_000_000, 100_000_000   # 파일 끝에서 이만큼 읽고, 답이 없으면 한 번만 더 넓게 읽는다
LINE = re.compile(rb'"type": *"(user|assistant)"')
RESULT = re.compile(rb'"type": *"tool_result"')
RESULT_ID = re.compile(rb'"tool_use_id": *"([^"]+)"')

# $1 = 세션 번호, $2 = 읽을 크기. 도구가 낸 결과는 크고 쓸 데가 없어 번호만 보낸다.
SCRIPT = r'''
cd
for file in .claude/projects/*/"$1".jsonl; do :; done
[ -f "$file" ] || { echo none; exit; }
date +%s.%N
export LC_ALL=C
tail -c "$2" "$file" | grep -o '"tool_use_id": *"[^"]*"' | cut -d '"' -f 4 | sort -u | tr '\n' ' '
echo
tail -c "$2" "$file" | grep -E '"type": *"(user|assistant)"' | grep -vE '"type": *"tool_result"'
'''


class Unreadable(Exception):
    pass


@dataclass
class Reading:
    answers: list = field(default_factory=list)  # (글, 답한 때) 오래된 것부터
    unanswered: bool = False                     # 마지막 답 뒤에 새 글이 들어갔다
    question: str = ""                           # 지금 허락이나 답을 기다리는 것
    now: float = 0                               # 그 컴퓨터의 시계


def read(session_id, node=None):
    """node가 None이면 이 PC에서 읽는다."""
    if not re.fullmatch(r"[0-9A-Za-z-]+", session_id or ""):
        raise Unreadable("세션 번호가 없어요")
    for size in SIZES:
        now, finished, lines = _from_node(node, session_id, size) if node else _from_here(session_id, size)
        reading = parse(lines, finished)
        reading.now = now
        if reading.answers:
            break
    return reading


def _from_here(session_id, size):
    paths = glob.glob(os.path.join(os.path.expanduser("~/.claude/projects/*"), session_id + ".jsonl"))
    if not paths:
        raise Unreadable("대화 기록 파일이 없어요")
    with open(paths[-1], "rb") as f:
        f.seek(max(0, os.path.getsize(paths[-1]) - size))
        lines = f.read().splitlines()
    finished = {i.decode() for line in lines for i in RESULT_ID.findall(line)}
    return time.time(), finished, [x.decode("utf-8", "replace") for x in lines
                                   if LINE.search(x) and not RESULT.search(x)]


def _from_node(node, session_id, size):
    now, _, rest = node.run(SCRIPT, session_id, str(size)).partition("\n")
    if now == "none":
        raise Unreadable("대화 기록 파일이 없어요")
    finished, _, lines = rest.partition("\n")
    return float(now), set(finished.split()), lines.split("\n")[:-1]


def parse(lines, finished=()):
    """기록의 줄들에서 끝난 답을 모두 찾는다."""
    reading, parts, last, waiting = Reading(), [], None, []
    for number, line in enumerate(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            if number == 0:  # 파일 가운데부터 읽어서 앞이 잘린 줄이다
                continue
            raise Unreadable("기록이 적히는 중이거나 모르는 모양이에요")
        try:
            if entry["type"] not in ("user", "assistant") or entry.get("isSidechain") or entry.get("isMeta"):
                continue
            message = entry["message"]
            if entry["type"] == "user":
                reading.unanswered, waiting = True, []
                continue
            if message["id"] != last:
                parts, last = [], message["id"]
            for block in message["content"]:
                if block["type"] == "text":
                    parts.append(block["text"])
                elif block["type"] == "tool_use" and block["id"] not in finished:
                    waiting.append(block)
            # 한 답이 여러 줄에 나뉘어 적힌다. 도구를 부르려고 멈춘 것이 아니면 끝난 답이다.
            if parts and message["stop_reason"] not in (None, "tool_use"):
                if reading.answers and reading.answers[-1][2] == last:
                    reading.answers.pop()
                when = datetime.fromisoformat(entry["timestamp"].replace("Z", "+00:00")).timestamp()
                reading.answers.append(("\n\n".join(parts), when, last))
                reading.unanswered = False
        except (KeyError, TypeError, AttributeError, ValueError):
            raise Unreadable("모르는 모양의 기록이에요")
    reading.answers = [(text, when) for text, when, _ in reading.answers]
    reading.question = "\n\n".join(_question(block) for block in waiting)
    return reading


def _question(block):
    """기다리는 도구 하나를 사람이 읽을 글로."""
    name, given = block.get("name"), block.get("input")
    if name == "AskUserQuestion" and isinstance(given, dict) and isinstance(given.get("questions"), list):
        lines = []
        for q in given["questions"]:
            lines.append(str(q.get("question", "")))
            lines += [f"  · {o.get('label', '')} — {o.get('description', '')}" for o in q.get("options", [])]
        return "\n".join(lines)
    given = given if isinstance(given, dict) else {}
    what = next((str(given[k]) for k in ("command", "file_path", "url", "plan", "description") if given.get(k)), "")
    return f"{name}: {what}" if what else str(name)
