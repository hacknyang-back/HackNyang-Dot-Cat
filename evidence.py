"""사용자가 눌렀을 때만 조회한다. 커밋 제목과 변경 파일 목록은 기록하지 않는다."""
import json
import os
import re
import subprocess

HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def inspect(cwd, online=False):
    if not os.path.isabs(cwd) or cwd.startswith(("\\\\", "//")):
        raise ValueError
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", GH_PROMPT_DISABLED="1",
               GIT_ALLOW_PROTOCOL="", GIT_NO_LAZY_FETCH="1")

    def read(*args):
        return subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=6, check=True, env=env, creationflags=HIDDEN).stdout.decode("utf8","replace").strip()

    def git(*args):
        return read("git.exe", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=NUL",
                    "-C", cwd, *args)

    sha = git("rev-parse", "--verify", "HEAD")
    branch = git("branch", "--show-current")
    changes = git("status", "--porcelain", "--ignore-submodules=all", "-unormal")
    text = f"{branch or 'detached'}  {sha}\n변경 {'있음' if changes else '없음'} · 하위 모듈 제외"
    if not online:
        try:
            ahead, behind = git("rev-list", "--left-right", "--count", "HEAD...@{u}").split()
            text += f"\n로컬 추적 기준 앞섬 {ahead} · 뒤처짐 {behind}"
        except (ValueError, subprocess.CalledProcessError):
            text += "\n추적 브랜치 미확인"
        return text + " · 원격 및 릴리스 미조회"
    url = git("remote", "get-url", "origin").removesuffix(".git")
    repo = re.fullmatch(r"(?:https://github\.com/|git@github\.com:)([\w.-]+/[\w.-]+)", url)
    if not repo or any(x in (".","..") for x in repo[1].split("/")):
        raise ValueError
    from urllib.parse import quote

    def api(path):
        return json.loads(read("gh.exe", "api", "--hostname", "github.com", f"repos/{repo[1]}/{path}"))

    try:
        head = api("branches/"+quote(branch, safe=""))["commit"]["sha"] if branch else None
        text += "\nGitHub 브랜치 끝 " + ("일치" if head == sha else "다름" if head else "미확인")
    except (KeyError, subprocess.CalledProcessError):
        text += "\nGitHub 브랜치 미확인"
    try:
        release = api("releases/latest")
        text += f"\n{repo[1]} 최근 정식판 {release['tag_name']} · 이 커밋 포함 여부 미확인"
    except (KeyError, subprocess.CalledProcessError):
        text += "\n정식판 미확인"
    return text
