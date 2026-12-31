"""같은 PC에서 루프백 SSH 5연결, 60세션의 변경이 Tk 모델까지 오는 시간을 잰다.

python tests/latency.py [원본 저장소 경로]
"""
import os
import statistics
import sys
import time
from pathlib import Path

root = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root/"tests"))
import safe
import demo
import fake_node
import sessions

os.environ["CODEX_HOME"] = str(Path(safe.HOME)/".codex")
sessions.ask_here = lambda _: []
answer = fake_node.answer
state = "idle"


def crowd(kind, turn):
    entries, notes = answer("crowd", turn)
    for entry in entries:
        entry["status"] = state
    return entries, notes


def pump(condition, timeout=15):
    until = time.monotonic()+timeout
    while time.monotonic() < until:
        app.root.update()
        if condition():
            return time.monotonic()
        time.sleep(.01)
    raise TimeoutError


if __name__ == "__main__":
    fake_node.answer = crowd
    app = demo.load_app().App(dict(always_on_top=False, vms=demo.nodes([str(i) for i in range(5)])))
    app.toaster.show = lambda *_: None
    try:
        pump(lambda: len(app.cats()) == 60)
        values = []
        for delay in (.2, .7, 1.45, .5, 1.1, 1.7):
            until = time.monotonic()+delay
            pump(lambda: time.monotonic() >= until)
            start = time.monotonic()
            state = "busy" if state == "idle" else "idle"
            expected = "busy" if state == "busy" else "done"
            end = pump(lambda: len(app.seats) == 60 and all(s.state == expected for s in app.seats.values()))
            values.append(round(end-start, 3))
        print("60", values, statistics.median(values), max(values))
    finally:
        app.quit()
