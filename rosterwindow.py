"""고양이 선택과 복원 UI. 선택 결과로 전송 경로를 만들지 않는다."""
import re
import tkinter as tk
from tkinter import messagebox, ttk
import time
from pathlib import Path
import uuid

import launches
import roster
import sessions
import ui


class Selection:
    def poll_launches(self):
        # 별도 상주 프로세스 없이 전용 폴더의 변경만 확인한다. 원격 조회는 등록 창에서 요청할 때만.
        try:
            mark = (Path.home()/launches.FOLDER).stat().st_mtime_ns
        except OSError:
            mark = 0
        if mark != getattr(self,"launch_mark",0) or time.monotonic() >= getattr(self,"next_requests",0):
            self.launch_mark = mark
            self.next_requests = time.monotonic()+60
            requests = launches.pending() if mark else {}
            label = f"+ 등록 ({len(requests)})" if requests else "+ 등록"
            if self.register_btn.cget("text") != label:
                self.register_btn.config(text=label)
            window = self.others.get("roster")
            if window and window.root.winfo_exists():
                watcher = self.watchers.get(window.node.get())
                if watcher and not watcher.address and window.launch.current()<0:
                    window.show_requests(requests)
        self.root.after(4000, self.poll_launches)

    def selected_key(self, s):
        return self.roster.key(self.watchers, s)

    def protected(self, s):
        project = self.project(s)
        pair = s.machine, s.key
        return (pair in self.receipts or pair in self.sending or pair in self.cancelling
                or s.key in self.trackers[s.machine].done or bool(project and project["pin"])
                or pair in self.marks or not self.book
                or (s.provider, s.talk) in getattr(self.watchers[s.machine], "pending", {}))

    def apply_choice(self, action, *args, **kwargs):
        try:
            action(*args, **kwargs)
        except OSError:
            messagebox.showerror("목록", "roster.json을 읽거나 저장할 수 없습니다. 설정 폴더를 확인하세요.", parent=self.root)
            return
        for watcher in self.watchers.values():
            if self.history.get():
                self.history_options(watcher)
        self.redraw()
        manager = self.others.get("roster")
        if manager and manager.root.winfo_exists():
            manager.refresh()
        return True

    def history_options(self, watcher):
        if "codex" in watcher.providers:
            watcher.providers["codex"].excluded = self.roster.excluded(watcher.address)
        watcher.history(self.history.get())

    def undo_choice(self):
        self.apply_choice(self.roster.revert)

    def hide_rows(self, rows, kind="hidden"):
        if not rows:
            return
        if any(s.machine not in self.watchers for s in rows):
            messagebox.showinfo("목록", "노드가 변경되었습니다. 목록을 갱신하세요.",parent=self.root)
            return
        if kind == "history" and not all(s.history for s in rows):
            return
        if any(not s.talk for s in rows):
            kind = "temporary"
        note = {"temporary": "다음에 도트냥을 켜면 다시 표시합니다.",
                "hidden": "직접 복원할 때까지 화면과 Codex 기록에서 숨깁니다.",
                "history": "Codex 기록에서만 숨깁니다. 실행 카드에는 영향이 없습니다."}[kind]
        if any(not s.talk for s in rows):
            note = "대화 ID가 불확실해 이번만 숨깁니다. "+note
        if any(s.state in sessions.WAIT or self.protected(s) for s in rows):
            note += "\n승인·예약·중요 알림이 가려질 수 있습니다. [목록 → 숨김]에서 복원하거나 원래 창을 확인하세요."
        if not messagebox.askokcancel(f"{len(rows)}개 숨기기", note+"\nAI는 계속 실행됩니다. 원본과 예약은 그대로 둡니다.",
                                      parent=self.root):
            return
        edits, temp = {}, self.roster.temporary.copy()
        for s in rows:
            key = self.selected_key(s)
            if kind == "temporary":
                temp.add(key)
            else:
                edits[key] = self.roster.entries.get(key, {}) | {kind:True, "label":self.called(s), "node":s.machine}
        if self.apply_choice(self.roster.change, edits, temporary=temp):
            for s in rows:
                window = self.windows.get((s.machine,s.key))
                if window:
                    window.close()

    def enroll(self, rows, label=""):
        if not rows:
            return
        if any(not s.talk or s.machine not in self.watchers for s in rows):
            messagebox.showinfo("등록", "대화 ID와 노드가 확인된 항목을 선택하세요.", parent=self.root)
            return
        keys = {self.selected_key(s):s for s in rows}
        if any(k in self.roster.temporary or any(self.roster.entries.get(k,{}).get(f) for f in ("history","hidden"))
               for k in keys) and not messagebox.askyesno("숨김 해제", "숨긴 항목을 복원하고 등록할까요?", parent=self.root):
            return
        edits = {k:dict(manual=True, label=label or self.called(s) or s.talk, node=s.machine,
                        keep=self.roster.entries.get(k,{}).get("keep",False)) for k,s in keys.items()}
        return self.apply_choice(self.roster.change, edits, temporary=self.roster.temporary.difference(keys))

    def manage(self, page="등록"):
        window = self.open_once("roster", lambda: Manager(self))
        window.page.set(page)
        window.select_page()
        return window

    def menu(self, event):
        s = next((self.seats[t] for t in self.canvas.gettags("current") if t in self.seats), None)
        if not s:
            return
        menu = tk.Menu(self.root, tearoff=False)
        menu.add_command(label="수동 목록에 등록", command=lambda: self.enroll([s]))
        menu.add_command(label="이번만 숨기기", command=lambda: self.hide_rows([s],"temporary"))
        menu.add_command(label="목록에서 제거", command=lambda: self.hide_rows([s]))
        if s.history:
            menu.add_command(label="기록에서만 숨기기", command=lambda: self.hide_rows([s],"history"))
        try:
            menu.tk_popup(event.x_root,event.y_root)
        finally:
            menu.destroy()


