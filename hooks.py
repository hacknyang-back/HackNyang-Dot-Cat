"""노드에 dot-cat 훅을 넣고 뺀다. [노드] 창의 단추가 부른다. 글로 부르려면 이 PC에서:

    python hooks.py preview "노드 이름"      무엇이 바뀌는지만 본다 (뺄 때의 것은 preview-remove)
    python hooks.py install "노드 이름"      config.json에 적은 이름
    python hooks.py remove  "노드 이름"
    ... --folder "~/어떤-폴더"               그 폴더의 Claude에만 넣기 (시험용)

VM이면 이 파일을 SSH의 표준 입력으로 보내 거기서 돌린다. 그래서 다른 파일을 부르지 않는다.
원래 설정은 백업하고 합친다. 뺄 때는 우리가 넣은 것만 뺀다.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HOME_DIR = "~/.local/share/dot-cat"  # ~/.claude 밖에 둔다
MARK = ".local/share/dot-cat/hook.sh"  # 이 글자가 든 명령이 우리가 넣은 것이다

HOOK = r'''#!/bin/sh
# dot-cat 훅: 턴이 시작하고 끝난 것만 적는다. 적는 것은 상태, 시각, 세션 번호 셋뿐이다.
# 화면에 아무것도 찍지 않는다. 찍으면 Claude가 읽는다.
umask 077
dir="$HOME/.local/share/dot-cat/state"
input=$(cat)
# 글 안에 같은 글자가 있어도 JSON에서는 \" 로 적히므로 걸리지 않는다.
id=$(printf '%s' "$input" | grep -o '"session_id" *: *"[0-9A-Za-z-]*"' | head -n 1 | cut -d '"' -f 4)
[ -n "$id" ] || exit 0
state=$1
if [ "$state" = tool ]; then   # 도구를 쓴다 = 일하는 중. 뒤 명령이 끝나 Claude가 스스로 다시 일할 때 안다
    printf '%s' "$input" | grep -q '"agent_id"' && exit 0     # 하위 에이전트의 일은 세지 않는다
    case "$(cat "$dir/$id.state" 2>/dev/null)" in busy*) exit 0 ;; esac
    state=busy
fi
if [ "$state" = end ]; then
    rm -f "$dir/$id.state"
    exit 0
fi
if [ "$state" = done ] && printf '%s' "$input" | grep -q '"background_tasks" *: *\[ *{'; then
    state=done-bg   # 답은 끝났고 뒤에서 도는 것이 있다
fi
mkdir -p "$dir"
printf '%s %s %s\n' "$state" "$(date +%s)" "$id" >"$dir/$id.tmp" && mv "$dir/$id.tmp" "$dir/$id.state"
exit 0
'''

EVENTS = {  # 훅 이름: (적을 상태, 필요한 Claude Code 버전, 언제 도는가)
    "UserPromptSubmit": ("busy", (0,), "글을 넣어 일을 시작할 때"),
    "PreToolUse": ("tool", (0,), "도구를 쓸 때"),
    "Stop": ("done", (0,), "답이 끝날 때"),
    "StopFailure": ("failed", (2, 1, 78), "오류로 끝날 때"),
    "Interrupt": ("idle", (2, 1, 335), "Esc로 멈출 때"),
    "SessionEnd": ("end", (0,), "세션을 끌 때"),
}


class HookError(Exception):
    """아무것도 고치지 않았거나, 어디까지 했는지 모른다. 글에 어느 쪽인지 적는다."""


def command(state):
    # 파일이 사라져도 Claude에 오류가 뜨지 않게 언제나 조용히 성공한다.
    return f'sh "$HOME/{MARK}" {state} 2>/dev/null || true'


def without_ours(settings):
    """우리 훅만 뺀 새 설정. 빼고 나서 빈 껍데기가 된 것도 치운다. 남의 것은 그대로 둔다."""
    settings = json.loads(json.dumps(settings))
    hooks = settings.get("hooks", {})
    for event in list(hooks):
        groups = []
        for group in hooks[event]:
            kept = [h for h in group.get("hooks", []) if MARK not in h.get("command", "")]
            if len(kept) == len(group.get("hooks", [])):
                groups.append(group)
            elif kept:
                groups.append(dict(group, hooks=kept))
        if groups != hooks[event]:
            hooks[event] = groups
            if not groups:
                del hooks[event]
                if not hooks:
                    del settings["hooks"]
    return settings


def with_ours(settings, version):
    settings = without_ours(settings)
    for event, (state, needs, _) in EVENTS.items():
        if version >= needs:  # 모르는 훅이 있으면 옛 버전은 켤 때마다 경고한다
            entry = {"hooks": [{"type": "command", "command": command(state), "timeout": 5}]}
            settings.setdefault("hooks", {}).setdefault(event, []).append(entry)
    return settings


def settings_file(folder=None):
    """고칠 설정 파일의 진짜 경로. 심볼릭 링크면 진짜 파일을 고친다."""
    path = os.path.join(folder, ".claude", "settings.json") if folder else "~/.claude/settings.json"
    return os.path.realpath(os.path.expanduser(path))


def load(path):
    """(설정, 지문). 지문은 미리 본 뒤에 파일이 바뀌었는지 아는 데 쓴다."""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except FileNotFoundError:
        return {}, "none"
    try:
        old = json.loads(raw.decode("utf-8-sig"))
        without_ours(old)  # 모르는 모양이면 여기나 아래에서 걸린다
        if not isinstance(old.get("hooks", {}), dict):
            raise TypeError
        ours(old)
    except (ValueError, AttributeError, TypeError):
        raise HookError(f"설정 파일의 모양을 몰라서 그대로 뒀어요: {path}")
    return old, hashlib.sha256(raw).hexdigest()


def save(path, new):
    """설정 파일을 바꾼다. 원래 것이 있었으면 백업하고 그 경로를 돌려준다."""
    backup = None
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        backup = first = f"{path}.dot-cat-backup-{time.strftime('%Y%m%d-%H%M%S')}"
        number = 2
        while os.path.exists(backup):  # 같은 1초에 두 번 바꿔도 앞의 백업을 덮어쓰지 않는다
            backup, number = f"{first}-{number}", number + 1
        shutil.copy2(path, backup)
    handle, temp = tempfile.mkstemp(dir=os.path.dirname(path))
    with open(handle, "w", encoding="utf-8") as f:
        json.dump(new, f, indent=2, ensure_ascii=False)
        f.write("\n")
    if backup:
        shutil.copymode(path, temp)
    os.replace(temp, path)  # 반쯤 쓴 파일이 생기지 않게 한 번에 바꾼다
    return backup


def claude_version():
    places = os.pathsep.join([os.path.expanduser("~/.local/bin"), os.environ.get("PATH", "")])
    try:
        out = subprocess.run([shutil.which("claude", path=places) or "claude", "--version"],
                             stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        return tuple(map(int, re.match(r"(\d+)\.(\d+)\.(\d+)", out).groups()))
    except (OSError, AttributeError, subprocess.TimeoutExpired):
        return (0,)  # 모르면 오래된 것으로 치고 기본 훅만 넣는다


def clear(home):
    """우리가 만든 파일만 지운다. 폴더에 다른 것이 있으면 폴더도 남는다."""
    shutil.rmtree(os.path.join(home, "state"), ignore_errors=True)
    try:
        os.remove(os.path.join(home, "hook.sh"))
        os.rmdir(home)
    except OSError:
        pass


def ours(settings):
    """(우리 훅이 있는 이름들, 남의 훅 수)"""
    mine, theirs = [], 0
    for event, groups in settings.get("hooks", {}).items():
        for hook in (h for group in groups for h in group.get("hooks", [])):
            if MARK not in hook.get("command", ""):
                theirs += 1
            elif event not in mine:
                mine.append(event)
    return mine, theirs


def edited(action, folder):
    """(파일, 지문, 지금 설정, 바꾼 설정). 아무것도 고치지 않는다."""
    if action == "install" and os.name == "nt" and not shutil.which("git"):
        raise HookError("Windows에서는 Git for Windows가 있어야 훅을 넣을 수 있어요. 없으면 도구가 막힐 수 있어요.")
    path = settings_file(folder)
    old, mark = load(path)
    return path, mark, old, with_ours(old, claude_version()) if action == "install" else without_ours(old)


def preview(action, folder=None):
    """무엇이 바뀌는지. (지문, 사람이 읽을 글). 아무것도 고치지 않는다."""
    path, mark, old, new = edited(action, folder)
    before, theirs = ours(old)
    after = ours(new)[0]
    script = os.path.normpath(os.path.join(os.path.expanduser(HOME_DIR), "hook.sh"))
    lines = []
    if new == old:
        lines.append("설정은 바꿀 것이 없어요. " + ("훅이 이미 들어 있어요." if action == "install" else "우리 훅이 없어요."))
    else:
        lines.append(f"고칠 파일: {path}" + (" (옆에 백업을 먼저 만들어요)" if mark != "none" else " (새로 만들어요)"))
        lines += [f"  {'+' if action == 'install' else '-'} {event}: {EVENTS[event][2] if event in EVENTS else ''}"
                  for event in (after if action == "install" else before)]
        lines.append(f"  원래 있던 다른 훅 {theirs}개와 나머지 설정은 그대로 둬요. 들여쓰기는 두 칸으로 바뀔 수 있어요."
                     if mark != "none" else "")
    skipped = [event for event in EVENTS if event not in after]
    if action == "install":
        lines.append(f"만들 파일: {script}")
        lines.append("  훅은 상태, 시각, 세션 번호만 그 옆의 state 폴더에 적어요. 글 내용은 적지 않아요.")
        if skipped:
            lines.append("  Claude Code가 오래되었거나 버전을 알 수 없어 빼는 훅: " + ", ".join(skipped))
    elif not folder and os.path.exists(script):
        lines.append(f"지울 파일: {script}, 그 옆의 state 폴더")
    return mark, "\n".join(filter(None, lines))


def apply(action, folder=None, expect=None):
    """지금 이 컴퓨터에 넣거나 뺀다. expect는 미리 볼 때의 지문. 무엇을 했는지 글로 돌려준다."""
    path, mark, old, new = edited(action, folder)
    if expect not in (None, mark):
        raise HookError("미리 본 뒤에 설정 파일이 바뀌었어요. 아무것도 고치지 않았어요. 다시 보고 누르세요.")
    home = os.path.expanduser(HOME_DIR)
    if action == "install":
        os.makedirs(home, exist_ok=True)
        with open(os.path.join(home, "hook.sh"), "w", encoding="utf-8", newline="\n") as f:
            f.write(HOOK)
    backup = save(path, new) if new != old else None
    if action == "remove" and not folder:
        clear(home)
    said = f"{path}: {'고쳤어요' if new != old else '바꿀 것이 없어요'}"
    return said + (f"\n원래 설정: {backup}" if backup else "")


def source():
    """이 파일 자체. 노드로 보내 거기서 돌린다. exe에는 이 파일을 따로 넣어 둔다 (build.py)."""
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "hooks.py"), "rb") as f:
        return f.read()


RUN = r'''command -v python3 >/dev/null || { echo "그 컴퓨터에 python3이 없어서 넣을 수 없어요."; echo "=== no"; exit; }
PYTHONUTF8=1 python3 - "$@" 2>&1 && echo "=== ok" || echo "=== no"'''


def on(node, action, folder=None, expect=None):
    """그 컴퓨터에서 preview, preview-remove, install, remove를 한다. node가 None이면 이 PC. 안 되면 HookError.

    preview면 (지문, 글), 아니면 글을 돌려준다.
    """
    seeing = {"preview": "install", "preview-remove": "remove"}.get(action)
    if node is None:
        try:
            return preview(seeing, folder) if seeing else apply(action, folder, expect)
        except OSError as error:
            raise HookError(f"파일을 읽거나 쓰지 못했어요: {error}")
    import sessions
    more = (["--folder", folder] if folder else []) + (["--expect", expect] if expect else [])
    try:
        said = node.run(RUN, action, "--here", *more, data=source())
    except sessions.ProbeError as error:
        raise HookError(f"{error.detail}. 아무것도 고치지 않았어요.")
    except TimeoutError:
        raise HookError("도중에 끊겼어요." + ("" if seeing else " 고쳐졌는지 몰라요. 다시 눌러 확인하세요."))
    text, ok, _ = said.replace("\r\n", "\n").rpartition("=== ok")
    if not ok:
        raise HookError(said.replace("=== no", "").strip() or "실패했어요")
    if not seeing:
        return text.strip()
    mark, _, text = text.rpartition("=== mark ")[2].partition("\n")
    return mark.strip(), text.strip()


def main(args):
    options = {"--folder": None, "--expect": None}
    for name in options:
        if name in args:
            at = args.index(name)
            options[name] = args[at + 1]
            del args[at:at + 2]
    folder, expect = options.values()
    action, name = args
    if action not in ("preview", "preview-remove", "install", "remove"):
        raise ValueError
    node = None
    if name != "--here":  # --here는 SSH로 건너온 뒤
        import config as settings
        settings.bring_old()
        config = settings.load()
        if name != config.get("local", {}).get("name", "내 PC"):
            host = next((vm["ssh"] for vm in config.get("vms", []) if vm["name"] == name), None)
            if host is None:
                sys.exit(f"{settings.CONFIG}에 '{name}'이라는 노드가 없어요.")
            import remote
            node = remote.Node(name, host)
    done = on(node, action, folder, expect)
    if isinstance(done, tuple):
        done = (f"=== mark {done[0]}\n" if name == "--here" else "") + done[1]
    print(done)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except HookError as error:
        sys.exit(str(error))
    except (ValueError, IndexError):
        sys.exit(__doc__)
