"""작업 서랍. 사용자가 고른 작업과 자동 관측을 다른 줄에 둔다."""
import sqlite3
import time
import tkinter as tk
from tkinter import ttk, messagebox
from types import SimpleNamespace

import evidence
import sessions
import ui
from journal import STATES, node_key, DELIVERY
from providers import resume_command
from ui import FONT, FAINT, PAPER, ACCENT, INK, label, button, row


def date(when):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(when))


def entry(r, name, value="", width=15):
    label(r, name, 9, FAINT, side="left", padx=(4, 5))
    box = ui.field(r, value, width)
    box.pack(side="left", fill="x", expand=True, ipady=3)
    return box


def combo(r, choices, value="", width=7):
    box = ttk.Combobox(r, values=choices, width=width, font=(FONT, 9), state="readonly")
    box.set(value or choices[0])
    box.pack(side="left", padx=4)
    return box


def area(parent, title, value, height=3):
    label(parent, title, color=FAINT, pady=(7,2))
    box = tk.Text(parent, font=(FONT, 10), undo=True, width=20, height=height, wrap="word", padx=6, pady=5)
    box.insert("1.0", value)
    box.pack(fill="both", expand=True)
    return box


def size(app, root, w, h):
    l, t, r, b = app.work_area()
    width, height = min(app.px(w), r-l-24), min(app.px(h), b-t-app.px(50))
    x = max(l, min(app.root.winfo_x()-width-16, r-width-16))
    y = max(t, min(app.root.winfo_y(), b-height-app.px(46)))
    root.geometry(f"{width}x{height}+{x}+{y}")


