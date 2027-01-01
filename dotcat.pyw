"""dot-cat: 여러 컴퓨터의 Claude Code와 Codex 세션을 도트 고양이로 보여 주는 작은 창.

켜는 법 (PowerShell): Start-Process pythonw dotcat.pyw
"""
import sys

if __name__ == "__main__" and sys.argv[1:]:  # 창 말고 따로 도는 일 (helper.py). Tk를 읽기 전에 갈라야 가볍다
    import helper
    helper.main(sys.argv[1:])
    sys.exit()

import ctypes
import queue
import sqlite3
import re
import threading
import time
import tkinter as tk
from ctypes import wintypes
from tkinter import messagebox, ttk

import config
import roster
from rosterwindow import Selection
from continuity import Continuity
import doorbell
import realwindow
import sender
import sessions
import sprites
from catwindow import CatWindow
from dresswindow import DressWindow
from helpwindow import HelpWindow
from looks import Looks
from nodewindow import NodeWindow
from providers import Watcher
from toast import Toaster
import ui
from preferences import Preferences
from ui import ACCENT, CARD, SOFT, FAINT, FONT, INK, PAPER

TICK = 600                       # 밀리초. 그림 두 장을 번갈아 보이는 간격
BUBBLE = {"waiting": "#ffd166", "done": "#b7e4c7", "stopped": "#f4b6b0"}  # 말풍선을 띄우는 상태와 색
if ui.DARK:
    BUBBLE.update(waiting="#744819", done="#185751", stopped="#823e4f")
BUBBLE.update(approval=BUBBLE["waiting"], failed=BUBBLE["stopped"])
GOOD, BAD = BUBBLE["done"], BUBBLE["stopped"]
EVERY = 2                        # 초. 상태를 읽는 간격
SEND_WAIT = 12                   # 초. 보낸 뒤 일하기 시작하는 것을 이만큼 기다려 본다


