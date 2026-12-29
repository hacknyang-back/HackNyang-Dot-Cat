"""이 PC의 콘솔에서 도는 가짜 Claude Code. 들어온 글자를 받은 그대로 파일에 적는다:  python fake_claude.py 파일"""
import ctypes
import sys
from ctypes import wintypes

kernel = ctypes.WinDLL("kernel32")
kernel.GetStdHandle.restype = wintypes.HANDLE
keyboard = wintypes.HANDLE(kernel.GetStdHandle(-10))
kernel.SetConsoleMode(keyboard, 0x200)   # 줄 단위가 아니고 VT 입력. 진짜 Claude Code의 글 칸과 같다
with open(sys.argv[1], "w", encoding="utf-8", newline="") as f:
    f.write("|")
    f.flush()
    piece, count = ctypes.create_unicode_buffer(1000), wintypes.DWORD()
    while kernel.ReadConsoleW(keyboard, piece, 1000, ctypes.byref(count), None):
        f.write(piece[:count.value].encode("utf-16", "surrogatepass").decode("utf-16", "replace"))
        f.flush()
