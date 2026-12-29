"""dot-cat: 여러 컴퓨터의 Claude Code 세션을 도트 고양이로 보여 주는 작은 창.

켜는 법 (PowerShell): Start-Process pythonw dotcat.pyw
"""
import sys

if __name__ == "__main__" and sys.argv[1:]:  # 창 말고 따로 도는 일 (helper.py). Tk를 읽기 전에 갈라야 가볍다
    import helper
    helper.main(sys.argv[1:])
    sys.exit()

import ctypes
import queue
import re
import threading
import time
import tkinter as tk
from ctypes import wintypes
from tkinter import messagebox

import config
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
from toast import Toaster
from ui import FAINT, FONT, INK, PAPER

TICK = 600                       # 밀리초. 그림 두 장을 번갈아 보이는 간격
BUBBLE = {"waiting": "#ffd166", "done": "#b7e4c7", "stopped": "#f4b6b0"}  # 말풍선을 띄우는 상태와 색
GOOD, BAD = BUBBLE["done"], BUBBLE["stopped"]
EVERY = 2                        # 초. 상태를 읽는 간격
REST = 10                        # 초. 계속 닿지 않는 컴퓨터를 두드리는 간격
SEND_WAIT = 12                   # 초. 보낸 뒤 일하기 시작하는 것을 이만큼 기다려 본다


class Watcher(threading.Thread):
    """컴퓨터 한 대를 맡아 정해진 간격으로 상태를 읽는다. 결과는 큐로만 넘긴다.

    컴퓨터마다 스레드가 따로라서 한 대가 느리거나 꺼져도 나머지는 기다리지 않는다.
    """

    def __init__(self, name, address, every, results, nudge):
        super().__init__(daemon=True)
        self.machine, self.address, self.every, self.results, self.nudge = name, address, every, results, nudge
        self.node = None                     # SSH 접속. 이 PC면 None
        self.stopped = False
        self.wake = threading.Event()
        self.due = time.monotonic() + 60     # 이때까지 소식이 없으면 보이는 상태를 믿을 수 없다
        if address:
            try:
                import remote                # 노드가 있을 때만 SSH 라이브러리를 읽는다
                self.node = remote.Node(name, address)
            except ImportError:
                pass

        self.source = self.node or (Missing() if address else sessions.Here(name))

    def rename(self, name):
        self.machine = self.source.machine = name
        self.source.last = None              # 옛 이름으로 읽어 둔 것은 버린다

    def stop(self):
        """이 컴퓨터를 그만 본다. 이미 읽는 중이던 결과는 화면 쪽에서 버린다."""
        self.stopped = True
        self.wake.set()
        if self.node:
            self.node.close()

    def run(self):
        failures = 0
        while not self.stopped:
            self.wake.clear()
            try:
                self.results.put((self, self.source.ask(), None))
                failures = 0
            except Exception as error:       # 모르는 오류로 스레드가 죽으면 옛 상태가 영영 남는다
                if not isinstance(error, sessions.ProbeError):
                    error = sessions.ProbeError("unknown", f"냥이 안에서 오류가 났어요 ({type(error).__name__})")
                self.results.put((self, None, error))
                failures += 1
            self.nudge()
            # 한 번 끊긴 것은 곧 다시 잇고, 계속 안 되는 컴퓨터는 자꾸 두드리지 않는다.
            pause = REST if failures > 1 else self.every
            self.due = time.monotonic() + pause + sessions.TIMEOUT + 5
            if not self.stopped:
                self.wake.wait(pause)
        if self.node:
            self.node.close()                # 멈추라고 한 뒤에 다시 이었을 수 있다


class Missing:
    """asyncssh가 없을 때 노드의 자리를 지킨다."""
    machine = last = None

    def ask(self):
        raise sessions.ProbeError("unknown", "asyncssh를 깔아야 해요 (README)")


