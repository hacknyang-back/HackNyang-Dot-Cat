"""노드와 SSH로 이야기한다. 노드마다 접속 하나를 열어 두고 상태 묻기와 글 넣기가 함께 쓴다.

ssh.exe를 노드마다 켜는 대신 asyncssh로 한 프로세스에서 모두 맡는다 (까닭과 잰 값은 DEV_LOG).
비밀번호는 묻지 않고, known_hosts에 없는 컴퓨터는 믿지 않는다. ~/.ssh/config의 설정으로도 이것은 바뀌지 않는다.
"""
import asyncio
import os
import shlex
import sys
import threading

sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "libs"))  # README대로 깐 곳

import asyncssh  # noqa: E402

import sessions  # noqa: E402
from sessions import TIMEOUT, ProbeError  # noqa: E402

CONNECT = dict(known_hosts=os.path.expanduser("~/.ssh/known_hosts"), password_auth=False, kbdint_auth=False,
               host_based_auth=False, gss_auth=False, connect_timeout=5, login_timeout=10,
               keepalive_interval=4, keepalive_count_max=2)
# SSH로 들어가면 로그인 설정을 읽지 않아 claude를 못 찾을 수 있다. 흔한 자리를 더해 준다.
PATH = 'PATH="$HOME/.local/bin:$HOME/.npm-global/bin:/usr/local/bin:$PATH"; '

# 한 줄 받을 때마다 상태 한 벌을 답한다.
# - claude agents는 무거워서, 세션 파일이 바뀐 시각(hint)이 그대로면 앞의 답을 다시 준다. 파일 속은 읽지 않는다.
#   시각은 "언제 다시 물을까"만 정하고, 상태는 언제나 claude agents의 답이다. 열 번에 한 번은 그냥 묻는다.
# - 60초 동안 아무도 묻지 않으면 끝난다. 소리 없이 끊긴 접속이 노드에 남지 않게 하기 위해서다.
SERVE = PATH + sessions.TMUX + r'''
cd
claude_dir=${CLAUDE_CONFIG_DIR:-"$HOME/.claude"}
hint() {
    [ -d "$claude_dir"/sessions ] || return
    ls --time-style=full-iso -ld "$claude_dir"/sessions "$claude_dir"/sessions/*.json "$claude_dir"/jobs/*/state.json \
        .local/share/dot-cat/state/*.state 2>/dev/null
    pids
}
pids() {   # 살아 있는 세션의 프로세스 번호
    for file in "$claude_dir"/sessions/*.json; do
        file=${file##*/}
        [ -d "/proc/${file%.json}" ] && echo "${file%.json}"
    done
}
look() {
    timeout -k 2 10 claude agents --json --all </dev/null
    echo "--- $?"
    cat .local/share/dot-cat/state/*.state 2>/dev/null
    for pid in $(pids); do
        if socket=$(tmux_env "$pid"); then
            [ -n "$socket" ] || echo "no-tmux $pid"
        else   # 못 읽은 것은 "밖"이 아니다. 칸을 찾아보고, 없으면 모른다고 한다
            find_pane "$pid" '#{pane_id}' || echo "unchecked $pid"
        fi
    done
}
last= times=0
echo ===
while request=$(timeout 60 head -n 1) && [ -n "$request" ]; do
    [ "$request" != "!" ] || last=
    now=$(hint)
    times=$((times + 1))
    if [ -z "$now" ] || [ "$now" != "$last" ] || [ "$times" -ge 10 ]; then
        answer=$(look)
        last=$now times=0
        case "$answer" in *"--- 0"*) ;; *) last= ;; esac
    fi
    printf '%s\n' "$answer"
    [ "$times" = 0 ] || echo cached
    echo ===
done'''

LOOP = asyncio.new_event_loop()
threading.Thread(target=LOOP.run_forever, daemon=True).start()


def wait(work, limit):
    """비동기 일을 SSH 스레드에 맡기고, 부른 스레드에서 끝날 때까지 기다린다."""
    return asyncio.run_coroutine_threadsafe(asyncio.wait_for(work, limit), LOOP).result()


def problem(error):
    """접속이 실패한 까닭을 짧은 한국어로."""
    if isinstance(error, (asyncssh.HostKeyNotVerifiable, FileNotFoundError)):
        return ProbeError("lost", "처음 보는 컴퓨터거나 지문이 바뀌었어요 ([노드]에서 [연결])", setup=True)
    if isinstance(error, (asyncssh.PermissionDenied, asyncssh.KeyImportError, asyncssh.KeyEncryptionError)):
        return ProbeError("lost", "SSH 열쇠가 맞지 않아요 ([노드]에서 [연결])", setup=True)
    if isinstance(error, asyncssh.ConfigParseError):
        return ProbeError("lost", "~/.ssh/config를 읽지 못했어요")
    if isinstance(error, asyncio.IncompleteReadError):
        return ProbeError("unknown", "노드의 셸이 끝났어요")
    if isinstance(error, ValueError):
        return ProbeError("unknown", "알 수 없는 답이 왔어요")
    if isinstance(error, asyncio.CancelledError):
        return ProbeError("unknown", "응답이 없어요")
    return ProbeError("lost", "컴퓨터에 닿지 않아요")