class App(Selection, Continuity):
    def __init__(self, settings, place=None):
        self.root = tk.Tk()
        self.root.title(f"dot-cat {config.VERSION}")
        self.root.configure(bg=PAPER)
        self.unit = self.root.winfo_fpixels("1i") / 96   # 화면 배율 (150%면 1.5)
        self.dot = max(2, round(2.6 * self.unit))        # 고양이 점 하나의 크기
        ui.style(self.root, self.px)
        place = place or {}
        self.theme = tk.StringVar(value=place.get("theme", "시스템"))
        self.scale = tk.StringVar(value=place.get("scale", "보통"))
        self.motion = tk.StringVar(value=place.get("motion", "보통"))
        self.columns = tk.StringVar(value=place.get("columns", "자동"))
        self.alerts = tk.BooleanVar(value=place.get("alerts", True))
        self.mini, self.full_width = False, None
        self.cell_w = self.px(139)
        self.dirty = True
        self.anim_tick = 0
        self.images, self.frame, self.layout, self.names = {}, 0, None, {}
        self.seats = {}        # 그림의 꼬리표 -> 거기 앉은 고양이
        self.windows = {}      # (컴퓨터, key) -> 열린 CatWindow
        self.jobs = threading.BoundedSemaphore(8)
        self.heard = False     # 컴퓨터 하나라도 답했는가. 그 전에는 고양이가 없다고 말하지 않는다
        self.looks = Looks()   # 사용자가 고른 이름, 털색, 옷
        self.others = {}       # 하나씩만 여는 창들: 이름 -> 창
        self.draft_origins = {}
        self.drafts = {}       # (컴퓨터, key) -> 쓰다 만 글. 메모리에만 둔다
        self.sending = {}      # (컴퓨터, key) -> 보내는 중인 글. 확인하는 동안은 (보내기 전 worked, 그만 볼 때, 글)
        self.marks = {}        # (컴퓨터, key) -> 고양이가 잠깐 할 말: (색, 큰 말, 작은 말, 그만할 때)

        local = settings.get("local", {})
        self.start_journal()
        self.roster = roster.Roster()
        if self.roster.error:
            messagebox.showwarning("목록", "목록 저장 파일을 읽지 못해 자동 감지만 표시합니다. roster.json을 확인하세요.", parent=self.root)
        self.receipts = {}     # UI에서 아직 시작을 확인하지 못한 Codex 요청
        self.results = queue.Queue(maxsize=256)   # 일꾼 스레드 -> 화면: 읽은 상태
        self.calls = queue.Queue()     # 일꾼 스레드 -> 화면: 대신 불러 줄 함수
        self.watchers, self.trackers = {}, {}

        place = place or {}
        self.place, self.moved = place, None             # 파일에 적힌 창 자리, 바로 앞 순간의 창 자리
        self.tall, self.expected = place.get("height"), None  # 사용자가 정한 높이, 우리가 정한 높이
        self.top = tk.BooleanVar(value=place.get("always_on_top", settings.get("always_on_top", True)))
        self.bar = bar = tk.Frame(self.root, bg=PAPER)
        bar.pack(fill="x", padx=5, pady=5)
        self.mini_bar = tk.Frame(self.root)
        ui.button(self.mini_bar, "펼치기", self.toggle_mini, size=8)
        ui.button(self.mini_bar, "기록", self.archive, "right", 8)
        ui.button(self.mini_bar, "목록", lambda:self.manage("표시 중"), size=8)
        self.register_btn = ui.button(bar, "+ 등록", self.manage, size=8)
        self.register_btn.config(bg=ACCENT, fg=PAPER)
        self.manager_btn = ui.button(bar, "목록", lambda:self.manage("숨김"), size=8)
        self.undo_btn = ui.button(bar, "되돌리기", self.undo_choice, size=8)
        self.statusbar = tk.Frame(self.root, bg=PAPER)
        self.statusbar.pack(fill="x",padx=9,pady=(0,4))
        self.summary = tk.Label(self.statusbar, bg=PAPER, fg=FAINT, font=(FONT, 9), anchor="w", text="고양이를 부르는 중…")
        for text, action in [("?", self.open_help), ("설정", self.preferences), ("노드", self.open_nodes),
                             ("보관함", self.archive), ("미니", self.toggle_mini)]:
            btn = ui.button(bar, text, action, "right", 8)
            if text == "보관함":
                btn.config(bg=ACCENT, fg=PAPER)
        self.summary.pack(fill="x")
        self.summary.bind("<Configure>",lambda e:self.summary.config(wraplength=max(80,e.width-4),justify="left"))
        self.filters = filters = tk.Frame(self.root, bg=PAPER)
        filters.pack(fill="x", padx=6, pady=(0, 3))
        self.scope, self.engine = tk.StringVar(value="모든 노드"), tk.StringVar(value="모든 AI")
        self.history = tk.BooleanVar(value=False)
        for variable, values in ((self.scope, ["모든 노드", "Windows", "VM"]),
                                 (self.engine, ["모든 AI", "Claude", "Codex"])):
            select = ttk.Combobox(filters, textvariable=variable, width=9, state="readonly", values=values,
                                  font=(FONT, 8))
            select.pack(side="left", padx=(0, 4))
            select.bind("<<ComboboxSelected>>", lambda _: self.redraw())
        tk.Checkbutton(filters, text="Codex 기록", variable=self.history, command=self.toggle_history,
                       bg=PAPER, activebackground=PAPER, font=(FONT, 8)).pack(side="left")
        ui.button(filters, "정리", lambda:self.manage("Codex 기록"), size=8)
        ui.button(filters, "감지 진단", self.diagnostics, "right", 8)
        self.shelf = tk.Frame(self.root, bg=PAPER)  # 고양이가 앉는 자리
        self.shelf.pack(fill="both", expand=True)
        self.scroll = tk.Scrollbar(self.shelf)
        self.canvas = tk.Canvas(self.shelf, bg=PAPER, highlightthickness=0, yscrollcommand=self.scroll.set,
                                width=self.cell_w * 3 + self.scroll.winfo_reqwidth() + self.px(20), height=self.px(140))
        self.scroll.config(command=self.canvas.yview)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.cats_h = self.px(140)                  # 고양이를 다 보이는 데 필요한 높이
        self.canvas.bind("<MouseWheel>", self.wheel)
        self.canvas.bind("<Button-1>", self.clicked)   # 고양이마다 tag_bind를 하면 다시 그릴 때마다 옛것이 남아 샌다
        self.canvas.bind("<Button-3>", self.menu)
        self.root.bind("<Control-l>", lambda _:self.manage("표시 중"))
        self.root.bind("<Control-z>", lambda _:self.undo_choice())
        self.canvas.bind("<Configure>", lambda _: self.redraw())

        self.resize_cats()
        self.apply_top()
        self.root.iconphoto(True, self.image("idle", 0, "#f0a04b", ""))
        self.root.update()
        if place:
            self.root.geometry(f"{max(place['width'], self.cell_w + self.px(20))}x{self.root.winfo_height()}"
                               f"+{place['x']}+{place['y']}")
        else:
            # 주 모니터의 오른쪽 아래. 그 안에 놓아야 fit이 옆 모니터를 고르지 않는다
            self.root.geometry(f"+{self.root.winfo_screenwidth() - self.root.winfo_width() - self.px(24)}"
                               f"+{self.root.winfo_screenheight() - self.root.winfo_height()}")
        self.root.minsize(self.px(480), self.px(140))
        self.root.update_idletasks()
        self.fit()
        if place.get("mini"):
            self.toggle_mini()
        self.handle = wintypes.HWND(int(self.root.wm_frame(), 16))
        self.bell = doorbell.Doorbell(lambda: self.calls.put(self.come_forward), self.toast_clicked)
        self.toaster = Toaster(int(self.root.wm_frame(), 16), self.bell.window)
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        self.add_machine(local.get("name", "내 PC"), None, local.get("every"), local.get("providers"))
        for vm in settings.get("vms", []):
            self.add_machine(vm["name"], vm["ssh"], vm.get("every"), vm.get("providers"))
        self.poll_launches()
        self.tick()

    def nodes(self):
        """이 PC가 아닌 컴퓨터들."""
        return [{"name": name, "ssh": w.address} for name, w in self.watchers.items() if w.address]

    def toggle_history(self):
        for watcher in self.watchers.values():
            self.history_options(watcher)
        self.redraw()

    def add_machine(self, name, address, every=None, engines=None):
        self.trackers[name] = sessions.Tracker(name)
        self.watchers[name] = Watcher(name, address, every or EVERY, self.results, self.nudge,
                                      engines or config.ENGINES)
        self.history_options(self.watchers[name])
        self.restore(self.watchers[name])
        self.watchers[name].start()

    def sending_to(self, name):
        return any(id[0] == name for id in set(self.sending) | self.cancelling)

    def close_windows(self, name):
        dress = self.others.get("dress")
        if dress and dress.root.winfo_exists() and dress.s.machine == name:
            dress.close()
        for id in [id for id in self.windows if id[0] == name]:
            self.windows[id].close()

    def change_machine(self, old, name, address, engines=None):
        """이름이나 주소를 바꾼다. 답 창은 닫지만 쓰던 글과 알던 상태는 남는다."""
        self.close_windows(old)
        self.draft_origins = {((name, k) if n == old else (n,k)): v for (n,k),v in self.draft_origins.items()}
        self.drafts = {((name, id[1]) if id[0] == old else id): text for id, text in self.drafts.items()}
        self.receipts = {((name, key) if n == old else (n, key)): val for (n, key), val in self.receipts.items()}
        self.mids = {((name, key) if n == old else (n, key)): val for (n, key), val in self.mids.items()}
        self.marks = {((name, id[1]) if id[0] == old else id): mark for id, mark in self.marks.items()}
        self.trackers = {(name if n == old else n): t for n, t in self.trackers.items()}
        self.watchers = {(name if n == old else n): w for n, w in self.watchers.items()}
        self.trackers[name].rename(name)
        self.looks.rename(old, name)
        watcher = self.watchers[name]
        if address != watcher.address or engines and tuple(engines) != watcher.engines:
            watcher.stop()
            if address != watcher.address:
                # 주소가 다른 기기에 이전 대화의 초안이 넘어가면 안 된다.
                for memory in self.draft_origins, self.drafts, self.receipts, self.marks, self.mids:
                    for key in [k for k in memory if k[0] == name]:
                        del memory[key]
            self.add_machine(name, address, watcher.every, engines or watcher.engines)
        else:
            watcher.rename(name)
        self.redraw()

    def remove_machine(self, name):
        self.close_windows(name)
        self.watchers.pop(name).stop()
        del self.trackers[name]
        for memory in self.draft_origins, self.drafts, self.marks, self.receipts, self.mids:
            for id in [id for id in memory if id[0] == name]:
                del memory[id]
        self.redraw()

    def nudge(self):
        """창을 깨운다. 다른 스레드에서 불러도 된다.

        다른 프로그램이 이 창을 찍으면(PrintWindow) Tk의 타이머가 사라져 tick이 멈추고, 옛 상태가 그대로 남는다.
        메시지가 하나라도 오면 다시 돈다. 그래서 상태를 읽을 때마다 아무 뜻 없는 메시지(WM_NULL)를 보낸다.
        """
        ctypes.windll.user32.PostMessageW(self.handle, 0, 0, 0)

    def px(self, n):
        return round(n * self.unit)

    # ---- 창 자리 ----

    def preferences(self):
        return self.open_once("preferences", lambda: Preferences(self))

    def archive(self):
        if self.book:
            from archive import Archive
            return self.open_once("archive", lambda: Archive(self))
        self.storage_warning()

    def edit_task(self, s=None, task=None, draft=None, new=False):
        if not self.book:
            self.storage_warning()
            return
        if s:
            if not s.talk or not s.cwd:
                messagebox.showwarning("작업 기록", "대화 ID와 폴더를 확인할 수 없어요.", parent=self.root)
                return
            if not new:
                task = self.book.watched.get(self.identity(s), (None,))[0]
        from archive import Editor
        return self.open_once(("edit",task or self.identity(s)), lambda: Editor(self,s,task,draft))

    def toggle_mini(self):
        self.mini = not self.mini
        left, top, right, bottom = self.work_area()
        if self.mini:
            self.full_width = self.root.winfo_width()
            self.bar.pack_forget()
            self.statusbar.pack_forget()
            self.filters.pack_forget()
            self.mini_bar.pack(fill="x", before=self.shelf)
            width = self.px(137)
            self.root.minsize(width, self.px(100))
        else:
            self.mini_bar.pack_forget()
            self.bar.pack(fill="x", before=self.shelf, padx=5, pady=5)
            self.statusbar.pack(fill="x",before=self.shelf,padx=9,pady=(0,4))
            self.filters.pack(fill="x", before=self.shelf, padx=6, pady=(0,3))
            width = self.full_width
            self.root.minsize(self.px(480), self.px(140))
        x = left if self.root.winfo_x() < (left+right)//2 else right-width-self.px(12)
        self.root.geometry(f"{width}x{self.root.winfo_height()}+{x}+{self.root.winfo_y()}")
        self.root.update_idletasks()
        self.resize_cats()
        self.fit()

    def resize_cats(self, event=None):
        scale = {"작게":2, "크게":4}.get(self.scale.get(), 3)
        self.dot = max(1, round((1.55 if self.mini else scale)*self.unit))
        self.cell_w = self.px(115 if self.mini else 139 + 8*(scale-3))
        self.images.clear()
        self.redraw()

    def apply_top(self):
        self.root.attributes("-topmost", self.top.get())

    def work_area(self):
        """이 창이 있는 모니터에서 작업 표시줄을 뺀 자리 (왼쪽, 위, 오른쪽, 아래). 없는 자리면 가장 가까운 모니터."""
        class Monitor(ctypes.Structure):
            _fields_ = [("size", wintypes.DWORD), ("all", wintypes.RECT), ("work", wintypes.RECT),
                        ("flags", wintypes.DWORD)]
        user32, info = ctypes.WinDLL("user32"), Monitor(size=ctypes.sizeof(Monitor))
        user32.MonitorFromWindow.restype = wintypes.HMONITOR
        found = wintypes.HMONITOR(user32.MonitorFromWindow(wintypes.HWND(int(self.root.wm_frame(), 16)), 2))
        user32.GetMonitorInfoW(found, ctypes.byref(info))
        return info.work.left, info.work.top, info.work.right, info.work.bottom

    def fit(self):
        """내용에 맞게 높이를 바꾼다. 화면보다 커지면 고양이 자리만 줄이고 스크롤을 단다."""
        self.root.update_idletasks()
        left, top, right, bottom = self.work_area()
        title = self.root.winfo_rooty() - self.root.winfo_y()
        others = self.root.winfo_reqheight() - self.canvas.winfo_reqheight()
        room = bottom - top - title - self.px(10)
        height = min(self.tall or others + self.cats_h, room)
        shown = max(self.px(60), height - others)
        self.canvas.config(height=shown, scrollregion=(0, 0, 1, max(self.cats_h, shown)))
        if shown < self.cats_h:
            self.scroll.pack(side="right", fill="y", before=self.canvas)
        else:
            self.scroll.pack_forget()
        self.expected, width = others + shown, min(self.px(137) if self.mini else self.root.winfo_width(), right-left-self.px(14))
        x = max(left, min(self.root.winfo_x(), right - width))
        y = max(top, min(self.root.winfo_y(), bottom - title - self.expected - self.px(10)))
        self.root.geometry(f"{width}x{self.expected}+{x}+{y}")

    def settle(self):
        """고양이 자리가 달라졌을 때. 사용자가 높이를 바꾸는 중이면 되돌리지 않고 remember에 맡긴다."""
        if self.root.winfo_height() == self.expected:
            self.fit()

    def remember(self):
        """창 자리가 바뀌어 한 순간 그대로면 window.json에 적는다."""
        if self.root.state() != "normal":
            return
        height = self.root.winfo_height()
        now = dict(x=self.root.winfo_x(), y=self.root.winfo_y(), width=self.full_width if self.mini else self.root.winfo_width(),
                   height=self.tall, always_on_top=self.top.get(), mini=self.mini, theme=self.theme.get(),
                   motion=self.motion.get(), scale=self.scale.get(), columns=self.columns.get(), alerts=self.alerts.get())
        if now == self.moved and height != self.expected:  # 사용자가 높이를 바꿨다
            self.tall = now["height"] = height
            self.fit()
        if now == self.moved and now != self.place:
            self.place = now
            try:
                config.save(config.WINDOW, now)
            except OSError:
                pass  # 못 적으면 다음에 켤 때 기본 자리에 뜬다
        self.moved = now

    def wheel(self, event):
        if self.canvas.winfo_height() < self.cats_h:
            self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def quit(self):
        self.moved = None
        self.remember()
        self.remember()
        for window in list(self.windows.values()):
            window.close()
        for watcher in self.watchers.values():
            watcher.stop()
        if self.book:
            self.book.db.close()
        self.toaster.close()
        self.bell.close()
        self.bell.shown = self.bell.toast_clicked = None
        self.images.clear()
        self.others.clear()
        self.root.destroy()

    def come_forward(self):
        """또 켰거나 알림 영역의 고양이를 눌렀다. 화면 밖에 있었으면 안으로 들인다."""
        if self.root.state() != "normal":
            self.root.deiconify()
        self.fit()
        self.root.lift()
        realwindow.bring(self.handle)

    def toast_clicked(self):
        """다른 스레드에서 불린다. 누른 순간의 고양이를 기억해 화면 스레드로 넘긴다."""
        target = self.toaster.target
        self.calls.put(lambda: self.open_from_toast(target))

    def open_from_toast(self, id):
        s = self.trackers[id[0]].cats.get(id[1]) if id and id[0] in self.trackers else None
        if s is None:   # 여러 마리의 소식이었거나, 그 사이에 세션이 끝났다
            self.come_forward()
            return
        self.open(s)
        window = self.windows[id].root
        if window.state() != "normal":
            window.deiconify()
        window.update_idletasks()
        realwindow.bring(wintypes.HWND(int(window.wm_frame(), 16)))

    # ---- 0.6초마다: 새 소식을 받고 그림을 넘긴다 ----

    def tick(self):
        try:
            self.step()
        finally:  # 한 번 틀려도 멈추지 않는다. 멈추면 옛 상태가 그대로 보인다
            self.root.after(TICK, self.tick)

    def step(self):
        changed, news = False, []
        while not self.calls.empty():
            self.calls.get()()
        while not self.results.empty():
            watcher, engine, found, error = self.results.get()
            if self.watchers.get(watcher.machine) is not watcher:
                continue
            if found and any(c.machine != watcher.machine for c in found):
                watcher.wakes[engine].set()
                continue
            tracker = self.trackers[watcher.machine]
            before = tracker.cats
            changed |= not self.heard
            self.heard = True
            if error and (error.state == "lost" or any(s.provider == engine for s in before.values())):
                tracker.fail(error, engine)
            else:
                news += tracker.update(found or [], engine)
            self.observe(watcher, before, tracker.cats)
            changed |= tracker.cats != before
            if engine == "codex":
                confirmed = watcher.providers[engine].confirmed
                while confirmed:
                    key, mid, outcome = confirmed.pop(0)
                    self.codex_result((watcher.machine, key), mid, outcome)
                finished = watcher.providers[engine].finished
                while finished:
                    self.outcome(*finished.pop(0))
        self.notify(news)
        now = time.monotonic()
        for name, watcher in self.watchers.items():
            for engine, due in watcher.due.items():
                if now > due:
                    before = self.trackers[name].cats
                    self.trackers[name].fail(sessions.ProbeError("unknown", "소식이 끊겼어요"), engine)
                    watcher.wakes[engine].set()
                    self.observe(watcher, before, self.trackers[name].cats)
                    changed |= self.trackers[name].cats != before
        if self.book and now >= self.next_expiry:
            self.next_expiry = now+60
            try:
                self.book.expire()
            except sqlite3.Error:
                self.storage_warning()
        self.check_sent(now)
        for id, mark in list(self.marks.items()):
            if now > mark[3]:
                del self.marks[id]
                changed = True
        self.dirty |= changed or self.layout is None or time.time() >= self.roster.next_change
        manager = self.others.get("roster")
        if (changed and manager and manager.root.winfo_exists() and manager.page.get()=="Codex 기록"
                and not manager.tree.selection()):
            manager.root.after_idle(manager.refresh)
        if self.dirty and self.root.state() == "normal":
            if (self.roster.options["mode"] == "수동" and not self.seats and self.layout is not None
                    and not self.roster.entries and self.heard and self.canvas.find_withtag("empty")):
                self.dirty = False
            else:
                self.redraw()
        self.anim_tick += 1
        if (self.layout and self.root.state() == "normal" and self.motion.get() != "멈춤"
                and (self.motion.get() != "절약" or self.anim_tick % 3 == 0)):
            self.frame ^= 1
            top = self.canvas.canvasy(0)
            bottom = top+self.canvas.winfo_height()
            for item, state, fur, wear in self.layout or ():
                if state in ("busy","waiting","approval","idle","done"):
                    y = self.canvas.coords(item)[1]
                    if y < bottom and y+sprites.SIZE*self.dot > top:
                        self.canvas.itemconfig(item, image=self.image(state, self.frame, fur, wear))
        for window in list(self.windows.values()):
            if window.root.winfo_viewable():
                window.refresh()
        for key, window in list(self.others.items()):
            if isinstance(key, tuple) and not window.root.winfo_exists():
                del self.others[key]
        self.remember()

    def notify(self, news):
        """알림은 하나만 뜬다. 누르면 그 고양이의 창이, 여러 마리의 소식이면 냥이 창이 나온다."""
        if not news or not self.alerts.get():
            return
        self.names = sessions.folder_names(self.cats())
        if self.root.state() == "normal":
            self.canvas.yview_moveto(0)  # 소식이 있는 고양이는 맨 앞에 있다
        said = [(f"{s.machine} · {s.engine} · {self.called(s)}", sessions.LABEL[s.state] + (f" {s.detail}" if s.detail else ""))
                for s in news]
        if len(news) == 1:
            self.toaster.show(*said[0], (news[0].machine, news[0].key))
        else:
            self.toaster.show(f"고양이 {len(news)}마리의 소식", "\n".join(f"{who} — {what}" for who, what in said))

    # ---- 글 넣기 ----

    def background(self, function, *args):
        if not self.jobs.acquire(blocking=False):
            return False

        def run():
            try:
                function(*args)
            finally:
                self.jobs.release()
        threading.Thread(target=run, daemon=True).start()
        return True

    def is_sending(self, id):
        return id in self.sending

    def failed(self, id):
        return id in self.marks and self.marks[id][0] == BAD

    def deliver(self, s, words):
        id = s.machine, s.key
        if (self.trackers[s.machine].cats.get(s.key) != s or sender.why_not(s)
                or self.is_sending(id) or id in self.receipts):
            return
        if not self.begin_delivery(s):
            return
        mid = self.mids[id]
        self.draft_origins[id] = s.cwd, s.talk
        if s.provider == "codex":
            self.receipts[id] = ("sending", words)
        self.sending[id], before = words, self.trackers[s.machine].worked[s.key]
        self.say(id, PAPER, "넣는 중…", "", 60)
        provider = self.watchers[s.machine].providers[s.provider]

        def work():  # 일꾼 스레드. tkinter는 화면 스레드에서만 만져야 하므로 결과는 큐로 넘긴다
            try:
                why = provider.send(s, words, mid) if s.provider == "codex" else provider.send(s, words)
            except Exception:  # 여기서 스레드가 죽으면 "넣는 중…"에 영영 멈춘다
                why = "uncertain" if s.provider == "codex" else "no-answer"
            if s.provider == "codex":
                self.calls.put(lambda: self.codex_result(id, mid, why, True))
            else:
                self.calls.put(lambda: self.delivered(id, why, words, before))
        if not self.background(work):
            self.receipts.pop(id, None)
            self.give_up(id, "overload", words)

    def codex_result(self, id, mid, result, reply=False):
        if self.mids.get(id) != mid:
            return
        if reply or result == "started":
            self.sending.pop(id, None)
        if id not in self.receipts:
            return
        previous, words = self.receipts[id]
        if previous == "queued" and result != "started":
            return
        window = self.windows.get(id)
        if result not in ("queued", "started", "uncertain"):
            del self.receipts[id]
            self.give_up(id, result, words)
            return
        self.record_result(id, result)
        if result == "uncertain":
            self.receipts[id] = (result, words)
            self.say(id, BAD, "등록 미확인", "재전송 안 함", 600)
            if not window:
                self.drafts.setdefault(id, words)
            return
        if self.drafts.get(id) == words:
            del self.drafts[id]
        if window and previous != "queued":
            window.sent(words)
        if result == "started":
            del self.receipts[id]
            self.say(id, GOOD, "시작 확인", "", 6)
            if window:
                window.note.config(text="보낸 글과 같은 ID로 작업을 시작했어요.")
        else:
            self.receipts[id] = ("queued", "")
            self.say(id, GOOD, "예약 등록됨", "시작 확인 중", 6)
        self.watchers[id[0]].wakes["codex"].set()

    def delivered(self, id, why, words, before):
        if why:
            self.give_up(id, why, words)
        else:
            self.sending[id] = before, time.monotonic() + SEND_WAIT, words
            self.watchers[id[0]].wakes["claude"].set()

    def check_sent(self, now):
        """보낸 세션이 정말 일하기 시작했는지 본다. 봤을 때만 "들어갔어요"라고 한다."""
        for id, waiting in list(self.sending.items()):
            if isinstance(waiting, str):
                continue
            before, until, words = waiting
            if self.trackers[id[0]].worked[id[1]] > before:
                del self.sending[id]
                self.record_result(id, "observed")
                self.say(id, GOOD, "활동 감지", "입력 일치 미확인", 6)
                if self.drafts.get(id) == words:  # 보내는 동안 새로 쓰고 창을 닫았으면 그 글은 남긴다
                    del self.drafts[id]
                if id in self.windows:
                    self.windows[id].sent(words)
                    self.windows[id].note.config(text="새 활동을 관측했어요. 입력 일치는 원래 창에서 확인하세요.")
            elif now > until:
                s = self.trackers[id[0]].cats.get(id[1])
                self.give_up(id, "no-answer" if s is None or s.state in ("lost", "unknown") else "no-start", words)
            else:
                self.watchers[id[0]].wakes["claude"].set()  # 확인하는 동안만 자주 읽는다

    def give_up(self, id, why, words):
        """못 넣었다. 글은 칸에 남기고 까닭을 알린다."""
        self.sending.pop(id, None)
        uncertain = why in ("no-answer", "no-start", "not-pressed", "paste-failed")
        self.record_result(id, "uncertain" if uncertain else "rejected")
        if uncertain:
            self.receipts[id] = "uncertain", ""
        short, how = sender.WHY_NOT[why]
        action = "전송 미확인" if uncertain else "못 넣었어요"
        self.say(id, BAD, action, short, 600)
        if id in self.windows:
            self.windows[id].note.config(text=f"{action} — {short}. {how}")
        else:
            newer = self.drafts.get(id, "")
            self.drafts[id] = words if newer in ("", words) else f"{words}\n\n{newer}"
            self.toaster.show(f"{id[0]} · {action}", f"{short}. {how}", id)

    def say(self, id, color, big, small, seconds):
        self.marks[id] = color, big, small, time.monotonic() + seconds
        self.redraw()

    # ---- 그리기 ----

    def cats(self):
        return [s for tracker in self.trackers.values() for s in tracker.cats.values()]

    def visible(self):
        rows = self.cats()
        if hasattr(self, "roster"):
            rows = self.roster.visible(rows, self.watchers, self.history.get(), self.protected)
        return [s for s in rows
                if (self.scope.get() == "모든 노드" or
                    self.scope.get() == ("VM" if self.watchers[s.machine].address else "Windows"))
                and self.engine.get() in ("모든 AI", s.engine) and (self.history.get() or not s.history)]

    def image(self, state, frame, fur_color, wear):
        key = state, frame, fur_color, wear
        if key not in self.images:
            fur = next(f for f in sprites.FURS if f[0] == fur_color)
            self.images[key] = tk.PhotoImage(data=sprites.png(state, frame, fur, self.dot, wear))
        return self.images[key]

    def called(self, s):
        """고양이를 부르는 이름. 지어 준 이름이 있으면 그것, 없으면 폴더 이름. 같은 폴더의 고양이들은 뒤의 번호로 가른다."""
        folder, mine = self.names.get((s.machine, s.key), ""), self.looks.of(s)["name"]
        project = self.project(s)
        if project:
            mine = mine or project["title"]
        choice = self.roster.entries.get(self.selected_key(s), {}) if s.machine in self.watchers else {}
        if choice.get("manual"):
            mine = mine or choice.get("label")
        twin = re.search(r" #\d+$", folder)
        return mine + (twin[0] if twin else "") if mine else folder or s.name or s.talk[:12]

    def dress(self, s):
        """꾸미기 창을 연다. 다른 고양이의 것이 열려 있으면 그 자리에서 바꾼다."""
        if "dress" in self.others and self.others["dress"].root.winfo_exists():
            self.others["dress"].close()
        return self.open_once("dress", lambda: DressWindow(self, s))

    def redraw(self):
        """고양이 목록이 바뀌었을 때만 부른다. 평소에는 그림만 바꾼다."""
        if self.root.state() in ("iconic", "withdrawn"):
            self.dirty = True
            return
        self.dirty = False
        cats, c = sessions.in_order(self.visible()), self.canvas
        self.names = sessions.folder_names(self.cats())
        c.delete("all")
        self.layout, self.seats = [], {}
        columns = max(1, c.winfo_width() // self.cell_w)
        if self.columns.get() in ("1","2","3","4","5","6"):
            columns = min(columns, int(self.columns.get()))
        y = 0
        # 긴급 상태가 있는 노드부터, 각 노드 안에서는 기다리는 고양이부터.
        groups, pins = {}, []
        for s in cats:
            project = self.project(s)
            if project and project["pin"]:
                pins.append((project["pin"], s.machine, s.cwd, s.key, s))
            else:
                groups.setdefault(s.machine, []).append(s)
        if pins:
            groups = {None: [p[-1] for p in sorted(pins)], **groups}
        cats = [s for group in groups.values() for s in group]
        rows = []
        offset = 0
        for group in groups.values():
            end = offset + len(group)
            rows.extend(range(start, min(start + columns, end)) for start in range(offset, end, columns))
            offset = end
        for row in rows:
            start = row.start
            if start and cats[start-1].machine != cats[start].machine:
                c.create_line(self.px(6), y, c.winfo_width()-self.px(6), y, fill=SOFT)
                y += self.px(4)
            for i in row:
                self.draw_cat(cats[i], f"cat{i}", (i - start) * self.cell_w + self.cell_w // 2
                              + max(0, (c.winfo_width()-columns*self.cell_w)//2))
            up = min(c.bbox(f"cat{i}")[1] for i in row)
            down = max(c.bbox(f"cat{i}")[3] for i in row)
            for i in row:
                c.move(f"cat{i}", 0, y - up + self.px(4))
            y += down - up + self.px(12)
        if not cats and self.heard:
            c.create_text(c.winfo_width() // 2, self.px(66), width=c.winfo_width() - self.px(40), justify="center",
                          fill=INK, tags="empty", font=(FONT, 9), text="아직 고양이가 없어요.\n\n필터와 [노드] 설정을 확인하세요.\n공유 서버 밖의 Codex는 [Codex 기록]에서 찾아보세요.")
        if max(y, self.px(140)) != self.cats_h:
            self.cats_h = max(y, self.px(140))
            self.root.after_idle(self.settle)
        self.summary.config(text=roster.summary(cats))
        hidden = {k for k,v in self.roster.entries.items() if v.get("hidden") or v.get("history")}
        self.manager_btn.config(text=f"숨김 {len(hidden | self.roster.temporary | self.roster.automatic)}")
        if self.roster.undo is None:
            self.undo_btn.pack_forget()
        elif not self.undo_btn.winfo_manager():
            self.undo_btn.pack(side="left",padx=2)

    def draw_cat(self, s, tag, x):
        """고양이 하나를 그림의 위쪽이 0이 되게 그린다. 말은 그 위로, 이름은 그 아래로 자란다."""
        id = s.machine, s.key

        def write(y, text, color, size=9, anchor="n", tags=()):
            return self.canvas.create_text(x, y, text=text, fill=color, font=(FONT, size), anchor=anchor,
                                           justify="center", width=self.cell_w - self.px(8), tags=(tag, *tags))
        paint = BUBBLE.get(s.state)
        big, detail = roster.description(s)
        def short(text, n):
            text = " ".join(text.split())
            return text if len(text)<=n else text[:n-4]+"…"+text[-3:]
        small = detail if s.state in (*BUBBLE, "idle", "unknown", "running") else ""  # 끊긴 까닭은 누르면 보인다
        if id in self.marks and s.state not in (*sessions.WAIT, "lost", "unknown", "running", "failed"):
            paint, big, small, _ = self.marks[id]
        y, color = -self.px(9), INK if paint else FAINT
        if small and not self.mini and not s.history:
            y = self.canvas.bbox(write(y, small if s.block == "writer" else short(small, 18), color, 7, "s", ("say",)))[1]
        write(y, big, color, 9, "s", ("say",))
        if paint:
            self.bubble(paint, tag)
        self.canvas.dtag("say")

        look = self.looks.of(s)
        fur, wear = look["fur"] or sprites.fur_for(s.machine + s.cwd)[0], look["wear"]
        item = self.canvas.create_image(x, 0, anchor="n", image=self.image(s.state, 0, fur, wear), tags=tag)
        self.layout.append((item, s.state, fur, wear))
        y = sprites.SIZE * self.dot + self.px(1)
        why = sender.why_not(s)
        can = ("후보 선택" if s.block == "manual" else sender.WHY_NOT[why][0]) if why else ("✎ 보내기 (예약)" if s.state == "busy" else "✎ 글 넣기")
        if id in self.receipts:
            can = {"sending":"넣는 중", "queued":"등록 · 시작 미확인", "uncertain":"등록 미확인"}[self.receipts[id][0]]
        folder = self.names.get(id, "") if look["name"] else ""   # 이름을 지어 줘도 어느 폴더인지는 보인다
        project = self.project(s)
        name = ("★ " if project and project["pin"] else "") + self.called(s)
        for text, color, size in ((f"{short(s.machine, 8)} · {s.engine}", ACCENT if s.provider == "codex" else ui.WARM, 8),
                                  (short(name, 8 if self.mini else 10), INK, 9),
                                  (short(folder,12) if not self.mini else "", FAINT, 7),
                                  (short(can,12) if not self.mini else "", FAINT, 7)):
            if text:
                y = self.canvas.bbox(write(y, text, color, size))[3]
        bounds = self.canvas.bbox(tag)
        half = self.cell_w//2-self.px(4)
        card = self.canvas.create_rectangle(x-half,bounds[1]-self.px(6),x+half,y+self.px(6),
                                            fill=CARD, outline=SOFT, tags=tag)
        self.canvas.tag_lower(card)
        self.seats[tag] = s

    def bubble(self, color, tag):
        """"say" 꼬리표가 붙은 글을 둘러싸는 말풍선."""
        x1, y1, x2, y2 = self.canvas.bbox("say")
        p, mid = self.px(4), (x1 + x2) // 2
        box = self.canvas.create_polygon(
            x1 - p, y1, x2 + p, y1, x2 + p, y2, mid + p, y2, mid, y2 + p, mid - p, y2, x1 - p, y2,
            fill=color, outline=INK, tags=tag)
        self.canvas.tag_lower(box, "say")

    # ---- 고양이를 누르면 ----

    def clicked(self, _):
        for tag in self.canvas.gettags("current"):   # 마우스 밑의 그림
            if tag in self.seats:
                self.open(self.seats[tag])
                return

    def open(self, s):
        """그 세션의 창을 연다. 이미 열려 있으면 앞으로 가져와 다시 읽는다."""
        if s.block == "manual":
            return self.manage()
        id = s.machine, s.key
        if self.failed(id):
            del self.marks[id]
        if id in self.windows:
            self.windows[id].root.lift()
            self.windows[id].load()
        else:
            self.windows[id] = CatWindow(self, s)
        self.redraw()

    def open_once(self, name, make):
        """하나만 여는 창. 이미 열려 있으면 앞으로 가져온다."""
        if name in self.others and self.others[name].root.winfo_exists():
            self.others[name].root.lift()
        else:
            self.others[name] = make()
        return self.others[name]

    def diagnostics(self):
        return self.open_once("diagnostics", lambda: Diagnostics(self))

    def open_nodes(self):
        return self.open_once("nodes", lambda: NodeWindow(self))

    def open_help(self):
        return self.open_once("help", lambda: HelpWindow(self))

    def seen(self, id):
        self.trackers[id[0]].seen(id[1])
        self.redraw()


class Diagnostics:
    def __init__(self, app):
        self.app = app
        self.root = tk.Toplevel(app.root)
        self.root.title("감지 진단")
        bar = tk.Frame(self.root, bg=PAPER)
        bar.pack(fill="x")
        ui.button(bar, "다시 확인", self.check)
        ui.button(bar, "익명 요약 복사", self.copy, "right")
        self.body = tk.Text(self.root, width=68, height=23, font=(FONT, 10), wrap="word",
                            bg=CARD, fg=INK, padx=12, pady=10, relief="flat")
        scroll = ttk.Scrollbar(self.root, command=self.body.yview)
        scroll.pack(side="right", fill="y")
        self.body.config(yscrollcommand=scroll.set)
        self.body.pack(fill="both", expand=True)
        self.previous = ""
        self.refresh()

    def report(self, anonymous):
        blocks = []
        for i, (name, watcher) in enumerate(self.app.watchers.items(), 1):
            title = f"노드 {i}" if anonymous else name
            rows = self.app.trackers[name].cats.values()
            lines = [watcher.diagnose(p, rows) for p in watcher.engines]
            blocks.append(title + "\n" + "\n\n".join(lines))
        return "\n\n".join(blocks)

    def refresh(self):
        if self.root.winfo_viewable() or not self.previous:
            rows = self.report(False)
            text = (f"필터로 숨김 {len(self.app.cats())-len(self.app.visible())} · 선택하지 않은 AI는 감시하지 않아요.\n"
                    "쓰기 잠금만 확인한 대화는 원래 창에서 대기 사유를 확인하세요.\n"
                    "목록 이탈은 종료 확정이 아니에요. 이전 작업은 보관함에서 찾을 수 있어요.\n\n" + rows)
            if text != self.previous:
                y = self.body.yview()[0]
                self.body.config(state="normal")
                self.body.delete("1.0", "end")
                self.body.insert("1.0", text)
                self.body.yview_moveto(y)
                self.body.config(state="disabled")
                self.previous = text
        self.root.after(1500, self.refresh)

    def copy(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.report(True))

    def check(self):
        for watcher in self.app.watchers.values():
            for p, provider in watcher.providers.items():
                if p == "codex":
                    provider.next_probe = provider.next_writer = 0
                elif watcher.node:
                    watcher.node.force = True
                else:
                    provider.source.last = None
                watcher.wakes[p].set()


def main():
    ctypes.WinDLL("shcore").SetProcessDpiAwareness(1)  # 고양이가 흐려지지 않게
    if config.FROZEN:  # exe는 자기 폴더의 DLL을 먼저 찾게 되어 있고 자식도 물려받는다. ssh와 claude에는 그러지 않게 한다
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    alone = doorbell.first()   # 끝날 때까지 들고 있어야 한다
    if not alone:
        if not doorbell.ring():
            messagebox.showwarning("dot-cat", "이미 켜져 있는데 앞으로 가져오지 못했어요.\n작업 표시줄에서 dot-cat을 눌러 보세요.")
        return
    try:
        brought = config.bring_old()
        settings = config.load()
    except config.ConfigError as error:
        messagebox.showerror("dot-cat", f"설정 파일이 이상해서 켜지 못했어요.\n{error}\n\n{error.path}")
        return
    except OSError as error:
        messagebox.showerror("dot-cat", f"설정을 읽거나 옮기지 못해 켜지 못했어요.\n{error}")
        return
    if brought:
        messagebox.showinfo("dot-cat", "전에 쓰던 설정을 새 자리로 베껴 왔어요. 이제 새 자리의 것만 읽어요.\n"
                            f"원본은 그대로 있어요.\n\n새 자리: {config.CONFIG}\n원본: {brought}")
    App(settings, config.load_window()).root.mainloop()


if __name__ == "__main__":
    main()
