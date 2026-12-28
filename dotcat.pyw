"""dot-cat: 여러 컴퓨터의 Claude Code 세션을 도트 고양이로 보여 주는 작은 창.

켜는 법 (PowerShell): Start-Process pythonw dotcat.pyw
"""
import ctypes
import os
import queue
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import font, messagebox

import sender
import sessions
import sprites
from toast import Toaster

HERE = os.path.dirname(os.path.abspath(__file__))
TICK = 600                       # 밀리초. 그림 두 장을 번갈아 보이는 간격
PAPER, INK, FAINT = "#f6f1e7", "#3b3038", "#8a7f86"
BUBBLE = {"waiting": "#ffd166", "done": "#b7e4c7"}  # 말풍선을 띄우는 상태와 색
FONT = "Malgun Gothic"


class Watcher(threading.Thread):
    """컴퓨터 한 대를 맡아 정해진 간격으로 상태를 읽는다. 결과는 큐로만 넘긴다."""

    def __init__(self, name, host, every, results):
        super().__init__(daemon=True)
        self.machine, self.host, self.every, self.results = name, host, every, results
        self.wake = threading.Event()

    def run(self):
        while True:
            self.wake.clear()
            pause = self.every
            try:
                self.results.put((self.machine, sessions.probe(self.machine, self.host), None))
            except sessions.ProbeError as error:
                self.results.put((self.machine, None, error))
                pause = max(self.every, 30)  # 안 되는 컴퓨터를 자꾸 두드리지 않는다
            self.wake.wait(pause)


