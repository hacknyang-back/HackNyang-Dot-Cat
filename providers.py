"""노드별 연결과 감시기. 한 엔진의 응답 대기나 실패가 다른 엔진을 막지 않는다."""
import queue
import re
import shutil
import subprocess
import threading
import time
from dataclasses import replace

import answers
import sender
import sessions
from codex_provider import Codex


class Claude:
    name = "claude"

    def __init__(self, machine, node):
        self.source = node or sessions.Here(machine)
        self.node = node
        self.info = "확인 중"
        self.version = ""
        self.checked = False

    def ask(self):
        rows = self.source.ask()
        if not self.checked:
            self.checked = True
            try:
                if self.node:
                    import remote
                    version = self.node.run(remote.PATH + "timeout 5 claude --version </dev/null")
                else:
                    version = subprocess.run([shutil.which("claude") or "claude", "--version"], stdin=-3,
                                             stdout=-1, stderr=-3, timeout=5,
                                             creationflags=sessions.NO_WINDOW).stdout.decode()
                self.version = re.search(r"\d+\.\d+\.\d+", version)[0]
            except Exception:
                self.version = "버전 미확인"
        self.info = self.version
        return [replace(s, observed=time.time()) for s in rows]

    def read(self, s):
        return answers.read(s.talk, self.node)

    def send(self, s, words):
        if s.machine != self.source.machine or not s.talk or s.provider != self.name or sender.why_not(s):
            return "target"
        return sender.send(self.node, s.pid, words, s.talk)

    def close(self):
        pass


def resume_command(s):
    if s and re.fullmatch("[a-zA-Z0-9-]{1,128}", s.talk):
        if s.provider == "claude":
            return "claude --resume " + s.talk
        if s.provider == "codex":
            return "codex resume " + s.talk
    return ""


class Watcher:
    def __init__(self, machine, address, every, results, nudge, engines):
        self.machine, self.address, self.every = machine, address, every
        self.results, self.nudge = results, nudge
        self.stopped = False
        self.node = None
        if address:
            try:
                import remote
                self.node = remote.Node(machine, address)
            except ImportError:
                pass
        self.engines = tuple(engines)
        self.wakes = {p:threading.Event() for p in engines}
        self.due = {p:time.monotonic()+60 for p in engines}
        self.providers = {}
        if "claude" in engines:
            self.providers["claude"] = Claude(machine, self.node)
        if "codex" in engines:
            self.providers["codex"] = Codex(machine, self.node, self.wakes["codex"].set)

    def start(self):
        for p in self.engines:
            threading.Thread(target=self.collect, args=(p,), daemon=True).start()

    def rename(self, name):
        self.machine = name
        if self.node:
            self.node.machine = name
        if "claude" in self.providers:
            source = self.providers["claude"].source
            source.machine, source.last = name, None
        if "codex" in self.providers:
            self.providers["codex"].machine = name
        for wake in self.wakes.values():
            wake.set()

    def stop(self):
        self.stopped = True
        self.nudge = lambda: None
        for provider in self.providers.values():
            provider.close()
        for wake in self.wakes.values():
            wake.set()
        if self.node:
            self.node.close()

    def collect(self, name):
        provider, wake = self.providers[name], self.wakes[name]
        failures = 0
        while not self.stopped:
            wake.clear()
            when = time.monotonic()
            found = error = None
            try:
                if self.address and not self.node:
                    raise sessions.ProbeError("unknown", "asyncssh를 깔아야 해요")
                found = provider.ask()
                failures = 0
            except Exception as exc:
                failures = min(failures+1, 6)
                error = (sessions.ProbeError(exc.state, exc.detail) if isinstance(exc, sessions.ProbeError)
                         else sessions.ProbeError("unknown", "수집 오류"))
                provider.info = error.detail
            if self.stopped:
                break
            pause = max(self.every, min(45, 2**failures)) if failures else self.every
            self.due[name] = time.monotonic()+pause+sessions.TIMEOUT+6
            while not self.stopped:
                try:
                    self.results.put((self, name, found, error), timeout=1)
                    break
                except queue.Full:
                    self.nudge()
            self.nudge()
            if failures:
                wake.clear()
            wake.wait(pause)
            # 많은 알림이 한꺼번에 와도 초당 네 번 이내로 합친다.
            time.sleep(max(0, when+.25-time.monotonic()))

    def history(self, enabled):
        if "codex" in self.providers:
            provider = self.providers["codex"]
            provider.show_history = enabled
            provider.next_history = 0
            self.wakes["codex"].set()