class Archive:
    def __init__(self, app):
        self.app, self.db = app, app.book
        self.root = ui.window(app, "작업 보관함", 720)
        size(app, self.root, 760, 490)
        top = row(self.root)
        label(top, "작업 보관함", 14, INK, True, side="left")
        self.summary = label(top, "", 9, ACCENT, side="right")
        r = row(self.root)
        self.query = entry(r, "검색", width=24)
        self.day = entry(r, "날짜", width=11)
        for box in self.query, self.day:
            box.bind("<Return>", lambda _: self.load())
        button(r, "오늘", self.today)
        button(r, "검색", self.load)
        r = row(self.root)
        self.stage = combo(r, ("모든 상태", *STATES), width=10)
        machines = [a[0] for a in self.db.db.execute("SELECT DISTINCT machine FROM tasks ORDER BY machine")]
        self.machine = combo(r, ["모든 컴퓨터", *machines], width=16)
        self.engine = combo(r, ["모든 AI","codex","claude"], width=9)
        for box in self.stage, self.machine, self.engine:
            box.bind("<<ComboboxSelected>>", lambda _: self.load())
        label(r, "마지막 변경일 기준  YYYY-MM-DD", 8, FAINT, side="right")
        bottom = row(self.root, side="bottom")
        button(bottom, "기록 열기", self.open)
        button(bottom, "실행 창 찾기", self.find)
        self.next = button(bottom, "다음", lambda: self.load(self.offset+100), "right")
        self.prev = button(bottom, "이전", lambda: self.load(self.offset-100), "right")
        self.page = label(bottom, side="right")
        cols = ("변경일", "제품", "작업", "컴퓨터", "AI", "관리 상태")
        self.table = ttk.Treeview(self.root, columns=cols, show="headings", selectmode="browse")
        for col, width in zip(cols, (105,128,170,100,70,76)):
            self.table.heading(col, text=col)
            self.table.column(col, width=app.px(width), anchor="w", minwidth=36)
        scroll = ttk.Scrollbar(self.root, command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.table.pack(fill="both", expand=True, pady=5)
        self.table.bind("<Double-1>", self.open)
        self.table.bind("<Return>", self.open)
        self.load()

    def today(self):
        self.day.delete(0, "end")
        self.day.insert(0, date(time.time())[:10])
        self.load()

    def load(self, offset=0):
        self.offset = max(0, offset)
        selected = [box.get() if box.current()>0 else "" for box in (self.stage,self.machine,self.engine)]
        rows = self.db.search(self.query.get(), selected[0], self.day.get().strip(), *selected[1:], self.offset)
        self.table.delete(*self.table.get_children())
        for a in rows[:100]:
            project = a["link"] or a["project"] or a["cwd"].replace("\\","/").split("/")[-1]
            self.table.insert("", "end", iid=str(a["id"]), values=(date(a["updated"])[2:], project,
                              a["title"], a["machine"], a["engine"], a["stage"]))
        self.page.config(text=f"{1+self.offset//100} 쪽")
        self.prev.config(state="normal" if self.offset else "disabled")
        self.next.config(state="normal" if len(rows)>100 else "disabled")
        if rows:
            self.table.selection_set(str(rows[0]["id"]))
        counts = dict(self.db.db.execute("""SELECT stage,count(*) FROM tasks
                      WHERE date(updated,'unixepoch','localtime')=date('now','localtime') GROUP BY stage"""))
        self.summary.config(text="오늘 변경   "+"   ·   ".join(f"{k} {counts.get(k,0)}" for k in STATES)
                            if rows else "검색 결과가 없어요. 고양이의 [작업 기록]에서 저장하세요.")

    def open(self, event=None):
        if self.table.selection():
            self.app.edit_task(task=int(self.table.selection()[0]))

    def find(self):
        if self.table.selection():
            a = self.db.get(self.table.selection()[0])
            cats = [s for s in self.app.cats() if not s.history and self.app.identity(s) ==
                    (a["node"], a["engine"], a["talk"], a["cwd"])]
            if len(cats) == 1:
                self.app.open(cats[0])
            else:
                self.summary.config(text="대상 미확인 · 기록에서 ID와 재개 안내를 확인하세요.")


class Editor:
    def __init__(self, app, s=None, task=None, draft=None):
        self.app, self.db, self.task = app, app.book, task
        self.db.expire()
        data = dict(self.db.get(task)) if task else {}
        if task:
            self.key = tuple(data[k] for k in ("node","engine","talk","cwd"))
            self.machine = data["machine"]
        else:
            self.key = app.identity(s)
            self.machine = s.machine
        node, engine, talk, cwd = self.key
        p = self.db.projects.get((node, cwd)) or {}
        self.root = ui.window(app, "작업 기록", 560)
        size(app, self.root, 580, 570)
        top = row(self.root)
        label(top, "작업 기록" if task else "새 작업", 14, INK, True, side="left")
        button(top, "재개 안내", self.resume, "right")
        label(top, f"{self.machine}   /   {engine}  ", 10, ACCENT, side="right")
        for value in (cwd, talk):
            field = ui.field(self.root, value)
            field.configure(state="readonly", readonlybackground=PAPER, fg=FAINT, relief="flat")
            field.pack(fill="x")
        r = row(self.root)
        self.stage = combo(r, STATES, data.get("stage"))
        self.title = entry(r, "작업", data.get("title", ""))
        bottom = row(self.root, side="bottom")
        button(bottom, "저장", self.save).configure(bg=ACCENT, fg=PAPER)
        button(bottom, "닫기", self.root.destroy)
        if task:
            button(bottom, "삭제", self.delete, "right")
            button(bottom, "새 작업", self.new, "right")
        self.note = label(self.root, "선택한 기록만 이 PC에 저장해요. 대화는 저장하지 않아요.",
                          8, FAINT, side="bottom", wrap=app.px(510))
        tabs = ttk.Notebook(self.root)
        tabs.pack(fill="both", expand=True, pady=5)
        pages = []
        for name in ("기록", "다음 지시", "시간순 보기", "검증 · Git"):
            page = tk.Frame(tabs, bg=PAPER, padx=6, pady=4)
            tabs.add(page, text=name)
            pages.append(page)
        main, drafts, history, git = pages
        r = row(main)
        self.project = entry(r, "제품", p["title"] if p else "", 10)
        self.link = entry(r, "연결명", p["link"] if p else "", 10)
        self.pin = combo(r, ["고정 안 함", *[f"★ {i}" for i in range(1,10)]], width=9)
        self.pin.current(p["pin"] if p else 0)
        label(main, "같은 연결명으로 여러 PC의 제품을 묶어 검색해요. 별은 앞에 놓을 순서예요.", 8, FAINT)
        self.memo = area(main, "메모 · 끝낸 일", data.get("memo",""))
        self.issues = area(main, "남은 문제", data.get("issues",""))
        self.evidence = area(git, "직접 적은 검증 결과 · AI 보고는 출처를 표시하세요", data.get("evidence",""))
        r = row(git)
        if node == node_key(None):
            button(r, "로컬 Git 조회", self.probe)
            button(r, "GitHub 조회", lambda: self.probe(True))
        else:
            label(r, "SSH 폴더는 이 PC에서 조회하지 않아요.", color=FAINT)
        self.git = label(git, data.get("git") or "저장한 작업에서 조회하면 조회 시각과 함께 기록해요.",
                         9, ACCENT, wrap=app.px(500))
        r = row(drafts)
        self.days = combo(r, ["저장 안 함", "1일", "7일", "30일", "90일"], width=11)
        if data.get("expires"):
            self.days.configure(values=["저장 안 함", "1일", "7일", "30일", "90일", "기존 만료일"])
            self.days.set("기존 만료일")
        button(r, "복사", self.copy)
        button(r, "비우기", lambda: self.draft.delete("1.0","end"))
        label(drafts, "기간을 고르면 평문으로 저장해요. 비운 뒤 저장하면 삭제돼요. 자동 전송은 없어요.", 8, FAINT)
        text = data.get("draft", "")
        if draft is not None:
            if not text or text == draft:
                text = draft
                tabs.select(drafts)
            else:
                self.note.config(text="기존 저장본을 열었어요. 새 초안은 답 창에 남아 있어요.")
        expiry = "  ·  "+date(data["expires"])+"까지" if data.get("expires") else ""
        self.draft = area(drafts, "다음 지시"+expiry, text)
        if task:
            start, end = data["created"], data["finished"]
            delta = max(0, (end or int(time.time()))-start)
            label(history, f"기록 시작 {date(start)}    완료 {date(end) if end else '—'}    {delta//3600}시간 {delta//60%60}분",
                  color=ACCENT)
            logs = self.db.db.execute("SELECT * FROM events WHERE task=? ORDER BY rowid DESC LIMIT 200", (task,))
            text = "\n".join(f"{date(a['at'])}   {a['source']}   {a['label']}" for a in logs)
            area(history, "최근 200건 · 사용자 작업 기준 경과 시간", text).configure(state="disabled")
        else:
            label(history, "저장한 뒤부터 상태가 바뀔 때 기록해요.")
        receipt = self.db.db.execute("""SELECT status FROM delivery WHERE node=? AND engine=? AND talk=?
                                      ORDER BY rowid DESC LIMIT 1""", self.key[:3]).fetchone()
        if receipt:
            label(drafts, "이 대화의 최근 전달   "+DELIVERY[receipt[0]], color=ACCENT)

    def new(self):
        _, engine, talk, cwd = self.key
        s = SimpleNamespace(machine=self.machine, provider=engine, talk=talk, cwd=cwd)
        if self.machine in self.app.watchers and self.app.identity(s) == self.key:
            self.app.edit_task(s, new=True)
        else:
            self.note.config(text="원래 노드에서 해당 대화를 열고 새 작업을 만드세요.")

    def save(self):
        def content(box):
            return box.get("1.0","end-1c")
        try:
            days = (0,1,7,30,90,90)[self.days.current()]
            if self.days.current() == 5:
                current = self.db.get(self.task)
                if content(self.draft) and (not current or not current["expires"] or current["draft"] != content(self.draft)):
                    self.note.config(text="초안을 수정했거나 기한이 지났어요. 보관 기간을 다시 선택하세요.")
                    return
            self.task = self.db.save(self.key, self.machine, task=self.task, stage=self.stage.get(),
                    title=self.title.get().strip() or "이름 없는 작업", project=self.project.get().strip(),
                    link=self.link.get().strip(), pin=self.pin.current(), memo=content(self.memo),
                    issues=content(self.issues), evidence=content(self.evidence), draft=content(self.draft), days=days)
        except (ValueError, sqlite3.Error):
            self.note.config(text="기록을 저장하지 못했어요. 대상과 저장 공간을 확인하세요.")
            return
        match = next((s for s in self.app.cats() if self.app.identity(s)==self.key), None)
        if match:
            self.db.observe(self.key, "기록 전용" if match.history else sessions.LABEL[match.state])
        self.finish()

    def finish(self):
        self.root.destroy()
        self.app.redraw()
        archive = self.app.others.get("archive")
        if archive and archive.root.winfo_exists():
            archive.load()

    def delete(self):
        if messagebox.askyesno("기록 삭제", "메모·초안·시간 기록을 삭제할까요? 전송 잠금은 유지돼요.", parent=self.root):
            self.db.delete(self.task)
            self.finish()

    def copy(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.draft.get("1.0","end-1c"))
        self.note.config(text="초안을 복사했어요. 붙여 넣기 전에 대상 ID를 확인하세요.")

    def resume(self):
        cmd = resume_command(SimpleNamespace(provider=self.key[1], talk=self.key[2]))
        if cmd:
            self.root.clipboard_clear()
            self.root.clipboard_append(cmd)
            self.note.config(text=f"{cmd} 복사됨 · 원래 CLI가 닫힌 뒤 같은 컴퓨터와 경로에서만 실행하세요.")

    def probe(self, online=False):
        if not self.task:
            self.note.config(text="먼저 작업을 저장한 뒤 조회하세요.")
            return
        if online and not messagebox.askyesno("GitHub 조회", "origin의 GitHub 저장소와 브랜치를 gh로 조회할까요?",
                                              parent=self.root):
            return
        self.git.config(text="조회 중…")

        def show(report):
            if self.root.winfo_exists():
                self.git.config(text=report or "조회 실패 · Git과 gh, 폴더, 권한을 확인하세요.")
                if report and self.db.get(self.task):
                    self.db.git(self.task, report)

        def work():
            try:
                report = date(time.time())+"  "+evidence.inspect(self.key[3], online)
            except Exception:
                report = ""
            self.app.calls.put(lambda: show(report))
        if not self.app.background(work):
            show("")
