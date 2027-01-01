"""임시 홈에서 예시 세션으로 실제 Tk 창만 PrintWindow로 찍는다."""
import ctypes as c
import sys
import time
import struct
import zlib
from pathlib import Path
from unittest.mock import patch
from ctypes import wintypes as w

import safe
import config
import demo
import sessions


def capture(root, name):
    root.update()
    width, height = root.winfo_width(), root.winfo_height()
    hwnd = w.HWND(root.winfo_id())
    gdi, user = c.WinDLL("gdi32"), c.WinDLL("user32")
    user.GetDC.restype = gdi.CreateCompatibleDC.restype = gdi.CreateCompatibleBitmap.restype = gdi.SelectObject.restype = w.HANDLE
    src = w.HANDLE(user.GetDC(hwnd))
    dc = w.HANDLE(gdi.CreateCompatibleDC(src))
    bitmap = w.HANDLE(gdi.CreateCompatibleBitmap(src, width, height))
    prev = w.HANDLE(gdi.SelectObject(dc,bitmap))
    assert user.PrintWindow(hwnd,dc,3)
    gdi.SelectObject(dc,prev)
    buf = c.create_string_buffer(4*width*height)
    info = struct.pack("<IiiHHIIIIII",40,width,-height,1,32,0,len(buf),0,0,0,0)
    assert gdi.GetDIBits(dc,bitmap,0,height,buf,info,0)
    gdi.DeleteObject(bitmap)
    gdi.DeleteDC(dc)
    user.ReleaseDC(hwnd,src)
    data = buf.raw
    rgb = bytearray(3*width*height)
    for i in range(3):
        rgb[i::3] = data[2-i::4]

    def chunk(kind, raw):
        return struct.pack(">I",len(raw))+kind+raw+struct.pack(">I",zlib.crc32(kind+raw))
    lines = b"".join(b"\0"+rgb[i:i+3*width] for i in range(0,len(rgb),3*width))
    Path("build",name+".png").write_bytes(b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",
                 width,height,8,2,0,0,0))+chunk(b"IDAT",zlib.compress(lines))+chunk(b"IEND",b""))


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv)>1 else "라이트"
    config.save(config.WINDOW, dict(x=60,y=60,width=570,theme=mode))
    module = demo.load_app()
    c.WinDLL("shcore").SetProcessDpiAwareness(1)
    import tkinter as tk

    class Scaled(tk.Tk):
        def __init__(self):
            super().__init__()
            self.tk.call("tk","scaling",120/72)
    with patch.object(tk,"Tk",Scaled), patch.object(module.Watcher,"start"):
        app = module.App(dict(always_on_top=False,local=dict(name="Windows"),
                              vms=[dict(name="개발 VM",ssh="demo@example.invalid")]),config.load_window())
    try:
        for i,(name,state,wear) in enumerate(zip(["도트냥","작업 검색","배포 도구","결제 서비스","웹 콘솔","문서 정리"],
                                                 ["busy","waiting","done","approval","busy","idle"],
                                                 ["headset","scarf","bow","flower","cap","stripes"])):
            machine = "Windows" if i<3 else "개발 VM"
            engine = "codex" if i%2==0 else "claude"
            cwd = ("D:\\dev\\" if i<3 else "/home/dev/")+name
            s = sessions.Session(machine,"demo"+str(i),state,cwd,pid=123,talk=f"demo-session-{i+1}",provider=engine,
                                 capabilities=("read","send","queue"))
            app.trackers[machine].cats[s.key] = s
            app.looks.choose(s, name="",fur=module.sprites.FURS[[0,1,6,3,7,5][i]][0],wear=wear)
            app.book.save(app.identity(s),machine,project=name,stage=["진행","보류","완료"][i%3],
                          title=["예약 취소 시험","한글 검색","서명 확인","권한 설정","렌더링 개선","도움말 수정"][i],
                          memo="같은 경로에서 대화 두 개를 열어 확인했어요.",issues="절전 뒤 복구 확인")
            if not i:
                first = s
        app.heard = True
        app.redraw()
        app.fit()
        app.root.update()
        capture(app.root,mode)
        manager = app.manage()
        capture(manager.root,mode+"-register")
        manager.root.destroy()
        capture(app.edit_task(first).root,mode+"-record")
        capture(app.archive().root,mode+"-archive")
        import answers
        with patch.object(module.CatWindow, "load"):
            app.open(first)
        ident = first.machine, first.key
        win = app.windows[ident]
        now = time.time()
        win.talk = first.talk
        win.loaded(answers.Reading(answers=[("## 예약 취소 시험\n\n다른 대화의 예약은 그대로 남아 있습니다.\n"
                                             "다음에는 연결이 끊겼을 때를 확인하겠습니다.", now)], now=now), "")
        app.receipts[ident] = ("queued", "")
        win.text.insert("1.0", "재접속한 뒤 같은 글이 두 번 들어가지 않는지 확인해 주세요.")
        win.refresh()
        capture(win.root,mode+"-queue")
        win.close()
        app.toggle_mini()
        capture(app.root,mode+"-mini")
    finally:
        app.quit()
