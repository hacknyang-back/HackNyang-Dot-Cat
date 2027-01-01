"""가짜 작업 2만 건. 인덱스로 최근 목록을 열고, 한글과 커밋으로 검색한다."""
import gc
import ctypes
import statistics
import time
from types import SimpleNamespace
from unittest.mock import patch

import safe
import demo
import measure
import sessions

if __name__ == "__main__":
    module = demo.load_app()
    with patch.object(module.Watcher, "start"):
        app = module.App({"always_on_top":False, "local":{"name":"test","providers":["claude"]}})
    try:
        s = sessions.Session("test", "demo", "idle", cwd="D:/test", talk="sample")
        app.trackers["test"].cats[s.key] = s
        app.redraw()
        db = app.book
        task = db.save(app.identity(s),"test",title="첫 작업",memo="한글 검증",stage="진행")
        start = time.perf_counter()
        with db.db:
            db.db.executemany("""INSERT INTO tasks(node,machine,cwd,engine,talk,title,stage,memo,issues,
                    evidence,draft,created,updated,watching,last,git)
                    SELECT node,machine,cwd,engine,talk,?,'완료',memo,issues,evidence,draft,created,updated,0,last,?
                    FROM tasks WHERE id=?""", ((f"작업 {i}","abc123" if i==12500 else "",task) for i in range(20000)))
        print("seed", round(time.perf_counter()-start,3),"s")
        for text in ("", "abc123", "작업 19999", "없는 검색어"):
            times = []
            for _ in range(9):
                start = time.perf_counter()
                count = len(db.search(text))
                times.append((time.perf_counter()-start)*1000)
            print(text,count,round(statistics.median(times),2),"ms")
        kernel = ctypes.WinDLL("kernel32")
        handle = ctypes.c_void_p(-1)
        handles = ctypes.c_ulong()
        for i in range(101):
            if i%25==0:
                gc.collect()
                kernel.GetProcessHandleCount(handle,ctypes.byref(handles))
                print("windows",i, "handles",handles.value, "private/ws MB",
                      [round(x,2) for x in measure.sample(SimpleNamespace(_handle=-1))[2:]])
            if i < 100:
                win = app.edit_task(s)
                app.root.update()
                win.root.destroy()
                app.step()
        app.root.withdraw()
        for _ in range(30):
            app.step()
        assert app.root.state()=="withdrawn"
        app.come_forward()
        assert app.root.state()=="normal"
    finally:
        app.quit()