class App:
    def __init__(self, config):
        self.root = tk.Tk()
        self.root.title("dot-cat")
        self.root.configure(bg=PAPER)
        self.unit = self.root.winfo_fpixels("1i") / 96   # 화면 배율 (150%면 1.5)
        self.dot = max(2, round(2.6 * self.unit))        # 고양이 점 하나의 크기
        self.cell_w, self.cell_h = self.px(112), sprites.SIZE * self.dot + self.px(66)
        self.font = font.Font(family=FONT, size=9)
        self.images, self.frame, self.panel, self.layout = {}, 0, None, None

        local = config.get("local", {})
        self.results = queue.Queue()   # 일꾼 스레드 -> 화면: 읽은 상태
        self.calls = queue.Queue()     # 일꾼 스레드 -> 화면: 대신 불러 줄 함수
        self.watchers = {}
        for name, host, every in [(local.get("name", "내 PC"), None, local.get("every", 5))] + [
                (vm["name"], vm["ssh"], vm.get("every", 15)) for vm in config.get("vms", [])]:
            self.watchers[name] = Watcher(name, host, every, self.results)
        self.trackers = {name: sessions.Tracker(name) for name in self.watchers}

        self.top = tk.BooleanVar(value=config.get("always_on_top", True))
        bar = tk.Frame(self.root, bg=PAPER)
        bar.pack(fill="x")
        self.summary = tk.Label(bar, bg=PAPER, fg=FAINT, font=(FONT, 9), text="고양이를 부르는 중…")
        self.summary.pack(side="left", padx=6)
        tk.Checkbutton(bar, text="항상 위", variable=self.top, command=self.apply_top, bg=PAPER, fg=INK,
                       activebackground=PAPER, font=(FONT, 9)).pack(side="right")
        self.canvas = tk.Canvas(self.root, bg=PAPER, highlightthickness=0,
                                width=self.cell_w * 3, height=self.cell_h)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _: self.redraw())

        self.apply_top()
        self.root.iconphoto(True, self.image("idle", 0, "#f0a04b"))
        self.root.update()
        self.root.geometry(f"+{self.root.winfo_screenwidth() - self.root.winfo_width() - self.px(24)}+99999")
        self.fit()
        self.toaster = Toaster(int(self.root.wm_frame(), 16))
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        for watcher in self.watchers.values():
            watcher.start()
        self.tick()

    def px(self, n):
        return round(n * self.unit)

    def apply_top(self):
        self.root.attributes("-topmost", self.top.get())

    def fit(self):
        """내용에 맞게 높이를 바꾼다. 아래로 넘치면 창을 위로 올린다 (구석에 두어도 잘리지 않게)."""
        self.root.update_idletasks()
        height = self.root.winfo_reqheight()
        lowest = self.root.winfo_screenheight() - height - self.px(90)  # 제목 줄과 작업 표시줄 몫
        self.root.geometry(f"{self.root.winfo_width()}x{height}"
                           f"+{self.root.winfo_x()}+{max(0, min(self.root.winfo_y(), lowest))}")

    def quit(self):
        self.toaster.close()
        self.root.destroy()

    # ---- 0.6초마다: 새 소식을 받고 그림을 넘긴다 ----

    def tick(self):
        changed = False
        while not self.calls.empty():
            self.calls.get()()
        while not self.results.empty():
            machine, found, error = self.results.get()
            tracker, before = self.trackers[machine], self.trackers[machine].cats
            if error:
                tracker.fail(error)
            else:
                self.notify(tracker.update(found))
            changed |= tracker.cats != before
        if changed or self.layout is None:
            self.redraw()
        self.frame ^= 1
        for item, state, fur in self.layout:
            self.canvas.itemconfig(item, image=self.image(state, self.frame, fur))
        if self.panel:
            self.panel.refresh()
        self.root.after(TICK, self.tick)

    def notify(self, news):
        names = sessions.folder_names(self.cats())
        for s in news:
            self.toaster.show(f"{s.machine} · {names.get((s.machine, s.key), '')}",
                              sessions.LABEL[s.state] + (f" {s.detail}" if s.detail else ""))

    # ---- 그리기 ----

    def cats(self):
        return [s for tracker in self.trackers.values() for s in tracker.cats.values()]

    def image(self, state, frame, fur_color):
        key = state, frame, fur_color
        if key not in self.images:
            fur = next(f for f in sprites.FURS if f[0] == fur_color)
            self.images[key] = tk.PhotoImage(data=sprites.png(state, frame, fur, self.dot))
        return self.images[key]

    def redraw(self):
        """고양이 목록이 바뀌었을 때만 부른다. 평소에는 그림만 바꾼다."""
        cats, c = sessions.in_order(self.cats()), self.canvas
        names = sessions.folder_names(cats)
        c.delete("all")
        self.layout = []
        columns = max(1, c.winfo_width() // self.cell_w)
        for i, s in enumerate(cats):
            x = i % columns * self.cell_w + self.cell_w // 2
            y = i // columns * self.cell_h
            tag = f"cat{i}"
            words = c.create_text(x, y + self.px(14), text=sessions.LABEL[s.state], tags=tag,
                                  fill=INK if s.state in BUBBLE else FAINT, font=(FONT, 9))
            if s.state in BUBBLE:
                self.bubble(words, BUBBLE[s.state], tag)
            fur = sprites.fur_for(s.machine + s.cwd)[0]
            item = c.create_image(x, y + self.px(27), anchor="n", image=self.image(s.state, 0, fur), tags=tag)
            self.layout.append((item, s.state, fur))
            foot = y + self.px(27) + sprites.SIZE * self.dot
            for dy, text, color in (8, s.machine, FAINT), (23, names[s.machine, s.key], INK):
                c.create_text(x, foot + self.px(dy), text=self.short(text), fill=color, font=(FONT, 9), tags=tag)
            c.tag_bind(tag, "<Button-1>", lambda _, s=s: self.open_panel(s))
        rows = max(1, -(-len(cats) // columns))
        if int(c["height"]) != rows * self.cell_h:
            c.config(height=rows * self.cell_h)
            self.root.after_idle(self.fit)
        count = {state: sum(s.state == state for s in cats) for state in sessions.ORDER}
        self.summary.config(text=f"답 기다림 {count['waiting']} · 다 함 {count['done']} · 일함 {count['busy']}")

    def bubble(self, words, color, tag):
        x1, y1, x2, y2 = self.canvas.bbox(words)
        p, mid = self.px(4), (x1 + x2) // 2
        box = self.canvas.create_polygon(
            x1 - p, y1, x2 + p, y1, x2 + p, y2, mid + p, y2, mid, y2 + p, mid - p, y2, x1 - p, y2,
            fill=color, outline=INK, tags=tag)
        self.canvas.tag_lower(box, words)

    def short(self, text):
        """칸보다 긴 이름은 뒤쪽을 남긴다. 겹치는 폴더를 가르는 번호가 뒤에 붙기 때문이다."""
        cut = text
        while cut and self.font.measure(cut) > self.cell_w - self.px(6):
            cut = "…" + cut.lstrip("…")[1:]
        return cut

    def open_panel(self, s):
        self.trackers[s.machine].seen(s.key)
        self.redraw()
        if self.panel:
            self.panel.close()
        self.panel = Panel(self, s)
        self.fit()


class Panel:
    """고양이를 누르면 아래에 열리는 칸."""

    def __init__(self, app, s):
        self.app, self.machine, self.key, self.busy = app, s.machine, s.key, False
        self.host = app.watchers[s.machine].host
        self.box = tk.Frame(app.root, bg=PAPER, padx=8, pady=6)
        self.box.pack(fill="x", before=app.canvas, side="bottom")
        wrap = app.px(310)
        self.title = tk.Label(self.box, bg=PAPER, fg=INK, font=(FONT, 9, "bold"), anchor="w",
                              justify="left", wraplength=wrap)
        self.title.pack(fill="x")
        tk.Label(self.box, text=f"{s.cwd}\n{s.name}".strip(), bg=PAPER, fg=FAINT, font=(FONT, 8), anchor="w",
                 justify="left", wraplength=wrap).pack(fill="x")
        if self.host:
            self.text = tk.Text(self.box, height=4, width=10, font=(FONT, 10), wrap="word", undo=True)
            self.text.pack(fill="x", pady=4)
            self.text.bind("<Control-Return>", lambda _: self.send() or "break")
            self.text.bind("<Control-Key>", self.keep_hangul)
            self.text.focus_set()
            hint = "Ctrl+Enter로도 보내요."
        else:
            hint = ("Windows의 세션에는 여기서 글을 넣을 수 없어요. 원래 창에서 쓰거나, 원격 제어(/remote-control)를 "
                    "켠 세션이면 claude.ai/code 목록에서 위의 이름을 찾아 쓰세요.")
        self.note = tk.Label(self.box, text=hint, bg=PAPER, fg=INK, font=(FONT, 9), anchor="w",
                             justify="left", wraplength=wrap)
        self.note.pack(fill="x")
        row = tk.Frame(self.box, bg=PAPER)
        row.pack(fill="x", pady=(4, 0))
        self.button = tk.Button(row, text="보내기", command=self.send, font=(FONT, 9))
        if self.host:
            self.button.pack(side="left")
        tk.Button(row, text="claude.ai/code 목록 열기", font=(FONT, 9),
                  command=lambda: webbrowser.open("https://claude.ai/code")).pack(side="left", padx=4)
        tk.Button(row, text="닫기", command=self.close, font=(FONT, 9)).pack(side="right")
        self.refresh()

    def keep_hangul(self, event):
        """Ctrl을 누르면 조합 중이던 글자가 "Ctrl+글"로 들어오고 tkinter는 그것을 버린다. 받아서 넣는다."""
        if event.char and ord(event.char[0]) > 127:
            self.text.insert("insert", event.char)
            return "break"

    def session(self):
        return self.app.trackers[self.machine].cats.get(self.key)

    def refresh(self):
        s = self.session()
        state = f"{sessions.LABEL[s.state]} {s.detail}" if s else "끝난 세션이에요"
        if s and s.state == "waiting":
            state += " — 원래 창에서 답하세요"
        if s and s.state == "busy":
            state += "(뒤에서 도는 명령만 있어도 이렇게 보여요)"
        self.title.config(text=f"{self.machine} — {state}")
        ready = s is not None and s.state in ("idle", "done") and s.pid and not self.busy
        self.button.config(state="normal" if ready else "disabled")

    def close(self):
        self.box.destroy()
        self.app.panel = None
        self.app.fit()

    def tell(self, words):
        if self.app.panel is self:  # 칸이 이미 닫혔으면 아무 일도 없다
            self.note.config(text=words)
            self.app.fit()

    def say(self, words):
        """일꾼 스레드에서 쓰는 tell. tkinter는 화면 스레드에서만 만져야 한다."""
        self.app.calls.put(lambda: self.tell(words))

    def wipe(self, words):
        """보낸 글을 지운다. 그 사이에 새로 쓴 글이 있으면 그대로 둔다."""
        if self.app.panel is self and self.text.get("1.0", "end-1c") == words:
            self.text.delete("1.0", "end")

    def send(self):
        s = self.session()
        finish_hangul(self.text)
        words = self.text.get("1.0", "end-1c")
        if self.busy or not sender.clean(words):
            return
        if s is None or s.state not in ("idle", "done") or not s.pid:
            self.tell(sender.WHY_NOT["not-idle"])
            return
        self.busy = True
        self.tell("보내는 중…")
        threading.Thread(target=self.deliver, args=(s, words), daemon=True).start()

    def deliver(self, s, words):
        """글을 넣고, 그 세션이 정말 일하기 시작했는지 본 뒤에만 "보냈어요"라고 한다."""
        try:
            put, code, why = sender.send(self.host, s.pid, words)
            if not put:
                self.say(why)
                return
            self.app.calls.put(lambda: self.wipe(words))
            for _ in range(8):
                try:
                    now = {x.key: x.state for x in sessions.probe(self.machine, self.host)}.get(s.key)
                except sessions.ProbeError:
                    now = None
                if now in ("busy", "waiting"):
                    self.app.watchers[self.machine].wake.set()  # 고양이도 바로 바뀌게
                    self.say("보냈어요." if now == "busy" else "글을 넣었더니 답을 기다려요. 원래 창을 확인하세요.")
                    return
                time.sleep(1)
            self.say("글은 넣었지만 일하기 시작하는 것을 보지 못했어요. 원래 창을 확인하세요.")
        finally:
            self.busy = False


def finish_hangul(widget):
    """조합 중인 마지막 한글 글자를 칸에 확정한다. 이것이 없으면 "한글"이 "한"만 간다."""
    imm = ctypes.WinDLL("imm32")
    imm.ImmGetContext.restype = ctypes.c_void_p
    hwnd = ctypes.c_void_p(widget.winfo_id())
    context = ctypes.c_void_p(imm.ImmGetContext(hwnd))
    imm.ImmNotifyIME(context, 0x15, 1, 0)  # NI_COMPOSITIONSTR, CPS_COMPLETE
    imm.ImmReleaseContext(hwnd, context)
    widget.update()


def main():
    ctypes.WinDLL("shcore").SetProcessDpiAwareness(1)  # 고양이가 흐려지지 않게
    try:
        config = sessions.load_config(HERE)
        app = App(config)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        messagebox.showerror("dot-cat", f"config.json을 읽지 못했어요.\n{type(error).__name__}: {error}")
        return
    app.root.mainloop()


if __name__ == "__main__":
    main()
