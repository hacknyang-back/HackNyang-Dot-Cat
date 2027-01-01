"""PrintWindow only for a PID started here. No desktop capture, real AI or global keyboard input."""
import ctypes as c
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import safe
import config
import measure
import preview
import roster

user = c.WinDLL("user32")
user.GetWindow.restype = w.HWND
home = Path(safe.HOME)


def snapshot(handle, name):
    handle = w.HWND(handle)
    rect = w.RECT()
    assert user.GetClientRect(handle,c.byref(rect))
    class View:
        def update(self): pass
        def winfo_width(self): return rect.right
        def winfo_height(self): return rect.bottom
        def winfo_id(self): return handle.value
    preview.capture(View(),name)


def run(path, tag):
    env = dict(os.environ,PATH=str(home)+";"+os.environ["SystemRoot"]+r"\System32")
    child = subprocess.Popen([path],cwd=home,env=env)
    try:
        start = time.monotonic()
        while not (handle := measure.window(child.pid)):
            assert child.poll() is None and time.monotonic()-start<25
            time.sleep(.05)
        time.sleep(3)
        hwnd = w.HWND(handle)
        assert measure.window(child.pid)==handle
        snapshot(handle,tag)
        assert user.PostMessageW(hwnd,0x10,0,0)
        assert child.wait(15)==0
        print(tag,"normal exit")
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()


if __name__ == "__main__":
    c.WinDLL("shcore").SetProcessDpiAwareness(1)
    assert Path(config.DATA).is_relative_to(home)
    path = Path(sys.argv[1]).resolve()
    config.save(config.CONFIG,dict(local=dict(name="Windows",providers=["claude"]),always_on_top=False))
    config.save(config.WINDOW,dict(x=20,y=20,width=570,alerts=False,theme="라이트",always_on_top=False))
    states = ("busy","busy","waiting","idle","idle")
    rows = [dict(pid=4000000000+i,sessionId=f"fixture-{i}",cwd="D:/test/"+p,kind="interactive",
                 startedAt=1,status=states[i]) for i,p in enumerate(("Search","Tools","Deploy","Build","Extra"))]
    (home/".claude/sessions").mkdir(parents=True)
    (home/"claude.cmd").write_text('@if "%1"=="--version" (echo 2.1.358) else (echo '+json.dumps(rows)+')\n')
    choices = roster.Roster()
    keys = [roster.identity(None,"claude",row["sessionId"]) for row in rows]
    choices.change({k:dict(manual=True) for k in keys},options=dict(mode="수동"))
    run(path,"registered")
    choices.change({keys[-1]:dict(manual=True,hidden=True)})
    run(path,"removed")
    assert roster.Roster().entries[keys[-1]]["hidden"]
    choices.restore(keys[-1:])
    run(path,"restored")
    assert len(roster.Roster().entries)==5
