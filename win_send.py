"""이 PC의 콘솔 창에서 도는 세션에 프롬프트를 넣는다.  python win_send.py 프로세스번호 < 글

Windows 콘솔 API로 그 프로세스의 입력에 바로 넣는다. 키보드를 흉내 내는 것이 아니라서 창이 앞으로 나올
필요가 없고, 다른 창에 잘못 들어갈 수도 없다. sender.py의 SCRIPT처럼 "OK"나 "NO 까닭"을 찍는다.

남의 콘솔에 붙어 있는 동안 그 창이 닫히면 이 프로세스도 함께 끝난다. 그래서 냥이 창과 따로 돈다.
"""
import ctypes
import os
import sys
import time
from ctypes import wintypes

import sessions

KEY_EVENT = 1
LINE_INPUT, VT_INPUT = 0x2, 0x200          # 콘솔 입력 모드
READ_WRITE, SHARE, OPEN_EXISTING = 0xC0000000, 3, 3


class KeyRecord(ctypes.Structure):  # INPUT_RECORD 가운데 KEY_EVENT만 쓴다
    _fields_ = [("type", wintypes.WORD), ("down", wintypes.BOOL), ("repeat", wintypes.WORD), ("key", wintypes.WORD),
                ("scan", wintypes.WORD), ("char", wintypes.WCHAR), ("control", wintypes.DWORD)]


kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.CreateFileW.restype = wintypes.HANDLE
kernel.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
kernel.WriteConsoleInputW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                                      ctypes.POINTER(wintypes.DWORD)]


def ready(pid, talk):
    """지금 글을 받을 수 있는가? 허락을 묻는 화면이면 안 된다."""
    rows = sessions.ask_here("")
    targets = [s for s in rows if s.pid == pid]
    if getattr(rows, "invalid", 0) or len(targets) != 1:
        return False
    s = targets[0]
    if s.block or not talk or s.talk != talk:
        return False
    return s.state == "idle" or (s.state == "busy" and s.turn[:1] in (("done-bg",), ("idle",)))


def someone_else(pid):
    """claude보다 나중에 시작해 같은 콘솔을 쓰는 프로그램(편집기 따위)이 있는가?"""
    pids = (wintypes.DWORD * 256)()
    count = kernel.GetConsoleProcessList(pids, 256)
    times = {p: sessions.born(p) for p in pids[:count] if p != os.getpid()} if count <= 256 else {}
    if not times.get(pid) or None in times.values():
        return True  # 알 수 없으면 있는 것으로 친다
    return any(time > times[pid] for time in times.values())


def write(console, text):
    """글자를 한 번에 넣는다. 나눠 넣으면 사용자가 치는 글자가 사이에 끼어들 수 있다."""
    units = text.encode("utf-16-le")  # 이모지는 두 칸을 쓴다
    chars = [units[i:i + 2].decode("utf-16-le", "surrogatepass") for i in range(0, len(units), 2)]
    records = (KeyRecord * len(chars))(*[KeyRecord(KEY_EVENT, True, 1, 0, 0, c, 0) for c in chars])
    written = wintypes.DWORD()
    return kernel.WriteConsoleInputW(console, records, len(chars), written) and written.value == len(chars)


def put(pid, text, talk=""):
    if not ready(pid, talk):
        return "NO not-idle"
    kernel.FreeConsole()
    kernel.SetConsoleCtrlHandler(None, True)
    if not kernel.AttachConsole(pid):
        return "NO no-console"
    if someone_else(pid):
        return "NO editor"
    console = wintypes.HANDLE(kernel.CreateFileW("CONIN$", READ_WRITE, SHARE, None, OPEN_EXISTING, 0, None))
    mode = wintypes.DWORD()
    if not kernel.GetConsoleMode(console, mode) or mode.value & LINE_INPUT or not mode.value & VT_INPUT:
        return "NO not-foreground"  # claude의 입력 칸이 아니다
    # 터미널이 붙여 넣기를 알리는 방식 그대로: 여러 줄도 한 덩어리로 들어간다.
    if not write(console, "\x1b[200~" + text.replace("\n", "\r") + "\x1b[201~"):
        return "NO paste-failed"
    time.sleep(0.5)
    # Enter가 아니라 Ctrl+X Enter다. 허락 창에서는 아무 일도 하지 않는다 (sender.py의 4번).
    if not ready(pid, talk) or someone_else(pid) or not write(console, "\x18") or not write(console, "\r"):
        return "NO not-pressed"
    return "OK"


def main(pid, talk=""):
    try:
        print(put(int(pid), sys.stdin.buffer.read().decode("utf-8"), talk))
    except sessions.ProbeError:
        print("NO not-idle")


if __name__ == "__main__":
    main(*sys.argv[1:])
