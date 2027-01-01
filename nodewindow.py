"""[노드] 창: 노드를 더하고, 고치고, 지운다. 접속이 되는 것을 본 뒤에만 설정에 적는다. 비밀번호는 묻지 않는다."""
import re
import tkinter as tk
import threading
from tkinter import filedialog, messagebox

import config
import hooks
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
        ui.label(self.body, "Claude 또는 Codex가 도는 컴퓨터를 사용자이름@주소로 적어요.", 8, FAINT, wrap=self.wide)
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
        import shutil
        import ctypes
        status = (ctypes.c_ulong * 16)()
        status[0] = ctypes.sizeof(status)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            free = shutil.disk_usage(config.DATA).free/2**30
            ui.label(self.body, f"이 PC   메모리 {status[1]}% 사용   ·   저장 공간 {free:.1f} GB 남음",
                     8, ui.WARM if free < 5 or status[1] >= 90 else FAINT)
        for name, watcher in self.app.watchers.items():
            bar = ui.row(self.body, pady=0)
            self.buttons.append(ui.button(bar, "고치기", lambda n=name: self.show_one(n), "right", 8))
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

    # ---- 고치기 ----

    def show_one(self, name, said=""):
        self.fresh()
        watcher = self.app.watchers[name]
        bar = ui.row(self.body)
        self.buttons.append(ui.button(bar, "◀ 목록", self.show_list, size=8))
        ui.label(bar, name, bold=True, side="left")
        ui.label(self.body, "이름", 8, FAINT)
        self.name = ui.field(self.body, name)
        self.name.pack(fill="x")
        self.address = None
        if watcher.address:
            ui.label(self.body, "주소", 8, FAINT)
            self.address = ui.field(self.body, watcher.address)
            self.address.pack(fill="x")
        bar = ui.row(self.body)
        ui.label(bar, "감시할 AI", side="left")
        self.engines = {}
        for engine in config.ENGINES:
            chosen = self.engines[engine] = tk.BooleanVar(value=engine in watcher.engines)
            button = tk.Checkbutton(bar, text=engine.capitalize(), variable=chosen, bg=ui.PAPER, font=(ui.FONT, 9))
            button.pack(side="left")
            self.buttons.append(button)
        for engine, provider in watcher.providers.items():
            ui.label(self.body, f"{engine.capitalize()} · {provider.info}", 8, FAINT, wrap=self.wide)
        bar = ui.row(self.body)
        self.buttons.append(ui.button(bar, "저장", lambda: self.save(name)))
        if watcher.address:
            self.buttons.append(ui.button(bar, "연결", lambda: self.again(name)))
            self.buttons.append(ui.button(bar, "지우기", lambda: self.remove(name), "right"))
        ui.line(self.body, self.app)
        ui.label(self.body, "Claude 훅", bold=True)
        ui.label(self.body, "넣으면 답이 끝난 때를 정확히 알아요. 뒤에서 서버가 돌고 있어도 \"다 했어요\"가 떠요. "
                 "먼저 무엇이 바뀌는지 보여 주고, 그다음에 바꿔요.", 8, FAINT, wrap=self.wide)
        bar = ui.row(self.body)
        self.buttons.append(ui.button(bar, "훅 넣기…", lambda: self.hook(name, "install")))
        self.buttons.append(ui.button(bar, "훅 빼기…", lambda: self.hook(name, "remove")))
        self.plan = ui.row(self.body)
        self.note.config(text=said)
        ui.keep_inside(self.app, self.root)

    def save(self, old):
        watcher = self.app.watchers[old]
        name, address = self.name.get().strip(), self.address.get().strip() if self.address else None
        engines = tuple(k for k,v in self.engines.items() if v.get())
        if not engines:
            self.tell("감시할 AI를 하나 이상 고르세요.")
            return
        if (name, address, engines) == (old, watcher.address, watcher.engines):
            self.tell("바뀐 것이 없어요.")
            return
        others = [{"name": n, "ssh": "taken"} for n in self.app.watchers if n != old]
        try:
            config.check({"local": {"name": name}, "vms": others})
        except config.ConfigError as error:
            self.tell(str(error))
            return
        if address != watcher.address:
            problem = self.wrong(address)
            if problem:
                self.tell(problem)
                return
            self.work(address, lambda _: self.changed(old, name, address, engines), "바꾸지 않았어요")
        else:
            self.changed(old, name, address, engines)

    def changed(self, old, name, address, engines):
        if old not in self.app.watchers:
            return
        if self.app.sending_to(old):
            self.tell("바꾸지 않았어요 — 그 컴퓨터에 글을 보내는 중이에요. 끝난 뒤에 다시 누르세요.")
            return
        try:
            config.change_node(old, name, address,
                               engines if engines != self.app.watchers[old].engines else None)
        except (config.ConfigError, OSError, StopIteration) as error:
            self.tell(f"바꾸지 않았어요 — 설정에 적지 못했어요: {error}")
            return
        self.app.change_machine(old, name, address, engines)
        if self.root.winfo_exists():
            self.show_one(name, "바꿨어요.")

    def again(self, name):
        address = self.app.watchers[name].address
        self.work(address, lambda count: self.tell(f"SSH로 연결돼요. 세션은 메인 창에서 확인하세요."), "연결하지 못했어요")

    def remove(self, name):
        if not messagebox.askyesno("dot-cat", f"{name}을(를) 냥이 창에서 지울까요?\n\n그 컴퓨터의 세션과 파일은 그대로예요. "
                                   "넣어 둔 훅과 SSH 열쇠도 남아요. 훅은 지우기 전에 [훅 빼기…]로 빼세요.\n"
                                   "이 노드의 답 창에 쓰던 글은 사라져요.", parent=self.root):
            return
        if self.app.sending_to(name):   # 묻는 동안에도 답 창에서는 보낼 수 있어서, 대답을 들은 뒤에 본다
            self.tell("지우지 않았어요 — 그 컴퓨터에 글을 보내는 중이에요. 끝난 뒤에 다시 누르세요.")
            return
        try:
            config.remove_node(name)
        except (config.ConfigError, OSError) as error:
            self.tell(f"지우지 않았어요 — 설정에 적지 못했어요: {error}")
            return
        self.app.remove_machine(name)
        self.show_list(f"지웠어요: {name}")

    # ---- 훅 ----

    def hook(self, name, action, expect=None):
        """expect가 없으면 무엇이 바뀌는지만 보여 주고, 있으면 정말 바꾼다."""
        if self.busy:
            return
        watcher = self.app.watchers[name]
        if watcher.address and not watcher.node:   # node가 None이면 hooks.on은 이 PC를 고친다
            self.tell("안 됐어요 — asyncssh를 깔아야 해요 (README)")
            return
        self.busy = True
        self.lock("disabled")
        self.clear_plan()
        self.tell("바꾸는 중…" if expect else "무엇이 바뀌는지 보는 중…")
        node, calls, tracker = watcher.node, self.app.calls, self.app.trackers[name]
        step = action if expect else {"install": "preview", "remove": "preview-remove"}[action]

        def run():
            try:
                done, why = hooks.on(node, step, expect=expect), ""
            except hooks.HookError as error:
                done, why = None, str(error)
            except Exception as error:
                done, why = None, f"모르는 오류가 났어요 ({type(error).__name__})"
            calls.put(lambda: finish(done, why))

        def finish(done, why):
            self.busy = False
            if expect and not why:
                tracker.unhooked = action == "remove"   # 앞으로 기록이 오지 않는 것을 알아야 옛 기록에 매이지 않는다
            if not self.root.winfo_exists():
                return
            self.lock("normal")
            if why:
                self.tell(f"안 됐어요 — {why}")
            elif expect:
                self.tell(done + ("\n다음에 넣는 글부터 기록돼요. Claude를 다시 켤 필요는 없어요." if action == "install" else ""))
            else:
                self.tell("")
                self.show_plan(name, action, *done)
        threading.Thread(target=run, daemon=True).start()

    def clear_plan(self):
        for child in self.plan.winfo_children():
            child.destroy()

    def show_plan(self, name, action, mark, text):
        self.clear_plan()
        ui.label(self.plan, f"{name}에서 이렇게 바뀌어요", bold=True)
        ui.label(self.plan, text, 8, wrap=self.wide)
        bar = ui.row(self.plan)
        self.buttons.append(ui.button(bar, "이대로 바꾸기", lambda: self.hook(name, action, mark)))
        self.buttons.append(ui.button(bar, "그만두기", self.clear_plan))
        ui.keep_inside(self.app, self.root)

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
            self.show_list(f"더했어요: {name}. 세션을 찾고 있어요.")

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
            self.app.add_machine(vm["name"], vm["ssh"], vm.get("every"), vm.get("providers"))
        self.show_list(f"노드 {len(new)}개를 가져왔어요. 원본은 그대로 있어요." if new else "새로 가져올 노드가 없어요.")
