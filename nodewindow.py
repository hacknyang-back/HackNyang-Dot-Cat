"""[노드] 창: 노드를 더하고, 고치고, 지운다. 접속이 되는 것을 본 뒤에만 설정에 적는다. 비밀번호는 묻지 않는다."""
import re
import threading
from tkinter import filedialog

import config
import register
import ui
from ui import FAINT

LIST = 12   # ~/.ssh/config에서 단추로 보여 줄 컴퓨터 수


class NodeWindow:
    def __init__(self, app):
        self.app, self.busy = app, False
        self.root = ui.window(app, "노드", 330)
        self.wide = app.px(330)
        self.body, self.note = None, None
        self.show_list()

    # ---- 화면 ----

    def fresh(self):
        """속을 비우고 새로 그린다. 알림 줄은 늘 맨 아래."""
        said = self.note["text"] if self.note else ""
        for child in self.root.winfo_children():
            child.destroy()
        self.body = ui.row(self.root)
        self.note = ui.label(self.root, said, wrap=self.wide)
        self.buttons = []

    def tell(self, text):
        if self.root.winfo_exists():
            self.note.config(text=text)
            ui.keep_inside(self.app, self.root)

    def show_list(self, said=""):
        self.fresh()
        ui.label(self.body, "노드 더하기", bold=True)
        ui.label(self.body, "Claude Code가 도는 컴퓨터를 사용자이름@주소로 적어요. 예: student@192.168.0.10", 8, FAINT, wrap=self.wide)
        bar = ui.row(self.body)
        self.address = ui.field(bar)
        self.address.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self.address.bind("<Return>", lambda _: self.add(self.address.get()))
        self.buttons.append(ui.button(bar, "연결", lambda: self.add(self.address.get())))
        mine = {vm["ssh"] for vm in self.app.nodes()}
        known = [name for name in register.computers() if name not in mine][:LIST]
        if known:
            ui.label(self.body, "~/.ssh/config에 적힌 컴퓨터", 8, FAINT)
            self.flow(known)
        ui.line(self.body, self.app)
        ui.label(self.body, "지금 보는 컴퓨터", bold=True)
        for name, watcher in self.app.watchers.items():
            bar = ui.row(self.body, pady=0)
            ui.label(bar, f"{name}   {watcher.address or '(이 PC)'}", side="left", wrap=self.wide - self.app.px(60))
        bar = ui.row(self.body)
        self.buttons.append(ui.button(bar, "전에 쓰던 config.json 가져오기", self.bring, size=8))
        self.note.config(text=said)
        self.address.focus_set()
        ui.keep_inside(self.app, self.root)

    def flow(self, names):
        """단추를 폭에 맞게 여러 줄로 놓는다."""
        bar, used = ui.row(self.body, pady=0), 0
        for name in names:
            made = ui.button(bar, name, lambda n=name: self.add(n), size=8)
            used += made.winfo_reqwidth() + self.app.px(5)
            if used > self.wide and len(bar.winfo_children()) > 1:
                made.destroy()
                bar = ui.row(self.body, pady=0)
                made = ui.button(bar, name, lambda n=name: self.add(n), size=8)
                used = made.winfo_reqwidth()
            self.buttons.append(made)

    # ---- 더하기 ----

    def add(self, address):
        address = address.strip()
        problem = self.wrong(address)
        if problem:
            self.tell(problem)
            return
        name = config.free_name(address.rpartition("@")[2], self.app.watchers)
        self.work(address, lambda count: self.added(name, address, count), "더하지 않았어요")

    def wrong(self, address):
        """주소를 써 볼 것도 없이 틀렸으면 그 까닭."""
        if not address:
            return "사용자이름@주소를 적으세요."
        if not config.ADDRESS.fullmatch(address):
            return "주소가 이상해요. 사용자이름@주소 모양으로, 빈칸 없이 적으세요."
        if re.fullmatch(r"[^:]*:\d+", address):
            return "포트는 여기에 적을 수 없어요. ~/.ssh/config에 Port로 적으면 그 이름이 단추로 나와요."
        if "@" not in address and address not in register.computers():
            return "사용자이름이 빠졌어요. 그 컴퓨터에 로그인할 때 쓰는 이름을 앞에 붙이세요. 예: student@" + address
        same = next((n for n, w in self.app.watchers.items() if w.address == address), None)
        return f"이미 있어요: {same}" if same else ""

    def work(self, address, done, failed):
        """다른 스레드에서 붙어 본다. 되면 done(세션 수)."""
        if self.busy:
            return
        self.busy = True
        self.lock("disabled")
        self.tell("접속해 보는 중…")
        calls = self.app.calls

        def run():
            try:
                count, why = register.connect(address, lambda text: calls.put(lambda: self.tell(text))), ""
            except register.CannotRegister as error:
                count, why = 0, str(error)
            except Exception as error:   # 여기서 스레드가 죽으면 "접속해 보는 중…"에 영영 멈춘다
                count, why = 0, f"모르는 오류가 났어요 ({type(error).__name__})"
            calls.put(lambda: finish(count, why))

        def finish(count, why):
            self.busy = False
            if self.root.winfo_exists():
                self.lock("normal")
            if why:
                self.tell(f"{failed} — {why}")
            else:
                done(count)
        threading.Thread(target=run, daemon=True).start()

    def lock(self, state):
        for button in self.buttons:
            if button.winfo_exists():
                button.config(state=state)

    def added(self, name, address, count):
        """창을 닫았어도 더한다. 터미널에서 등록까지 마친 사람은 더하기를 바란 것이다."""
        try:
            config.add_node(name, address)
        except (config.ConfigError, OSError) as error:
            self.tell(f"더하지 않았어요 — 설정에 적지 못했어요: {error}")
            return
        self.app.add_machine(name, address)
        if self.root.winfo_exists():
            self.show_list(f"더했어요: {name}. " + (f"지금 세션이 {count}개 있어요." if count else
                           "아직 켜진 Claude가 없어요. 그 컴퓨터의 tmux 안에서 claude를 켜면 고양이가 나타나요."))

    def bring(self):
        path = filedialog.askopenfilename(parent=self.root, title="전에 쓰던 config.json",
                                          filetypes=[("dot-cat 설정", "*.json")])
        if path:
            self.bring_from(path)

    def bring_from(self, path):
        try:
            new = config.bring_nodes(path)
        except (config.ConfigError, OSError) as error:
            self.tell(f"가져오지 못했어요 — {error}")
            return
        for vm in new:
            self.app.add_machine(vm["name"], vm["ssh"], vm.get("every"))
        self.show_list(f"노드 {len(new)}개를 가져왔어요. 원본은 그대로 있어요." if new else "새로 가져올 노드가 없어요.")
