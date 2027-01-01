"""격리 시험용 EXE와 그 자손만 합산한다. 제품에서는 사용하지 않는다."""
import ctypes as c
from ctypes import wintypes as w
from types import SimpleNamespace

import measure
import realwindow


def tree(pid):
    k = c.WinDLL("kernel32")
    k.CreateToolhelp32Snapshot.restype = k.OpenProcess.restype = w.HANDLE
    snapshot = w.HANDLE(k.CreateToolhelp32Snapshot(2, 0))
    entry = realwindow.PROCESS(size=c.sizeof(realwindow.PROCESS))
    parents = {}
    try:
        more = k.Process32FirstW(snapshot, c.byref(entry))
        while more:
            parents[entry.pid] = entry.parent, entry.threads
            more = k.Process32NextW(snapshot, c.byref(entry))
    finally:
        k.CloseHandle(snapshot)
    family = {pid}
    while extra := {p for p, (parent, _) in parents.items() if parent in family} - family:
        family.update(extra)
    private = work = cpu = 0
    handles = threads = read = write = 0
    for member in family:
        handle = k.OpenProcess(0x1010, False, member)
        if not handle:
            continue
        try:
            _, used, p, ws = measure.sample(SimpleNamespace(_handle=handle))
            io = (c.c_ulonglong*6)()
            n = w.DWORD()
            assert k.GetProcessIoCounters(w.HANDLE(handle), io)
            assert k.GetProcessHandleCount(w.HANDLE(handle), c.byref(n))
            handles += n.value
            threads += parents[member][1]
            private += p
            work += ws
            cpu += used
            read += io[3]
            write += io[4]
        finally:
            k.CloseHandle(w.HANDLE(handle))
    return dict(private_mb=round(private, 3), ws_mb=round(work, 3), handles=handles, threads=threads,
                children=len(family)-1, read=read, write=write, cpu_s=round(cpu, 4))
