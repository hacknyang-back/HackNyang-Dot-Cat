"""보이지 않는 창 하나. 두 가지를 듣는다: 또 켜졌다는 말, 알림이나 알림 영역의 고양이를 눌렀다는 말.

tkinter의 창으로는 이런 메시지를 받을 수 없어서 작은 창을 다른 스레드에 따로 둔다. 평소에는 자고 있어 CPU를 쓰지 않는다.
설정 폴더마다 이름이 다르다. 그래서 시험용으로 켠 창이 쓰고 있던 창을 부르지 않는다.
"""
import ctypes
import os
import threading
import time
import zlib
from ctypes import wintypes

import config

WM_CLOSE, WM_DESTROY, WM_LBUTTONUP = 0x10, 0x2, 0x202
SHOW, TRAY = 0x8001, 0x8002      # WM_APP + n. 또 켜졌다, 알림 영역에서 온 말
TOAST_CLICKED = 0x405            # NIN_BALLOONUSERCLICK
ONLY_MESSAGES = wintypes.HWND(-3)
HEARD = 1

user32, kernel = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
PROCEDURE = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class WindowClass(ctypes.Structure):  # WNDCLASSW
    _fields_ = [("style", wintypes.UINT), ("procedure", PROCEDURE), ("extra", ctypes.c_int), ("more", ctypes.c_int),
                ("instance", wintypes.HINSTANCE), ("icon", wintypes.HICON), ("cursor", wintypes.HANDLE),
                ("background", wintypes.HBRUSH), ("menu", wintypes.LPCWSTR), ("name", wintypes.LPCWSTR)]


kernel.GetModuleHandleW.argtypes, kernel.GetModuleHandleW.restype = [wintypes.LPCWSTR], wintypes.HMODULE
kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
kernel.CreateMutexW.restype = wintypes.HANDLE
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD] + \
    [ctypes.c_int] * 4 + [wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p]
user32.CreateWindowExW.restype = wintypes.HWND
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowExW.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM, wintypes.UINT,
                                       wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]


def name():
    return f"dot-cat-{zlib.crc32(os.path.normcase(os.path.abspath(config.DATA)).encode('utf-8')):08x}"


def first():
    """이 설정으로 켠 첫 번째 창인가? 돌려준 것을 프로그램이 끝날 때까지 들고 있어야 한다. 이미 켜져 있으면 None."""
    handle = kernel.CreateMutexW(None, False, "Local\\" + name())
    if ctypes.get_last_error() == 183 or not handle:   # ERROR_ALREADY_EXISTS. 권한이 다른 창이 쥐고 있으면 handle이 없다
        return None
    return handle


def ring(limit=5):
    """이미 켜진 창에게 앞으로 나오라고 한다. 들었으면 True. 막 켜지는 중일 수 있어 조금 기다린다."""
    until = time.monotonic() + limit
    while time.monotonic() < until:
        window = user32.FindWindowExW(ONLY_MESSAGES, None, name(), None)
        if window:
            owner, heard = wintypes.DWORD(), ctypes.c_size_t()
            user32.GetWindowThreadProcessId(window, ctypes.byref(owner))
            user32.AllowSetForegroundWindow(owner)   # 방금 누른 것은 이 프로그램이라, 앞에 나설 자격을 넘겨준다
            if user32.SendMessageTimeoutW(window, SHOW, 0, 0, 2, 2000, ctypes.byref(heard)) and heard.value == HEARD:
                return True
        time.sleep(0.1)
    return False


class Doorbell(threading.Thread):
    def __init__(self, shown, toast_clicked):
        """shown, toast_clicked는 이 스레드에서 불린다. tkinter를 만지면 안 되고 큐에 넣기만 해야 한다."""
        super().__init__(daemon=True)
        self.shown, self.toast_clicked = shown, toast_clicked
        self.window, self.ready = None, threading.Event()
        self.start()
        self.ready.wait(5)

    def run(self):
        me, title = kernel.GetModuleHandleW(None), name()
        self.procedure = PROCEDURE(self.hear)   # 창이 있는 동안 지워지지 않게 붙들어 둔다
        user32.RegisterClassW(ctypes.byref(WindowClass(procedure=self.procedure, instance=me, name=title)))
        self.window = user32.CreateWindowExW(0, title, title, 0, 0, 0, 0, 0, ONLY_MESSAGES, None, me, None)
        self.ready.set()
        message = wintypes.MSG()
        while self.window and user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            user32.DispatchMessageW(ctypes.byref(message))
        user32.UnregisterClassW(title, me)

    def hear(self, window, message, first, second):
        if message == SHOW or (message == TRAY and second == WM_LBUTTONUP):
            self.shown()
            return HEARD
        if message == TRAY and second == TOAST_CLICKED:
            self.toast_clicked()
            return HEARD
        if message == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(window, message, first, second)

    def close(self):
        user32.PostMessageW(self.window, WM_CLOSE, 0, 0)
        self.join(2)