class Node:
    def __init__(self, machine, address):
        self.machine, self.address = machine, address
        self.closed = self.force = False
        self.times = 0
        self.connection = self.shell = None
        self.door = asyncio.Lock()  # 두 스레드가 함께 접속하지 않게

    def ask(self):
        """세션 목록. 읽지 못하면 접속을 닫고 ProbeError. 다음에 부르면 다시 잇는다."""
        text, code, notes = wait(self._ask(), TIMEOUT)
        self.times = int("cached" in notes.splitlines())
        return sessions.parse(self.machine, text, code, notes)

    def run(self, script, *args, data=b""):
        """스크립트 하나를 돌리고 찍은 글을 돌려준다. script는 이 프로그램에 적힌 것만 넘긴다.

        접속조차 못 했으면 ProbeError, 돌리다가 끊겨 결과를 모르면 TimeoutError다.
        """
        connection = wait(self._connect(), TIMEOUT)
        try:
            return wait(self._run(connection, shlex.join(["sh", "-c", script, "dot-cat", *args]), data), TIMEOUT)
        except (OSError, asyncssh.Error, TimeoutError, asyncio.TimeoutError):
            raise TimeoutError

    def close(self):
        """창이 닫힐 때. 노드의 반복문은 읽을 것이 없어져 스스로 끝난다."""
        self.closed = True
        LOOP.call_soon_threadsafe(self._drop)

    async def _connect(self):
        async with self.door:
            if self.closed:
                raise ProbeError("lost", "감시를 종료했어요")
            if self.connection and not self.connection.is_closed():
                return self.connection
            user, _, host = self.address.rpartition("@")
            try:
                self.connection = await asyncssh.connect(host, username=user or (), **CONNECT)
                if self.closed:
                    self._drop()
                    raise ProbeError("lost", "감시를 종료했어요")
                self.shell = None
                return self.connection
            except (OSError, ValueError, asyncssh.Error, asyncio.TimeoutError, asyncio.CancelledError) as error:
                raise problem(error)

    async def codex_probe(self):
        """codex가 없어도 Claude의 셸은 닫지 않는다."""
        conn = await self._connect()
        command = PATH + r'''
if command -v codex >/dev/null; then
    timeout 5 codex --version </dev/null
    test ! -S "${CODEX_HOME:-$HOME/.codex}/app-server-control/app-server-control.sock" || echo socket
fi
if test -d "${CODEX_HOME:-$HOME/.codex}/thread-writer-locks" || command -v codex >/dev/null; then
    echo locks
fi'''
        return await self._run(conn, command, b"")

    async def writer_probe(self, code, offset, known):
        # UUID는 명령줄에 남기지 않는다. 기존 SSH 연결의 별도 채널에서만 읽는다.
        import json
        conn = await self._connect()
        prefix = ("import sys, json\nsys.argv = json.loads(" +
                  repr(json.dumps(["-", "--writers", str(offset), *known])) + ")\n")
        return await self._run(conn, "exec python3 -I -X utf8 -", prefix.encode()+code)

    async def _ask(self):
        await self._connect()
        try:
            if self.shell is None:
                self.shell = await self.connection.create_process(shlex.join(["sh", "-c", SERVE]),
                                                                  stderr=asyncssh.DEVNULL, errors="replace")
                await self.shell.stdout.readuntil("===\n")  # 로그인 인사말이 있으면 여기서 버려진다
            self.shell.stdin.write("!\n" if self.force else "?\n")
            self.force = False
            answer = await self.shell.stdout.readuntil("===\n")
            text, _, rest = answer.removesuffix("===\n").rpartition("--- ")
            code, _, notes = rest.partition("\n")
            return text, int(code), notes
        except (OSError, ValueError, EOFError, asyncssh.Error, asyncio.CancelledError) as error:
            # Claude 셸만 지연되어도 Codex의 채널은 유지한다.
            if self.shell:
                self.shell.close()
                self.shell = None
            raise problem(error)

    @staticmethod
    async def _run(connection, command, data):
        limit = 101_000_000 if ".claude/projects" in command else 8_000_000
        process = await connection.create_process(command, stderr=asyncssh.DEVNULL, encoding=None)
        try:
            if data:
                process.stdin.write(data)
            process.stdin.write_eof()
            output = bytearray()
            while block := await process.stdout.read(65536):
                output.extend(block)
                if len(output) > limit:
                    raise TimeoutError
            await process.wait_closed()
            if process.exit_status is None:
                raise TimeoutError
            return output.decode("utf-8", "replace")
        finally:
            process.close()

    def _drop(self):
        connection, self.connection, self.shell = self.connection, None, None
        if connection:
            connection.abort()