class App:
    def __init__(self, settings, place=None):
        self.root = tk.Tk()
        self.root.title("dot-cat")
        self.root.configure(bg=PAPER)
        self.unit = self.root.winfo_fpixels("1i") / 96   # 화면 배율 (150%면 1.5)
        self.dot = max(2, round(2.6 * self.unit))        # 고양이 점 하나의 크기
        self.cell_w = self.px(112)
        self.images, self.frame, self.layout, self.names = {}, 0, None, {}
        self.seats = {}        # 그림의 꼬리표 -> 거기 앉은 고양이
        self.windows = {}      # (컴퓨터, key) -> 열린 CatWindow
        self.heard = False     # 컴퓨터 하나라도 답했는가. 그 전에는 고양이가 없다고 말하지 않는다
        self.looks = Looks()   # 사용자가 고른 이름, 털색, 옷
        self.others = {}       # 하나씩만 여는 창들: 이름 -> 창
        self.drafts = {}       # (컴퓨터, key) -> 쓰다 만 글. 메모리에만 둔다
        self.sending = {}      # (컴퓨터, key) -> 보내는 중인 글. 확인하는 동안은 (보내기 전 worked, 그만 볼 때, 글)
        self.marks = {}        # (컴퓨터, key) -> 고양이가 잠깐 할 말: (색, 큰 말, 작은 말, 그만할 때)

        local = settings.get("local", {})
        self.results = queue.Queue()   # 일꾼 스레드 -> 화면: 읽은 상태
        self.calls = queue.Queue()     # 일꾼 스레드 -> 화면: 대신 불러 줄 함수
        self.watchers, self.trackers = {}, {}

        place = place or {}
        self.place, self.moved = place, None             # 파일에 적힌 창 자리, 바로 앞 순간의 창 자리
        self.tall, self.expected = place.get("height"), None  # 사용자가 정한 높이, 우리가 정한 높이
        self.top = tk.BooleanVar(value=place.get("always_on_top", settings.get("always_on_top", True)))
        bar = tk.Frame(self.root, bg=PAPER)
        bar.pack(fill="x")
        self.summary = tk.Label(bar, bg=PAPER, fg=FAINT, font=(FONT, 9), anchor="w", text="고양이를 부르는 중…")
        tk.Checkbutton(bar, text="항상 위", variable=self.top, command=self.apply_top, bg=PAPER, fg=INK,
                       activebackground=PAPER, font=(FONT, 9)).pack(side="right")
        tk.Button(bar, text="노드", font=(FONT, 8), command=self.open_nodes).pack(side="right")
        tk.Button(bar, text=" ? ", font=(FONT, 8), command=self.open_help).pack(side="right")
        self.summary.pack(side="left", padx=6)      # 단추 뒤에 놓아야 창이 좁을 때 단추가 아니라 이 글이 잘린다
        self.shelf = tk.Frame(self.root, bg=PAPER)  # 고양이가 앉는 자리
        self.shelf.pack(fill="both", expand=True)
        self.scroll = tk.Scrollbar(self.shelf)
        self.canvas = tk.Canvas(self.shelf, bg=PAPER, highlightthickness=0, yscrollcommand=self.scroll.set,
                                width=self.cell_w * 3 + self.scroll.winfo_reqwidth(), height=self.px(140))
        self.scroll.config(command=self.canvas.yview)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.cats_h = self.px(140)                  # 고양이를 다 보이는 데 필요한 높이
        self.canvas.bind("<MouseWheel>", self.wheel)
        self.canvas.bind("<Button-1>", self.clicked)   # 고양이마다 tag_bind를 하면 다시 그릴 때마다 옛것이 남아 샌다
        self.canvas.bind("<Configure>", lambda _: self.redraw())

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
        self.fit()
        self.handle = wintypes.HWND(int(self.root.wm_frame(), 16))
        self.bell = doorbell.Doorbell(lambda: self.calls.put(self.come_forward), self.toast_clicked)
        self.toaster = Toaster(int(self.root.wm_frame(), 16), self.bell.window)
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        self.add_machine(local.get("name", "내 PC"), None, local.get("every"))
        for vm in settings.get("vms", []):
            self.add_machine(vm["name"], vm["ssh"], vm.get("every"))
        self.tick()

    def nodes(self):
        """이 PC가 아닌 컴퓨터들."""
        return [{"name": name, "ssh": w.address} for name, w in self.watchers.items() if w.address]

    def add_machine(self, name, address, every=None):
        self.trackers[name] = sessions.Tracker(name)
        self.watchers[name] = Watcher(name, address, every or EVERY, self.results, self.nudge)
        self.watchers[name].start()

    def sending_to(self, name):
        return any(id[0] == name for id in self.sending)

    def close_windows(self, name):
        dress = self.others.get("dress")
        if dress and dress.root.winfo_exists() and dress.s.machine == name:
            dress.close()
        for id in [id for id in self.windows if id[0] == name]:
            self.windows[id].close()

    def change_machine(self, old, name, address):
        """이름이나 주소를 바꾼다. 답 창은 닫지만 쓰던 글과 알던 상태는 남는다."""
        self.close_windows(old)
        self.drafts = {((name, id[1]) if id[0] == old else id): text for id, text in self.drafts.items()}
        self.marks = {((name, id[1]) if id[0] == old else id): mark for id, mark in self.marks.items()}
        self.trackers = {(name if n == old else n): t for n, t in self.trackers.items()}
        self.watchers = {(name if n == old else n): w for n, w in self.watchers.items()}
        self.trackers[name].rename(name)
        self.looks.rename(old, name)
        watcher = self.watchers[name]
        if address != watcher.address:
            watcher.stop()
            self.watchers[name] = Watcher(name, address, watcher.every, self.results, self.nudge)
            self.watchers[name].start()
        else:
            watcher.rename(name)
        self.redraw()

    def remove_machine(self, name):
        self.close_windows(name)
        self.watchers.pop(name).stop()
        del self.trackers[name]
        for memory in self.drafts, self.marks:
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
        self.expected, width = others + shown, self.root.winfo_width()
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
        now = dict(x=self.root.winfo_x(), y=self.root.winfo_y(), width=self.root.winfo_width(),
                   height=self.tall, always_on_top=self.top.get())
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
        for watcher in self.watchers.values():
            if watcher.node:
                watcher.node.close()
        self.toaster.close()
        self.bell.close()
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
            watcher, found, error = self.results.get()
            if self.watchers.get(watcher.machine) is not watcher:
                continue  # 그 사이에 지웠거나 주소를 바꿨다
            if found and any(c.machine != watcher.machine for c in found):
                watcher.source.last = None
                continue  # 이름을 바꾸기 전에 읽은 것이다
            tracker = self.trackers[watcher.machine]
            before = tracker.cats
            changed |= not self.heard
            self.heard = True
            if error:
                tracker.fail(error)
            else:
                news += tracker.update(found)
            changed |= tracker.cats != before
        self.notify(news)
        now = time.monotonic()
        for name, watcher in self.watchers.items():
            if now > watcher.due:  # PC가 자다 깼거나 읽는 스레드가 멈췄다. 옛 상태를 보여 주지 않는다
                before = self.trackers[name].cats
                self.trackers[name].fail(sessions.ProbeError("unknown", "소식이 끊겼어요"))
                changed |= self.trackers[name].cats != before
        self.check_sent(now)
        for id, mark in list(self.marks.items()):
            if now > mark[3]:
                del self.marks[id]
                changed = True
        if changed or self.layout is None:
            self.redraw()
        self.frame ^= 1
        for item, state, fur, wear in self.layout:
            self.canvas.itemconfig(item, image=self.image(state, self.frame, fur, wear))
        for window in list(self.windows.values()):
            window.refresh()
        self.remember()

    def notify(self, news):
        """알림은 하나만 뜬다. 누르면 그 고양이의 창이, 여러 마리의 소식이면 냥이 창이 나온다."""
        if not news:
            return
        self.names = sessions.folder_names(self.cats())
        self.canvas.yview_moveto(0)  # 소식이 있는 고양이는 맨 앞에 있다
        said = [(f"{s.machine} · {self.called(s)}", sessions.LABEL[s.state] + (f" {s.detail}" if s.detail else ""))
                for s in news]
        if len(news) == 1:
            self.toaster.show(*said[0], (news[0].machine, news[0].key))
        else:
            self.toaster.show(f"고양이 {len(news)}마리의 소식", "\n".join(f"{who} — {what}" for who, what in said))

    # ---- 글 넣기 ----

    def is_sending(self, id):
        return id in self.sending

    def failed(self, id):
        return id in self.marks and self.marks[id][0] == BAD

    def deliver(self, s, words):
        id = s.machine, s.key
        self.sending[id], before = words, self.trackers[s.machine].worked[s.key]
        self.say(id, PAPER, "넣는 중…", "", 60)
        node = self.watchers[s.machine].node

        def work():  # 일꾼 스레드. tkinter는 화면 스레드에서만 만져야 하므로 결과는 큐로 넘긴다
            try:
                why = sender.send(node, s.pid, words)
            except Exception:  # 여기서 스레드가 죽으면 "넣는 중…"에 영영 멈춘다
                why = "no-answer"
            self.calls.put(lambda: self.delivered(id, why, words, before))
        threading.Thread(target=work, daemon=True).start()

    def delivered(self, id, why, words, before):
        if why:
            self.give_up(id, why, words)
        else:
            self.sending[id] = before, time.monotonic() + SEND_WAIT, words
            self.watchers[id[0]].wake.set()

    def check_sent(self, now):
        """보낸 세션이 정말 일하기 시작했는지 본다. 봤을 때만 "들어갔어요"라고 한다."""
        for id, waiting in list(self.sending.items()):
            if isinstance(waiting, str):
                continue
            before, until, words = waiting
            if self.trackers[id[0]].worked[id[1]] > before:
                del self.sending[id]
                self.say(id, GOOD, "들어갔어요!", "", 6)
                if self.drafts.get(id) == words:  # 보내는 동안 새로 쓰고 창을 닫았으면 그 글은 남긴다
                    del self.drafts[id]
                if id in self.windows:
                    self.windows[id].sent(words)
                    self.windows[id].note.config(text="들어갔어요. 일하기 시작했어요.")
            elif now > until:
                s = self.trackers[id[0]].cats.get(id[1])
                self.give_up(id, "no-answer" if s is None or s.state in ("lost", "unknown") else "no-start", words)
            else:
                self.watchers[id[0]].wake.set()  # 확인하는 동안만 자주 읽는다

    def give_up(self, id, why, words):
        """못 넣었다. 글은 칸에 남기고 까닭을 알린다."""
        self.sending.pop(id, None)
        short, how = sender.WHY_NOT[why]
        self.say(id, BAD, "못 넣었어요", short, 600)
        if id in self.windows:
            self.windows[id].note.config(text=f"못 넣었어요 — {short}. {how}")
        else:
            newer = self.drafts.get(id, "")
            self.drafts[id] = words if newer in ("", words) else f"{words}\n\n{newer}"
            self.toaster.show(f"{id[0]} · 못 넣었어요", f"{short}. {how}", id)

    def say(self, id, color, big, small, seconds):
        self.marks[id] = color, big, small, time.monotonic() + seconds
        self.redraw()

    # ---- 그리기 ----

    def cats(self):
        return [s for tracker in self.trackers.values() for s in tracker.cats.values()]

    def image(self, state, frame, fur_color, wear):
        key = state, frame, fur_color, wear
        if key not in self.images:
            fur = next(f for f in sprites.FURS if f[0] == fur_color)
            self.images[key] = tk.PhotoImage(data=sprites.png(state, frame, fur, self.dot, wear))
        return self.images[key]

    def called(self, s):
        """고양이를 부르는 이름. 지어 준 이름이 있으면 그것, 없으면 폴더 이름. 같은 폴더의 고양이들은 뒤의 번호로 가른다."""
        folder, mine = self.names.get((s.machine, s.key), ""), self.looks.of(s)["name"]
        twin = re.search(r" #\d+$", folder)
        return mine + (twin[0] if twin else "") if mine else folder

    def dress(self, s):
        """꾸미기 창을 연다. 다른 고양이의 것이 열려 있으면 그 자리에서 바꾼다."""
        if "dress" in self.others and self.others["dress"].root.winfo_exists():
            self.others["dress"].close()
        return self.open_once("dress", lambda: DressWindow(self, s))

    def redraw(self):
        """고양이 목록이 바뀌었을 때만 부른다. 평소에는 그림만 바꾼다."""
        cats, c = sessions.in_order(self.cats()), self.canvas
        self.names = sessions.folder_names(cats)
        c.delete("all")
        self.layout, self.seats = [], {}
        columns = max(1, c.winfo_width() // self.cell_w)
        y = 0
        for start in range(0, len(cats), columns):  # 한 줄씩. 이름이 긴 고양이가 있으면 그 줄만 높아진다
            row = range(start, min(start + columns, len(cats)))
            for i in row:
                self.draw_cat(cats[i], f"cat{i}", (i - start) * self.cell_w + self.cell_w // 2)
            up = min(c.bbox(f"cat{i}")[1] for i in row)
            down = max(c.bbox(f"cat{i}")[3] for i in row)
            for i in row:
                c.move(f"cat{i}", 0, y - up + self.px(4))
            y += down - up + self.px(12)
        if not cats and self.heard:
            c.create_text(c.winfo_width() // 2, self.px(66), width=c.winfo_width() - self.px(40), justify="center",
                          fill=INK, font=(FONT, 9), text="아직 고양이가 없어요.\n\n이 PC에서 Claude Code를 켜거나, [노드]에서 다른 "
                          "컴퓨터를 더하세요. 처음이면 [?]를 누르세요.")
        if max(y, self.px(140)) != self.cats_h:
            self.cats_h = max(y, self.px(140))
            self.root.after_idle(self.settle)
        count = {state: sum(s.state == state for s in cats) for state in sessions.ORDER}
        self.summary.config(text=f"답 기다림 {count['waiting']} · 다 함 {count['done']} · 일함 {count['busy']}")

    def draw_cat(self, s, tag, x):
        """고양이 하나를 그림의 위쪽이 0이 되게 그린다. 말은 그 위로, 이름은 그 아래로 자란다."""
        id = s.machine, s.key

        def write(y, text, color, size=9, anchor="n", tags=()):
            return self.canvas.create_text(x, y, text=text, fill=color, font=(FONT, size), anchor=anchor,
                                           justify="center", width=self.cell_w - self.px(8), tags=(tag, *tags))
        paint, big = BUBBLE.get(s.state), sessions.LABEL[s.state]
        small = s.detail if s.state in (*BUBBLE, "idle", "unknown") else ""  # 끊긴 까닭은 누르면 보인다
        if id in self.marks:
            paint, big, small, _ = self.marks[id]
        y, color = -self.px(9), INK if paint else FAINT
        if small:
            y = self.canvas.bbox(write(y, small, color, 7, "s", ("say",)))[1]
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
        can = f"✕ {sender.WHY_NOT[why][0]}" if why else "✎ 글 넣기"
        folder = self.names[id] if look["name"] else ""   # 이름을 지어 줘도 어느 폴더인지는 보인다
        for text, color, size in (s.machine, FAINT, 9), (self.called(s), INK, 9), (folder, FAINT, 7), (can, FAINT, 7):
            if text:
                y = self.canvas.bbox(write(y, text, color, size))[3]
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

    def open_nodes(self):
        return self.open_once("nodes", lambda: NodeWindow(self))

    def open_help(self):
        return self.open_once("help", lambda: HelpWindow(self))

    def seen(self, id):
        self.trackers[id[0]].seen(id[1])
        self.redraw()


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
