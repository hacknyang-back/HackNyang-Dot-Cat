"""Windows 알림. 작업 표시줄 알림 영역에 고양이 아이콘을 두고 거기서 알림을 띄운다.

PowerShell을 부르는 방법보다 훨씬 가볍다 (프로세스를 새로 만들지 않는다).
"""
import ctypes
from ctypes import wintypes

NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_ICON, NIF_TIP, NIF_INFO = 2, 4, 16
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
    def __init__(self, hwnd):
        icon = user32.SendMessageW(hwnd, WM_GETICON, 0, 0) or user32.LoadIconW(None, IDI_APPLICATION)
        self.data = NOTIFYICONDATA(cbSize=ctypes.sizeof(NOTIFYICONDATA), hWnd=hwnd, uID=1,
                                   hIcon=icon, szTip="dot-cat")
        self.add()

    def add(self):
        self.data.uFlags = NIF_ICON | NIF_TIP
        return shell32.Shell_NotifyIconW(NIM_ADD, self.data)

    def show(self, title, text):
        self.data.szInfoTitle, self.data.szInfo = title[:63], text[:255]
        self.data.uFlags = NIF_INFO
        if not shell32.Shell_NotifyIconW(NIM_MODIFY, self.data) and self.add():
            self.data.uFlags = NIF_INFO  # 탐색기가 다시 켜져 아이콘이 사라졌으면 다시 만든다
            shell32.Shell_NotifyIconW(NIM_MODIFY, self.data)

    def close(self):
        shell32.Shell_NotifyIconW(NIM_DELETE, self.data)
