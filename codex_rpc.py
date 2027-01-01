"""같은 계정에서 실행 중인 Codex App Server에만 연결한다.

proxy의 표준 입출력은 JSONL이 아니라 WebSocket 바이트다. 로컬과 SSH에서 같은
프로토콜을 사용한다. 모든 코루틴은 한 이벤트 루프에서만 실행한다.
"""
import asyncio
import json
import re
import subprocess
from pathlib import Path

from websockets.client import ClientProtocol
from websockets.frames import OP_BINARY, OP_CLOSE, OP_CONT, OP_TEXT
from websockets.http11 import Response
from websockets.uri import parse_uri

import config

MAX_FRAME = 8 * 1024 * 1024
EVENTS = {"thread/started", "thread/closed", "thread/status/changed", "thread/queue/changed",
          "turn/started", "turn/completed", "thread/compacted", "thread/archived", "thread/unarchived"}
# 감시 경로에서 새 세션이나 모델 요청을 만들 수 없게 한다.
METHODS = {"initialize", "thread/loaded/list", "thread/list", "thread/read", "thread/turns/list",
           "thread/queue/add", "thread/queue/list", "thread/queue/delete"}


class Rejected(Exception):
    """서버가 RPC를 명시적으로 거절했다. 오류 원문에는 사용자 데이터가 포함될 수 있다."""


class BeforeFirstMessage(Rejected):
    """첫 글 전에는 서버가 대화 기록을 아직 만들지 않았다."""


def executable(path):
    # npm의 cmd → node → codex.exe 체인을 상주시킬 필요가 없는 설치본.
    file = Path(path)
    if file.name.lower() == "codex.cmd":
        root = file.parent / "node_modules/@openai"
        for arch, target in (("x64", "x86_64"), ("arm64", "aarch64")):
            package = f"codex-win32-{arch}"
            for base in (root/"codex/node_modules/@openai"/package, root/package, root/"codex"):
                vendor = base / f"vendor/{target}-pc-windows-msvc"
                for folder in ("bin", "codex"):
                    native = vendor / folder / "codex.exe"
                    if native.is_file():
                        return str(native)
    return path


class Proxy:
    def __init__(self, wake, changed=None):
        self.wake = wake
        self.changed = changed
        self.ws = ClientProtocol(parse_uri("ws://localhost/"), max_size=MAX_FRAME)
        self.upgraded = asyncio.get_running_loop().create_future()
        self.process = self.reader = None
        self.pending = {}
        self.number = 0
        self.version = ""
        self.closed = False

    async def open(self, node, path):
        if node:
            import remote
            link = await node._connect()
            self.process = await link.create_process(remote.PATH + "exec codex app-server proxy",
                                                     encoding=None, stderr=remote.asyncssh.DEVNULL)
        else:
            self.process = await asyncio.create_subprocess_exec(
                executable(path), "app-server", "proxy", stdin=-1, stdout=-1, stderr=-3,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.ws.send_request(self.ws.connect())
        self.flush()
        self.reader = asyncio.create_task(self.receive())
        await self.upgraded
        result = await self.call("initialize", clientInfo=dict(name="dot_cat", version=config.VERSION),
                                 capabilities=dict(experimentalApi=True))
        match = re.search(r"/(\d+\.\d+\.\d+)(?:\s|$)", result.get("userAgent", ""))
        self.version = match[1] if match else ""
        self.send({"method": "initialized"})

    def flush(self):
        for block in self.ws.data_to_send():
            if block:
                self.process.stdin.write(block)

    def send(self, body):
        if self.closed:
            raise ConnectionError
        self.ws.send_text(json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode())
        self.flush()

    async def call(self, method, **params):
        if method not in METHODS or len(self.pending) >= 24:
            raise ValueError
        self.number += 1
        key = self.number
        future = self.pending[key] = asyncio.get_running_loop().create_future()
        try:
            self.send(dict(id=key, method=method, params=params))
            return await asyncio.wait_for(future, 7)
        finally:
            self.pending.pop(key, None)

    def dispatch(self, message):
        # 서버 요청(승인 등)은 절대 응답하지 않는다. 알림에는 본문을 보관하지 않는다.
        if "method" in message:
            if "id" not in message and message["method"] in EVENTS:
                params = message.get("params") or {}
                if not isinstance(params, dict):
                    return
                uid = params.get("threadId")
                if not uid and isinstance(params.get("thread"), dict):
                    uid = params["thread"].get("id")
                if self.changed is not None and isinstance(uid, str) and len(uid) == 36 and len(self.changed) < 1000:
                    self.changed.add(uid)
                self.wake()
            return
        key = message.get("id")
        future = self.pending.get(key) if type(key) is int else None
        if future is not None and not future.done():
            if "error" in message:
                error = message["error"]
                if (isinstance(error, dict) and error.get("code") == -32600
                        and isinstance(error.get("message"), str)
                        and error["message"].endswith("is not materialized yet; thread/turns/list is unavailable "
                                                      "before first user message")):
                    future.set_exception(BeforeFirstMessage())
                else:
                    future.set_exception(Rejected())
            elif isinstance(message.get("result"), dict):
                future.set_result(message["result"])
            else:
                future.set_exception(ConnectionError())

    async def receive(self):
        data = bytearray()
        try:
            while block := await self.process.stdout.read(65536):
                self.ws.receive_data(block)
                self.flush()  # ping/pong
                for event in self.ws.events_received():
                    if isinstance(event, Response):
                        if event.status_code != 101 or self.ws.handshake_exc:
                            return
                        self.upgraded.set_result(True)
                    elif event.opcode in (OP_CLOSE, OP_BINARY):
                        return
                    elif event.opcode in (OP_TEXT, OP_CONT):
                        data.extend(event.data)
                        if len(data) > MAX_FRAME:
                            return
                        if event.fin:
                            self.dispatch(json.loads(data))
                            data.clear()
                # 다음 메시지를 기다리는 동안 큰 프레임을 잡아 두지 않는다.
                block = event = None
        except Exception:
            pass
        finally:
            if not self.upgraded.done():
                self.upgraded.set_exception(ConnectionError())
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(ConnectionError())
            self.closed = True
            self.wake()

    async def close(self):
        self.closed = True
        if self.reader:
            self.reader.cancel()
            await asyncio.gather(self.reader, return_exceptions=True)
        if self.process:
            if isinstance(self.process, asyncio.subprocess.Process):
                self.process.stdin.close()
                try:
                    await asyncio.wait_for(self.process.wait(), 1)
                except asyncio.TimeoutError:
                    if self.process.returncode is None:
                        self.process.terminate()  # 이 인스턴스가 연 proxy만
                        await self.process.wait()
            else:
                self.process.close()  # SSH 채널만 닫는다
            self.process = None
