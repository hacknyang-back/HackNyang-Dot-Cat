"""시스템 배율을 바꾸지 않고 테스트 창에서 긴 경로와 한글 초안을 확인한다."""
import gc
import time
import tkinter as tk
from unittest import mock

import safe  # noqa: F401
import demo
import sessions


def check(dpi):
    class Scaled(tk.Tk):
        def __init__(self):
            super().__init__()
            self.tk.call("tk", "scaling", dpi/72)

    path = safe.HOME + "/" + ("한글_폴더/"*100) + "프로젝트"
    s = sessions.Session("Windows", "claude:fixture", "idle", cwd=path, pid=123, talk="session-1")
    module = demo.load_app()
    with mock.patch.object(sessions, "ask_here", return_value=[s]):
        with mock.patch.object(tk, "Tk", Scaled):
            app = module.App({"always_on_top": False, "local": {"name": "Windows", "providers": ["claude"]}})
        try:
            start = time.monotonic()
            while not app.cats():
                app.root.update()
                time.sleep(.01)
                assert time.monotonic()-start < 10
            app.open(s)
            win = app.windows["Windows", s.key]
            while win.reading:
                app.root.update()
                time.sleep(.01)
                assert time.monotonic()-start < 15
            app.root.update()
            assert win.path.get() == path
            win.path.xview_moveto(1)
            sample = "한글 시험 끝\n둘째 줄 🐈"
            win.text.insert("1.0", sample)
            win.close()
            assert app.drafts["Windows", s.key] == sample
            print(dpi, "dpi", app.root.winfo_width(), app.root.winfo_height(), "경로와 초안 보존")
        finally:
            app.quit()


if __name__ == "__main__":
    for scale in (96, 144, 192):
        check(scale)
        gc.collect()