class Manager:
    def __init__(self, app):
        self.app = app
        self.root = root = ui.window(app, "고양이 목록 · Ctrl+L", 580)
        self.page = tk.StringVar(value="등록")
        line = ui.row(root)
        for p in ("등록","표시 중","Codex 기록","수동 목록","숨김"):
            ttk.Radiobutton(line,text=p,variable=self.page,value=p,command=self.select_page).pack(side="left",padx=4)
        self.note = ui.label(root, color=ui.FAINT, wrap=app.px(550))
        bar = ui.row(root)
        ui.label(bar,"검색",side="left")
        self.search = ui.field(bar)
        self.search.pack(side="left",fill="x",expand=True,padx=5)
        self.search.bind("<KeyRelease>",lambda _:self.refresh())
        ui.button(bar,"갱신",self.refresh,"right",8)
        ui.button(bar,"보이는 전체 선택",self.all,"right",8)
        frame = ui.row(root)
        self.tree = tree = ttk.Treeview(frame,columns=("node","ai","label","state","id"),show="headings",height=8)
        for k,h,width in zip(tree["columns"], ("노드","AI","이름","상태 · 범위","대화 ID"), (86,65,132,133,133)):
            tree.heading(k,text=h)
            tree.column(k,width=app.px(width),minwidth=35)
        scroll = ttk.Scrollbar(frame, command=tree.yview)
        scroll.pack(side="right",fill="y")
        tree.config(yscrollcommand=scroll.set)
        tree.pack(fill="both",expand=True)
        tree.bind("<<TreeviewSelect>>",self.count)
        tree.bind("<Control-a>",self.all)
        tree.bind("<Delete>",self.delete)
        tree.bind("<Return>",self.open)
        self.count_label = ui.label(root, size=8, wrap=app.px(550))
        self.bar = ui.row(root)
        self.direct = ui.row(root)
        self.node = ttk.Combobox(self.direct, state="readonly", width=10)
        self.ai = ttk.Combobox(self.direct, values=("codex","claude"),state="readonly",width=7)
        self.ai.current(0)
        self.uid = ui.field(self.direct, width=28)
        for w in self.node, self.ai, self.uid:
            w.pack(side="left", padx=2)
        ui.button(self.direct,"ID로 등록",self.connect,"right",8)
        self.signal = ui.row(root)
        self.requests = {}
        self.launch = ttk.Combobox(self.signal,state="readonly",width=42)
        self.launch.pack(side="left",fill="x",expand=True)
        ui.button(self.signal,"시작 요청 읽기",self.read_requests,"right",8)
        ui.button(self.signal,"선택 연결",self.link,"right",8)
        self.bottom = ui.row(root)
        self.node.bind("<<ComboboxSelected>>",lambda _:self.show_requests({}))
        self.show_requests(launches.pending())
        ui.button(self.bottom,"되돌리기",app.undo_choice)
        ui.button(self.bottom,"설정",app.preferences)
        ui.button(self.bottom,"닫기",root.destroy,"right")
        root.bind("<Escape>",lambda _:root.destroy())
        root.bind("<F5>",lambda _:self.refresh())
        self.items = {}
        tree.focus_set()

    def count(self, event=None):
        chosen = self.tree.selection()
        text = self.tree.item(chosen[0],"values")[-1] if len(chosen)==1 else ""
        self.count_label.config(text=f"{self.page.get()}  {len(self.items)}개 중 {len(chosen)}개 선택    {text}")

    def all(self, event=None):
        self.tree.selection_set(self.tree.get_children())
        return "break"

    def picked(self):
        return [self.items[i] for i in self.tree.selection() if i in self.items]

    def open(self, event=None):
        if self.page.get() in ("표시 중","등록","Codex 기록") and len(self.picked())==1:
            s = self.picked()[0]
            if s.block != "manual":
                self.app.open(s)

    def delete(self, event=None):
        if self.page.get() in ("표시 중","Codex 기록"):
            self.app.hide_rows(self.picked(), "history" if self.page.get()=="Codex 기록" else "hidden")

    def read_requests(self):
        name = self.node.get()
        watcher = self.app.watchers.get(name)
        if not watcher or watcher.address and not watcher.node:
            self.show_requests({})
            return
        def finish(result):
            if (self.root.winfo_exists() and name == self.node.get()
                    and self.app.watchers.get(name) is watcher):
                self.show_requests(result)
        def read():
            try:
                requests = launches.pending(watcher.node)
            except Exception:
                requests = None
            self.app.calls.put(lambda:finish(requests))
        self.show_requests({})
        if self.app.background(read):
            self.launch.set("조회 중…")

    def show_requests(self, requests):
        self.requests = sorted((requests or {}).items(), key=lambda pair:pair[1][-1],reverse=True)
        self.launch.config(values=[f"{time.strftime('%H:%M:%S',time.localtime(at))} · {ai} · {name or '시작 요청'} · "
                                   f"{uid[:8] or '후보 선택'} · {key[:6]}"
                                   for key,(ai,name,uid,at) in self.requests])
        if self.requests:
            self.launch.current(0)
        else:
            self.launch.set("시작 요청 없음 · 노드 선택 후 읽기" if requests is not None else "조회 실패 · SSH 확인")

    def link(self):
        index = self.launch.current()
        if index < 0:
            return
        key,(engine,label,uid,at) = self.requests[index]
        name = self.node.get()
        selected = self.picked()
        if uid and not selected and name in self.app.watchers and engine in self.app.watchers[name].engines:
            selected = [sessions.Session(name,"manual:"+uid,"unknown",talk=uid,provider=engine,capabilities=())]
        if (len(selected)!=1 or selected[0].machine!=name or selected[0].provider!=engine
                or uid and selected[0].talk!=uid or time.time()-at>86400):
            messagebox.showinfo("연결", "같은 노드와 AI의 대화 한 개를 확인해 선택하세요.",parent=self.root)
            return
        if messagebox.askyesno("선택한 대화 연결",f"{label or engine} → {name} · {selected[0].talk}\n"
                               "이 대화를 수동 목록에 등록할까요?",parent=self.root):
            if self.app.enroll(selected,label):
                self.page.set("수동 목록")
                self.refresh()

    def connect(self):
        uid, name, engine = self.uid.get().strip(), self.node.get(), self.ai.get()
        if engine == "codex":
            try:
                uid = str(uuid.UUID(uid))
            except ValueError:
                uid = ""
        if (name not in self.app.watchers or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}",uid)
                or engine not in self.app.watchers[name].engines):
            messagebox.showinfo("등록", "노드의 AI 설정과 대화 ID를 확인하세요.",parent=self.root)
            return
        s = sessions.Session(name, "manual:"+uid, "unknown", talk=uid, provider=engine, capabilities=())
        if self.app.enroll([s], uid):
            self.uid.delete(0,"end")
            self.page.set("수동 목록")
            self.refresh()

    def restore(self):
        r = self.app.roster
        keys = self.picked()
        if any(k in r.automatic for k in keys):
            edits = {k:r.entries.get(k,{}) | dict(keep=True) for k in keys if k in r.automatic}
            if not self.app.apply_choice(r.change,edits,remember=False):
                return
        self.app.apply_choice(r.restore,keys)

    def protect(self):
        r = self.app.roster
        edits = {}
        for s in self.picked():
            if not s.talk:
                continue
            key = self.app.selected_key(s)
            row = r.entries.get(key,{}).copy()
            if row.pop("keep",False):
                edits[key] = row or None
            else:
                edits[key] = row | dict(keep=True)
        if edits:
            self.app.apply_choice(r.change,edits)

    def forget(self):
        r = self.app.roster
        edits = {}
        for k in self.picked():
            row = r.entries[k].copy()
            row.pop("manual",None)
            edits[k] = row if row.get("hidden") or row.get("history") else None
        self.app.apply_choice(r.change, edits)

    def select_page(self):
        if self.page.get() == "Codex 기록" and not self.app.history.get():
            self.app.history.set(True)
            self.app.toggle_history()
        self.refresh()

    def refresh(self):
        if not self.root.winfo_exists():
            return
        a, page = self.app, self.page.get()
        r = a.roster
        for w in self.bar.winfo_children():
            w.destroy()
        self.direct.pack_forget()
        self.signal.pack_forget()
        self.tree.delete(*self.tree.get_children())
        self.items.clear()
        query = self.search.get().strip().casefold()

        def insert(item, values):
            if query in " ".join(values).casefold():
                self.items[self.tree.insert("", "end",values=values)] = item

        def button(label, action):
            ui.button(self.bar,label,action,size=8)

        if page in ("숨김","수동 목록"):
            keys = r.entries.keys() | r.temporary | r.automatic
            cats = {a.selected_key(s):s for s in a.cats()}
            for k in sorted(keys):
                v, s = r.entries.get(k,{}), cats.get(k)
                kind = ("이번만" if k in r.temporary else "목록·기록" if v.get("hidden") else
                        "기록만" if v.get("history") else "자동" if k in r.automatic else "")
                if page == "수동 목록":
                    if not v.get("manual"):
                        continue
                    kind = kind or (roster.description(s)[0] if s and not s.history else "연결 대기")
                if kind:
                    insert(k,(s.machine if s else v.get("node","-"), k[1], v.get("label") or (a.called(s) if s else ""),
                              kind, k[2]))
            if page == "숨김":
                button("선택 복원", self.restore)
                note = "자동 숨김을 복원하면 보호됩니다. 수동 모드에서는 등록한 항목만 보입니다."
            else:
                button("수동 등록 해제",self.forget)
                note = "등록만으로 AI가 실행되지 않습니다. 연결 대기라면 등록 탭에서 실제 후보를 확인하세요."
        else:
            rows = list(a.seats.values())
            if page == "등록":
                rows = a.cats()
                self.node.config(values=list(a.watchers))
                if self.node.get() not in a.watchers:
                    self.node.current(0)
                self.direct.pack(fill="x",before=self.bottom,pady=4)
                self.signal.pack(fill="x",before=self.bottom,pady=4)
                note = "후보를 선택하거나 ID로 등록하세요. nyang 시작 요청은 노드 선택 후 읽고 후보 한 개와 연결하세요."
                button("현재 표시 모두 등록",lambda:a.enroll([s for s in a.seats.values() if not s.history and s.talk]))
            elif page == "Codex 기록":
                rows = [s for s in rows if s.history and a.history.get()]
                note = ("기록만 정리합니다. 실행 카드·원본·초안은 유지됩니다. 조회 후 갱신하세요."
                        if a.history.get() else "기록을 껐습니다. 다시 보려면 Codex 기록을 선택하세요.")
                button("선택 기록만 숨기기",self.delete)
                button("다음 기록",lambda:self.page_by(1))
                button("처음",lambda:self.page_by(0))
            else:
                note = "Delete로 목록에서 제거합니다. AI는 계속 실행됩니다. Enter로 상세 화면을 엽니다."
                button("목록에서 제거",self.delete)
                button("★ 자동 숨김 보호 전환",self.protect)
                button("이번만 숨기기",lambda:a.hide_rows(self.picked(),"temporary"))
            button("선택 등록",lambda:a.enroll(self.picked()))
            for s in rows:
                star = "★ " if r.entries.get(a.selected_key(s),{}).get("keep") else ""
                insert(s,(s.machine,s.engine,star+a.called(s),roster.description(s)[0],s.talk))
        self.note.config(text=r.options["mode"]+" 모드 · "+note)
        self.count()
        ui.keep_inside(a,self.root)

    def page_by(self, step):
        for watcher in self.app.watchers.values():
            provider = watcher.providers.get("codex")
            if provider:
                provider.history_page = provider.history_page+1 if step else 0
                provider.next_history = 0
                watcher.wakes["codex"].set()
        self.note.config(text="조회 중입니다. 잠시 뒤 갱신(F5)을 누르세요.")
