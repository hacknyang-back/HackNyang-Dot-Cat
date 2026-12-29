"""Windows 알림. 작업 표시줄 알림 영역에 고양이 아이콘을 두고 거기서 알림을 띄운다.

PowerShell을 부르는 방법보다 훨씬 가볍다 (프로세스를 새로 만들지 않는다).
눌렀다는 말은 doorbell.py의 창으로 온다. 그 말에는 "어느 알림"인지가 없어서, 떠 있는 알림을 늘 하나로 둔다.
"""
import ctypes
from ctypes import wintypes

from doorbell import TRAY

NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 1, 2, 4, 16
WM_GETICON = 0x7F
IDI_APPLICATION = 32512


class NOTIFYICONDATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT), ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON), ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD), ("szInfo", wintypes.WCHAR * 256),
        ("uVersion", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64), ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", wintypes.HICON)]


user32 = ctypes.WinDLL("user32")
shell32 = ctypes.WinDLL("shell32")
user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
user32.SendMessageW.restype = ctypes.c_ssize_t
user32.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
user32.LoadIconW.restype = wintypes.HICON
shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATA)]


class Toaster:
    def __init__(self, hwnd, bell):
        """hwnd는 아이콘을 빌려 올 창, bell은 눌렀다는 말을 들을 창."""
        icon = user32.SendMessageW(hwnd, WM_GETICON, 0, 0) or user32.LoadIconW(None, IDI_APPLICATION)
        self.data = NOTIFYICONDATA(cbSize=ctypes.sizeof(NOTIFYICONDATA), hWnd=bell, uID=1, uCallbackMessage=TRAY,
                                   hIcon=icon, szTip="dot-cat")
        self.target = None   # 지금 떠 있는 알림의 고양이 (컴퓨터, key). 여러 마리의 소식이면 None
        self.add()

    def add(self):
        self.data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        return shell32.Shell_NotifyIconW(NIM_ADD, self.data)

    def show(self, title, text, target=None):
        self.data.szInfoTitle, self.data.szInfo, self.data.uFlags = "", "", NIF_INFO
        shell32.Shell_NotifyIconW(NIM_MODIFY, self.data)   # 앞의 알림을 지운다. 남아 있으면 그것을 눌러도 새 고양이가 열린다
        self.target = target
        self.data.szInfoTitle, self.data.szInfo = title[:63], text[:255]
        self.data.uFlags = NIF_INFO
        if not shell32.Shell_NotifyIconW(NIM_MODIFY, self.data) and self.add():
            self.data.uFlags = NIF_INFO  # 탐색기가 다시 켜져 아이콘이 사라졌으면 다시 만든다
            shell32.Shell_NotifyIconW(NIM_MODIFY, self.data)

    def close(self):
        shell32.Shell_NotifyIconW(NIM_DELETE, self.data)
