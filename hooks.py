"""노드에 dot-cat 훅을 넣고 뺀다. 이 PC에서 한 번만 부른다.

    python hooks.py install "노드 이름"      config.json에 적은 이름
    python hooks.py remove  "노드 이름"
    ... --folder "~/어떤-폴더"               그 폴더의 Claude에만 넣기 (시험용)

VM이면 이 파일을 SSH의 표준 입력으로 보내 거기서 돌린다. 그래서 다른 파일을 부르지 않는다.
원래 설정은 백업하고 합친다. 뺄 때는 우리가 넣은 것만 뺀다.
"""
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

EVENTS = {  # 훅 이름: (적을 상태, 필요한 Claude Code 버전)
    "UserPromptSubmit": ("busy", (0,)),
    "PreToolUse": ("tool", (0,)),
    "Stop": ("done", (0,)),
    "StopFailure": ("failed", (2, 1, 78)),
    "Interrupt": ("idle", (2, 1, 335)),
    "SessionEnd": ("end", (0,)),
}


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
    for event, (state, needs) in EVENTS.items():
        if version >= needs:  # 모르는 훅이 있으면 옛 버전은 켤 때마다 경고한다
            entry = {"hooks": [{"type": "command", "command": command(state), "timeout": 5}]}
            settings.setdefault("hooks", {}).setdefault(event, []).append(entry)
    return settings


def change(path, edit):
    """설정 파일 하나를 고친다. (바뀌었는가, 백업 파일)"""
    path = os.path.realpath(os.path.expanduser(path))  # 심볼릭 링크면 진짜 파일을 고친다
    old = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8-sig") as f:
            old = json.load(f)  # 읽지 못하는 설정이면 여기서 멈추고 아무것도 고치지 않는다
    new = edit(old)
    if new == old:
        return False, None
    backup = None
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        backup = f"{path}.dot-cat-backup-{time.strftime('%Y%m%d-%H%M%S')}"
        shutil.copy2(path, backup)
    handle, temp = tempfile.mkstemp(dir=os.path.dirname(path))
    with open(handle, "w", encoding="utf-8") as f:
        json.dump(new, f, indent=2, ensure_ascii=False)
        f.write("\n")
    if backup:
        shutil.copymode(path, temp)
    os.replace(temp, path)  # 반쯤 쓴 파일이 생기지 않게 한 번에 바꾼다
    return True, backup


def claude_version():
    places = os.pathsep.join([os.path.expanduser("~/.local/bin"), os.environ.get("PATH", "")])
    try:
        out = subprocess.run([shutil.which("claude", path=places) or "claude", "--version"],
                             stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20).stdout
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


def apply(action, folder=None):
    """지금 이 컴퓨터에 넣거나 뺀다."""
    settings = os.path.join(folder, ".claude", "settings.json") if folder else "~/.claude/settings.json"
    home = os.path.expanduser(HOME_DIR)
    if action == "install":
        if os.name == "nt" and not shutil.which("git"):  # Git Bash가 없으면 훅이 실패하고, 그러면 도구가 막힐 수 있다
            sys.exit("Windows에서는 Git for Windows가 있어야 훅을 넣을 수 있어요.")
        os.makedirs(home, exist_ok=True)
        with open(os.path.join(home, "hook.sh"), "w", encoding="utf-8", newline="\n") as f:
            f.write(HOOK)
        version = claude_version()
        changed, backup = change(settings, lambda old: with_ours(old, version))
        skipped = [event for event, (_, needs) in EVENTS.items() if version < needs]
        if skipped:
            print("Claude Code가 오래되어 뺀 훅:", ", ".join(skipped))
    else:
        changed, backup = change(settings, without_ours)
        if not folder:
            clear(home)
    print(f"{settings}: {'고쳤어요' if changed else '바꿀 것이 없어요'}")
    if backup:
        print("원래 설정:", backup)


def source():
    """이 파일 자체. 노드로 보내 거기서 돌린다. exe에는 이 파일을 따로 넣어 둔다 (build.py)."""
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "hooks.py"), "rb") as f:
        return f.read()


def main(args):
    folder = None
    if "--folder" in args:
        at = args.index("--folder")
        folder = args[at + 1]
        del args[at:at + 2]
    action, name = args
    if action not in ("install", "remove"):
        raise ValueError
    if name == "--here":  # SSH로 건너온 뒤
        return apply(action, folder)
    import config as settings
    import sessions
    config = settings.load()
    if name == config.get("local", {}).get("name", "내 PC"):
        return apply(action, folder)
    host = next((vm["ssh"] for vm in config.get("vms", []) if vm["name"] == name), None)
    if host is None:
        sys.exit(f"config.json에 '{name}'이라는 노드가 없어요.")
    import remote
    more = ["--folder", folder] if folder else []
    script = 'PYTHONUTF8=1 python3 - "$@" 2>&1; [ $? = 0 ] || echo "실패했어요"'
    try:
        print(remote.Node(name, host).run(script, action, "--here", *more, data=source()).strip())
    except sessions.ProbeError as error:
        sys.exit(f"{name}: {error.detail}")
    except TimeoutError:
        sys.exit(f"{name}: 도중에 끊겼어요. 노드의 설정을 확인하고 다시 부르세요.")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (ValueError, IndexError) as error:
        sys.exit(__doc__ if not isinstance(error, json.JSONDecodeError) else f"설정 파일을 읽지 못해 그대로 뒀어요: {error}")
