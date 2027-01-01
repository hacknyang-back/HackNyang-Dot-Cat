"""명시적 시작 요청만 읽는다. 경로·PID·파일 순서로 대화를 고르지 않는다."""
import json
from pathlib import Path
import re
import time

from codex_history import UUID

FOLDER = ".local/share/dot-cat/launch"

REMOTE = r"""
cd "$HOME/.local/share/dot-cat/launch" 2>/dev/null || exit 0
n=0
for f in *.json; do
    [ -f "$f" ] && [ ! -L "$f" ] || continue
    case "$f" in *[!a-f0-9.ijnos]*) continue;; esac
    printf '%s ' "$f"
    head -c 2048 "./$f"
    printf '\n'
    n=$((n+1))
    [ "$n" -lt 128 ] || break
done
"""


def read(node=None):
    if node:
        lines = node.run(REMOTE).splitlines()
        for line in lines:
            yield line.partition(" ")[0], line.partition(" ")[2]
        return
    folder = Path.home()/FOLDER
    for i,path in enumerate(folder.glob("*.json")):
        if i >= 128:
            break
        try:
            if path.is_file() and not path.is_symlink() and path.stat().st_size <= 2048:
                yield path.name, path.read_text("utf-8")
        except (OSError, ValueError):
            continue


def pending(node=None):
    result = {}
    for filename, raw in read(node):
        try:
            if not re.fullmatch(r"[0-9a-f]{32}\.json",filename):
                continue
            info = json.loads(raw)
            engine, name, uid, at = (info[k] for k in ("engine","name","uid","at"))
            if (engine in ("codex","claude") and isinstance(name,str) and len(name)<=64
                    and isinstance(uid,str) and (not uid or UUID.fullmatch(uid))
                    and type(at)==int and -300 <= time.time()-at < 86400):
                result[filename[:-5]] = (engine, " ".join(name.split()), uid, at)
        except (TypeError, ValueError, KeyError, RecursionError):
            continue
    return result
