"""진짜 Claude 창을 연다. 이 PC의 세션은 그 창을 앞으로, tmux 세션은 새 터미널에서 ssh로 붙는다."""
import ctypes
import shlex
import subprocess
import sys
from ctypes import wintypes

import helper
import sessions

NEW_CONSOLE = 0x10
user32 = ctypes.WinDLL("user32", use_last_error=True)
for function in user32.GetAncestor, user32.GetWindow:
    function.argtypes, function.restype = [wintypes.HWND, wintypes.UINT], wintypes.HWND
for function in user32.IsWindowVisible, user32.IsIconic, user32.SetForegroundWindow, user32.GetWindowTextLengthW:
    function.argtypes = [wintypes.HWND]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
WALKER = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

# 그 claude가 있는 tmux 칸에 붙는다. $1 = 프로세스 번호
ATTACH = sessions.TMUX + r'''
where= format='#{session_name}:#{window_index}.#{pane_index}'
if socket=$(tmux_env "$1"); then
    tty=/dev/$(ps -o tty= -p "$1")
    where=$([ -n "$socket" ] && tmux -S "$socket" list-panes -a -F "#{pane_tty} $format" |
            sed -n "s|^$tty ||p" | head -n 1)
else   # 그룹이 달라 environ을 못 읽는다
    find_pane "$1" "$format" && where=$found
fi
[ -n "$where" ] && exec tmux -S "$socket" attach -t "$where"
echo "세션을 찾지 못했어요. Enter를 누르면 닫혀요."; read -r _
'''


class PROCESS(ctypes.Structure):  # PROCESSENTRY32W
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD),
                ("heap", ctypes.c_size_t), ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
                ("parent", wintypes.DWORD), ("priority", wintypes.LONG), ("flags", wintypes.DWORD),
                ("name", wintypes.WCHAR * 260)]


def open_tmux(address, pid, startup=None):
    """새 터미널에서 ssh로 그 tmux 칸에 붙는다. 비밀번호를 묻거나 처음 보는 컴퓨터면 그 터미널에서 보인다."""
    command = ["ssh", "-t", "--", address, shlex.join(["sh", "-c", ATTACH, "dot-cat", str(int(pid))])]
    return subprocess.Popen(command, creationflags=NEW_CONSOLE, startupinfo=startup)


def find(pid):
    """이 PC의 세션이 보이는 창. 못 찾으면 0. 남의 콘솔에 잠깐 붙어야 해서 다른 프로세스에 맡긴다."""
    done = subprocess.run(helper.command("realwindow", str(int(pid))), stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=10, creationflags=sessions.NO_WINDOW)
    return int(done.stdout.strip() or 0)


def bring(window):
    """창을 앞으로. 사용자가 방금 이 프로그램의 단추를 눌렀을 때만 Windows가 허락한다."""
    if user32.IsIconic(window):
        user32.ShowWindow(window, 9)  # SW_RESTORE
    return bool(user32.SetForegroundWindow(window))


def _console_window(pid):
    """콘솔 창, 또는 Windows Terminal이면 그 콘솔을 보여 주는 창."""
    kernel = ctypes.WinDLL("kernel32")
    kernel.GetConsoleWindow.restype = wintypes.HWND
    kernel.FreeConsole()
    kernel.SetConsoleCtrlHandler(None, True)
    if not kernel.AttachConsole(pid):
        return 0
    window = kernel.GetConsoleWindow()
    kernel.FreeConsole()
    # Windows Terminal의 콘솔은 가짜 창(PseudoConsoleWindow)이고, 그것의 주인이 진짜 터미널 창이다.
    window = user32.GetAncestor(window, 3)  # GA_ROOTOWNER. 주인이 없으면 자기 자신
    name = ctypes.create_unicode_buffer(40)
    user32.GetClassNameW(window, name, 40)
    return window if user32.IsWindowVisible(window) and name.value != "PseudoConsoleWindow" else 0


def _parent_window(pid):
    """부모를 거슬러 올라가며 보이는 창이 딱 하나인 프로그램을 찾는다. 둘 이상이면 어느 것인지 몰라 포기한다."""
    windows = {}

    def collect(window, _):
        if user32.IsWindowVisible(window) and user32.GetWindowTextLengthW(window) and not user32.GetWindow(window, 4):
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(window, ctypes.byref(owner))
            windows.setdefault(owner.value, []).append(window)
        return True

    user32.EnumWindows(WALKER(collect), 0)
    processes = _processes()
    while pid in processes:
        pid, name = processes.pop(pid)
        if processes.get(pid, (0, ""))[1].lower() == "explorer.exe":
            return 0  # 바탕 화면까지 왔다
        if pid in windows:
            return windows[pid][0] if len(windows[pid]) == 1 else 0
    return 0


def _processes():
    """{프로세스 번호: (부모 번호, 파일 이름)}"""
    kernel = ctypes.WinDLL("kernel32")
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snapshot = wintypes.HANDLE(kernel.CreateToolhelp32Snapshot(2, 0))
    entry, found = PROCESS(size=ctypes.sizeof(PROCESS)), {}
    more = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
    while more:
        found[entry.pid] = entry.parent, entry.name
        more = kernel.Process32NextW(snapshot, ctypes.byref(entry))
    kernel.CloseHandle(snapshot)
    return found


def main(pid):
    print(_console_window(int(pid)) or _parent_window(int(pid)))


if __name__ == "__main__":
    main(sys.argv[1])
