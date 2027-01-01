"""실제 Tk의 고양이 키와 별도 시험 목록을 대조한다. Codex RPC만 모의 구현이다."""
import asyncio
import json
import time
import uuid
from unittest.mock import patch

import safe
import codex_provider
import codex_rpc
import demo
import providers
import remote
import sender

ids = [str(uuid.uuid4()) for _ in range(60)]
helper = str(uuid.uuid4())
expected = set()
mode = "idle"
acquired = set()
retiring = set()
checks = slots = 0


class RPC:
    closed = False
    version = "0.180.0"

    async def close(self):
        self.closed = True

    async def call(self, method, **params):
        def row(uid):
            status = dict(type="idle")
            if mode == "busy":
                status = dict(type="active", activeFlags=[])
            if mode == "wait":
                status = dict(type="active", activeFlags=["waitingOnApproval"])
            return dict(id=uid, source="cli", cwd="/same", ephemeral=False, updatedAt=1,
                        status=status, threadSource="guardian_review" if uid==helper else "user")

        if method == "thread/loaded/list":
            available = expected - {ids[0]} if mode=="omit" else expected
            return dict(data=list(available)+[helper,helper])
        if method == "thread/list":
            if mode in ("error","lag"):
                raise codex_rpc.Rejected
            return dict(data=[row(uid) for uid in params["includedThreadIds"]])
        if method == "thread/read":
            if params["threadId"]==ids[0]:
                if mode == "error":
                    raise codex_rpc.Rejected
                if mode == "lag":
                    await asyncio.sleep(4)
            return dict(thread=row(params["threadId"]))
        if method == "thread/turns/list":
            return dict(data=[])
        raise AssertionError(method)


class Monitor(codex_provider.Codex):
    def __init__(self, *args):
        super().__init__(*args)
        self.rpc, self.lock = RPC(), asyncio.Lock()


def wait(check, seconds=15):
    global checks, slots
    start = time.monotonic()
    while time.monotonic()-start < seconds:
        app.root.update()
        shown = [s.talk for s in app.seats.values()]
        checks += 1
        slots += len(acquired)
        # 이미 한 번 확인한 대상은 변환 중에도 빠지지 않아야 한다.
        assert acquired <= set(shown) <= expected | retiring
        assert len(set(shown)) == len(shown)
        acquired.update(expected.intersection(shown))
        if check():
            return round(time.monotonic()-start, 3)
        time.sleep(.02)
    raise AssertionError((mode,len(app.seats)))


def sample():
    shown = [s.talk for s in app.seats.values()]
    missing = expected-set(shown)
    unexpected = set(shown)-expected
    duplicates = len(shown)-len(set(shown))
    print(json.dumps(dict(mode=mode, expected=len(expected), missing=len(missing), unexpected=len(unexpected),
                          duplicates=duplicates)),flush=True)
    assert not missing and not unexpected and not duplicates


def states():
    return {s.talk:s.state for s in app.seats.values()}


if __name__=="__main__":
    expected.add(ids[0])
    start = time.monotonic()
    with patch.object(providers,"Codex",Monitor):
        app = demo.load_app().App(dict(always_on_top=False, local=dict(providers=["codex"],every=1)))
    app.alerts.set(False)
    try:
        for n in (1,5,10,20,60):
            expected.update(ids[:n])
            wait(lambda:set(states())==expected)
            print("first",n,round(time.monotonic()-start,3),flush=True)
            sample()
            for mode in ("busy","wait","idle"):
                state = "approval" if mode=="wait" else mode
                print("reflect",n,mode,wait(lambda: set(states().values())=={state}),flush=True)
                sample()
            start=time.monotonic()
        for mode in ("omit","error","lag"):
            print("fault",mode,wait(lambda: states().get(ids[0])=="unknown"),flush=True)
            sample()
            assert sender.why_not(next(s for s in app.seats.values() if s.talk==ids[0]))
            assert sum(s.state=="unknown" for s in app.seats.values())==1
            mode="busy"
            print("recover",wait(lambda: set(states().values())=={"busy"}),flush=True)
            sample()
        expected.remove(ids[0])
        acquired.remove(ids[0])
        retiring.add(ids[0])
        print("exit",wait(lambda: ids[0] not in states()),flush=True)
        retiring.clear()
        sample()
        expected.add(ids[0])
        print("resume",wait(lambda: ids[0] in states()),flush=True)
        sample()
        print("continuous", checks, slots, flush=True)
    finally:
        app.quit()
