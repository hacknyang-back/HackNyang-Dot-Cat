"""고양이를 누르면 열리는 창: 마지막 답을 읽고, 복사하고, 다음 글을 넣는다. 세션마다 하나씩 따로 열린다."""
import ctypes
import re
import time
import tkinter as tk
import unicodedata
from tkinter import font

import answers
import realwindow
from providers import resume_command
import sender
import sessions
import roster
from ui import CARD, SOFT, ACCENT, ALERT, CODE_FONT, FAINT, FONT, INK, PAPER

RETRIES = 5  # 새 답이 아직 기록에 안 적혔으면 1초마다 이만큼 다시 읽는다


class CatWindow:
    def __init__(self, app, s):
        self.app, self.id, self.node = app, (s.machine, s.key), app.watchers[s.machine].node
        self.answers, self.shown, self.tries = [], 0, 0  # 읽은 답들, 지금 보이는 번호, 다시 읽은 횟수
        self.reading = self.stale = False                # 읽는 중인가, 읽은 뒤에 세션이 더 일했는가
        self.talk, self.missed = "", False               # 읽은 대화의 번호, 못 본 사이에 새 답이 있었을 수 있는지
        self.worked, self.old = 0, ""                    # 읽을 때의 "일한 횟수", 보이는 답이 새것이 아니면 그 까닭
        self.root = tk.Toplevel(app.root, bg=PAPER, padx=8, pady=6)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

        self.provider = app.watchers[s.machine].providers[s.provider]
        self.title = self.label(size=9, bold=True)
        details = self.row()
        self.button(details, "ID 복사", lambda: self.copy(s.talk), "right")
        self.button(details, "재개 안내", self.guide, "right")
        self.cancel = self.button(details, "예약 취소" if s.provider == "codex" else "입력 확인",
                                  lambda: app.cancel_queue(self), "right")
        self.cancel.pack_forget()
        self.unlock = self.button(details, "대조 후 해제", lambda: app.cancel_queue(self, release=True), "right")
        self.unlock.pack_forget()
        self.path = tk.Entry(details, font=(FONT, 8), relief="flat", readonlybackground=PAPER, fg=FAINT)
        self.path.insert(0, s.cwd)
        self.path.config(state="readonly")
        self.path.pack(side="left", expand=True, fill="x")
        self.origin = s
        choices = self.row()
        self.button(choices, "수동 등록", lambda:app.enroll([s]))
        self.button(choices, "이번만 숨기기", lambda:app.hide_rows([s],"temporary"))
        self.button(choices, "목록에서 제거", lambda:app.hide_rows([s]), "right")
        self.root.bind("<Control-Delete>", lambda _:app.hide_rows([s]))
        records = self.row()
        self.task_button = self.button(records, "작업 기록", self.edit)
        self.task_button.config(bg=ACCENT, fg=PAPER)
        self.button(records, "초안 보관", lambda: self.edit(True))
        self.button(records, "지시 복사", lambda: self.copy(self.text.get("1.0","end-1c")))
        self.button(records, "보관함", app.archive, "right")
        self.asking = self.label()                       # 무엇을 묻는지. 기다릴 때만 보인다
        bar = self.row()
        self.when = tk.Label(bar, bg=PAPER, fg=FAINT, font=(FONT, 8), anchor="w", justify="left")
        self.when.pack(side="left")
        self.all_button = self.button(bar, "전체 복사", self.copy_all, "right")
        self.load_button = self.button(bar, "다시 읽기", self.load, "right")
        self.next_button = self.button(bar, "▶", lambda: self.turn_page(1), "right")
        self.back_button = self.button(bar, "◀ 앞의 답", lambda: self.turn_page(-1), "right")

        bottom = self.row(side="bottom")
        self.send_button = self.button(bottom, "보내기 (Ctrl+Enter)", self.send)
        if s.provider == "claude":
            self.button(bottom, "진짜 창 열기", self.open_real)
        else:
            self.button(bottom, "대화 찾기", self.open_real)
        self.button(bottom, "꾸미기", lambda: self.app.dress(s), "right")
        self.note = self.label(side="bottom")
        self.text = tk.Text(self.root, height=6, width=10, font=(FONT, 10), wrap="word", undo=True)
        self.text.pack(side="bottom", fill="x", pady=4)
        if app.draft_origins.get(self.id, (s.cwd,s.talk)) == (s.cwd,s.talk):
            self.text.insert("1.0", app.drafts.get(self.id, ""))
        self.text.bind("<Control-Return>", lambda _: self.send() or "break")
        self.text.bind("<Control-Key>", self.keep_hangul)

        frame = tk.Frame(self.root)
        frame.pack(fill="both", expand=True)
        self.view = AnswerView(frame, self.copy, app.unit)
        self.root.bind("<Configure>", self.rewrap)
        self.place()
        self.load()
        self.refresh()

    # ---- 화면 조각 ----

    def label(self, size=9, bold=False, bg=PAPER, side="top"):
        made = tk.Label(self.root, bg=bg, fg=INK, font=(FONT, size, "bold" if bold else "normal"), anchor="w",
                        justify="left")
        made.pack(fill="x", side=side)
        return made

    def row(self, side="top"):
        made = tk.Frame(self.root, bg=PAPER)
        made.pack(fill="x", side=side, pady=3)
        return made

    @staticmethod
    def button(row, text, command, side="left"):
        made = tk.Button(row, text=text, command=command, font=(FONT, 9))
        made.pack(side=side, padx=2)
        return made

    def place(self):
        """냥이 창의 왼쪽에, 이미 열린 창들과 나란히 놓는다."""
        px, main = self.app.px, self.app.root
        width, height = px(470), px(600)
        left, top, right, bottom = self.app.work_area()
        width, height = min(width, right-left-20), min(height, bottom-top-px(44))
        x = main.winfo_x() - (width + px(12)) * (len(self.app.windows) + 1)
        x = max(left, min(x, right - width)) + (px(24) * len(self.app.windows) if x < left else 0)
        y = max(top, min(main.winfo_y(), bottom - height - px(40)))
        self.root.geometry(f"{width}x{height}+{x}+{y}")
        self.root.minsize(px(330), px(330))

    def rewrap(self, event):
        if event.widget is self.root:
            for made in self.title, self.asking, self.note:
                made.config(wraplength=event.width - self.app.px(24))
            self.when.config(wraplength=max(self.app.px(110), event.width - self.app.px(290)))

    def keep_hangul(self, event):
        """Ctrl을 누르면 조합 중이던 글자가 "Ctrl+글"로 들어오고 tkinter는 그것을 버린다. 받아서 넣는다."""
        if event.char and ord(event.char[0]) > 127:
            self.text.insert("insert", event.char)
            return "break"

    # ---- 상태 (0.6초마다 불린다) ----

    def edit(self, with_draft=False):
        finish_hangul(self.text)
        s = self.origin
        self.app.edit_task(s, draft=self.text.get("1.0","end-1c") if with_draft else None)

    def session(self):
        return self.app.trackers[self.id[0]].cats.get(self.id[1])

    def refresh(self):
        s = self.session()
        if s:
            self.root.title(f"{s.machine} · {s.engine} · {self.app.called(s)}")
            if self.path.get() != s.cwd:
                self.path.config(state="normal")
                self.path.delete(0, "end")
                self.path.insert(0, s.cwd)
                self.path.config(state="readonly")
        state = roster.evidence(s) if s else "현재 목록에 없어요 · 실행 여부 확인 불가"
        if s and self.app.book:
            match = self.app.book.watched.get(self.app.identity(s))
            self.task_button.config(text=f"작업 기록 #{match[0]}" if match else "작업 기록")
        self.title.config(text=(f"{s.machine} · {s.engine} · {self.app.called(s)} — {state}\n{s.talk}" if s else state))
        why, busy = sender.why_not(s), self.app.is_sending(self.id)
        receipt = self.app.receipts.get(self.id, ("",))[0]
        self.send_button.config(state="disabled" if why or busy or receipt else "normal",
                                text="보내기 (지금 일 끝나면 시작)" if s and s.provider == "codex" and s.state == "busy"
                                else "보내기 (Ctrl+Enter)")
        if receipt == "queued" and receipt != getattr(self, "receipt", None):
            self.note.config(text="대기열 등록 완료 · 실제 시작은 아직 확인하지 못했어요.")
        elif receipt == "uncertain" and receipt != getattr(self, "receipt", None):
            self.note.config(text="등록 여부 미확인 · 자동 재전송하지 않아요. 원래 CLI에서 확인하세요.")
        if receipt != getattr(self, "receipt", None):
            if receipt in ("queued", "uncertain"):
                self.cancel.pack(side="right", before=self.path)
                if self.origin.provider == "codex":
                    self.unlock.pack(side="right", before=self.path)
            else:
                self.cancel.pack_forget()
                self.unlock.pack_forget()
        self.receipt = receipt
        if why and not busy and self.note["text"] in ("", *map(self.explain, sender.WHY_NOT)):
            self.note.config(text=self.explain(why))
        elif not why and self.note["text"] in map(self.explain, sender.WHY_NOT) and not self.app.failed(self.id):
            self.note.config(text="")
        if s is None or s.state not in sessions.WAIT:
            self.ask("")  # 물음이 끝났다. 남겨 두면 다음 물음과 헷갈린다
        if s and not self.reading:
            if s.state in ("busy", *sessions.WAIT) or self.count() != self.worked:
                self.stale = True   # 읽은 뒤에 더 일했다. 보이는 답은 이제 앞의 답이다
            elif (s.state in ("lost", "unknown") and not s.history) or s.talk != self.talk:
                self.missed = True  # 안 보이는 동안 일했는지 알 수 없다. 다시 보여도 다시 읽기 전에는 믿지 않는다
            self.head()

    @staticmethod
    def explain(why):
        short, how = sender.WHY_NOT[why]
        return f"글을 넣을 수 없어요 — {short}. {how}"

    def count(self):
        return self.app.trackers[self.id[0]].worked[self.id[1]]

    # ---- 읽기 ----

    def load(self, again=False):
        """마지막 답을 가져온다. 누를 때만 부른다."""
        s = self.session()
        if self.reading or s is None:
            return
        self.tries = self.tries + 1 if again else 0
        self.reading, self.worked, self.stale = True, self.count(), False
        self.talk, self.missed = s.talk, False
        self.load_button.config(state="disabled")
        self.when.config(text="읽는 중…", bg=PAPER)
        if not self.app.background(self.fetch, s):
            self.reading = False
            self.load_button.config(state="normal")
            self.when.config(text="다른 요청이 많아요. 잠시 후 다시 읽으세요.")

    def fetch(self, s):
        """일꾼 스레드. 결과는 화면 스레드로 넘긴다."""
        try:
            found, problem = self.provider.read(s), ""
        except answers.Unreadable as error:
            found, problem = None, str(error)
        except (sessions.ProbeError, TimeoutError, OSError):
            found, problem = None, "그 컴퓨터에 닿지 않아요"
        except Exception as error:  # 여기서 스레드가 죽으면 창이 "읽는 중…"에 영영 멈춘다
            found, problem = None, f"모르는 오류가 났어요 ({type(error).__name__})"
        self.app.calls.put(lambda: self.loaded(found, problem))

    def loaded(self, found, problem):
        if self.app.windows.get(self.id) is not self:
            return
        self.reading = False
        self.load_button.config(state="normal")
        s = self.session()
        self.old = ""
        if found is None:
            self.answers = []
            self.shown = -1
            self.show_page()
            self.ask("")
            self.old = f"읽지 못했어요 — {problem}"
        else:
            late = time.time() - found.now  # 그 컴퓨터와 이 PC의 시계 차이
            self.answers = [(text, when + late if when else None) for text, when in found.answers]
            began = self.app.trackers[self.id[0]].began.get(self.id[1], 0)
            resting = s and s.state in ("idle", "done", "stopped", "failed")
            if not self.answers:
                if s and s.state == "idle" and not found.unanswered and not s.latest and not sender.why_not(s):
                    self.old = "아직 답이 없어요. 첫 글을 보내 보세요"
                else:
                    self.old = "아직 끝난 답이 없어요"
            elif s and s.state in sessions.WAIT and found.unanswered:
                self.old = "아래는 앞의 답이에요. 지금 일의 답은 아직 없어요"
            elif resting and found.unanswered:
                self.old = "마지막에 넣은 글에는 답이 없어요 (멈췄거나 아직 안 적혔어요). 아래는 앞의 답이에요"
            elif resting and self.answers[-1][1] and self.answers[-1][1] < began:
                self.old = "새 답이 아직 기록에 없어요. 아래는 앞의 답이에요"
            self.shown = len(self.answers) - 1
            self.show_page()
            waiting = s and s.state in sessions.WAIT
            self.ask(f"묻고 있어요 ({time.strftime('%H:%M:%S')}에 읽음) — {found.question or '무엇인지는 읽지 못했어요.'}\n"
                     "응답과 승인은 원래 CLI에서 해 주세요." if waiting else "")
        if self.old and s and s.provider == "claude" and (self.tries or s.state == "done") and self.tries < RETRIES:
            self.root.after(1000, lambda: self.load(again=True))
        self.stale = bool(s) and self.count() != self.worked
        self.head()
        self.app.seen(self.id)

    def ask(self, text):
        self.asking.config(text=text, bg=ALERT if text else PAPER)

    def head(self):
        """지금 보이는 답이 언제 것이고, 새것인지."""
        s = self.session()
        busy, waiting = s and s.state == "busy", s and s.state in sessions.WAIT
        warn = self.old
        if self.stale and not busy and not (waiting and self.asking["text"]):
            warn = "묻는 것이 생겼어요. [다시 읽기]를 누르세요" if waiting else "새 답이 나왔어요. [다시 읽기]를 누르세요"
        elif busy:
            warn = "지금 일하는 중이에요." + (" 아래는 앞의 답이에요" if self.answers else "")
        elif self.missed and not warn:
            warn = "그 사이에 새 답이 있었을 수 있어요. [다시 읽기]를 누르세요"
        lines = [warn] if warn else []
        if self.answers:
            when = self.answers[self.shown][1]
            if not when:
                self.when.config(text="답변 시각 확인 불가", bg=ALERT)
                return
            minutes = max(0, int(time.time() - when) // 60)
            ago = "방금" if minutes == 0 else f"{minutes}분 전" if minutes < 60 else f"{minutes // 60}시간 전"
            page = "" if self.shown == len(self.answers) - 1 else f" · 끝에서 {len(self.answers) - self.shown}번째 답"
            lines.append(f"답한 때 {time.strftime('%m-%d %H:%M:%S', time.localtime(when))} ({ago}){page}")
        self.when.config(text="\n".join(lines), bg=ALERT if warn else PAPER, fg=INK if warn else FAINT)

    def turn_page(self, step):
        if 0 <= self.shown + step < len(self.answers):
            self.shown += step
            self.show_page()
            self.head()

    def show_page(self):
        self.view.fill(self.answers[self.shown][0] if self.answers else "")
        self.all_button.config(state="normal" if self.answers else "disabled")
        self.back_button.config(state="normal" if self.shown > 0 else "disabled")
        self.next_button.config(state="normal" if self.shown < len(self.answers) - 1 else "disabled")

    # ---- 복사, 보내기, 진짜 창 ----

    def copy_all(self):
        if self.answers:
            self.copy(self.answers[self.shown][0])

    def copy(self, text):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.note.config(text=f"복사했어요 ({len(text):,}자)")

    def send(self):
        s = self.session()
        finish_hangul(self.text)
        words = self.text.get("1.0", "end-1c")
        if self.app.is_sending(self.id) or self.id in self.app.receipts or not sender.clean(words):
            return
        if s is not None and (s.cwd, s.talk) != (self.origin.cwd, self.origin.talk):
            self.note.config(text="처음 연 경로나 대화가 달라졌어요. 초안을 복사한 뒤 창을 다시 여세요.")
            return
        if s is not None and self.path.get() != s.cwd:
            self.note.config(text="작업 경로가 바뀌었어요. 경로를 확인하고 다시 보내세요.")
            self.refresh()
            return
        why = sender.why_not(s)
        if why:
            self.note.config(text=self.explain(why))
            return
        self.note.config(text="보내는 중…")
        self.app.deliver(s, words)
        self.refresh()

    def sent(self, words):
        """들어간 것을 확인했다. 그 사이에 새로 쓴 글은 지우지 않는다."""
        if self.text.get("1.0", "end-1c") == words:
            self.text.delete("1.0", "end")

    def guide(self):
        command = resume_command(self.session())
        if command:
            self.copy(command)
            self.note.config(text=f"재개 명령 복사됨 · {command}\n이미 열린 대화는 재개하지 마세요. "
                             "원래 작업이 끝나고 창을 닫은 뒤 같은 컴퓨터의 작업 폴더에서만 실행하세요.")
        else:
            self.note.config(text="재개할 ID를 확인하지 못했어요.")

    def open_real(self):
        s = self.session()
        if s and s.provider == "codex":
            self.copy(s.talk)
            self.note.config(text="ID를 복사했어요. 원래 노드의 codex agents에서 대화를 확인하세요. "
                             "독립 실행 중이면 처음 켠 터미널로 가세요.")
        elif s is None or s.state == "lost" or not s.pid:
            self.note.config(text="지금은 그 창을 열 수 없어요. 끝났거나 연결이 끊겼어요.")
        elif s.block == "background":
            self.note.config(text="창 없이 도는 세션이에요. 터미널에서 claude agents로 여세요.")
        elif s.block == "unchecked":
            self.note.config(text="tmux 안인지 확인하지 못해서 여기서 붙을 수 없어요. 그 창을 켠 터미널에서 여세요.")
        elif s.block == "no-tmux":
            self.note.config(text="tmux 밖에서 켠 세션이라 여기서 붙을 수 없어요. 그 창을 켠 터미널에서 여세요.")
        elif self.node:
            try:
                realwindow.open_tmux(self.node.address, s.pid)
                self.note.config(text="새 터미널에서 열고 있어요. 떠날 때는 Ctrl+B를 누르고 D를 누르세요.")
            except OSError:
                self.note.config(text="ssh를 찾지 못해 터미널을 열 수 없어요.")
        else:
            self.note.config(text="창을 찾는 중…")
            if not self.app.background(self.find_real, s.pid):
                self.note.config(text="다른 요청이 많아요. 잠시 후 다시 시도하세요.")

    def find_real(self, pid):
        try:
            window = realwindow.find(pid)
        except (OSError, ValueError, realwindow.subprocess.SubprocessError):
            window = 0
        self.app.calls.put(lambda: self.found_real(window))

    def found_real(self, window):
        opened = window and realwindow.bring(window)
        if self.app.windows.get(self.id) is self:
            self.note.config(text="그 창을 앞으로 가져왔어요. 탭이 여럿이면 탭은 직접 고르세요." if opened
                             else "그 창을 찾지 못했어요. 작업 표시줄에서 직접 여세요.")

    def keep_draft(self):
        words = self.text.get("1.0", "end-1c")
        if words:
            self.app.drafts[self.id] = words
            self.app.draft_origins[self.id] = self.origin.cwd, self.origin.talk
        else:
            self.app.drafts.pop(self.id, None)

    def close(self):
        finish_hangul(self.text)
        self.keep_draft()
        self.app.windows.pop(self.id, None)
        self.root.destroy()
        self.view.forget()


class AnswerView:
    """원문을 그대로 보여 준다. 표와 코드의 줄은 빈 그림을 끼워 맞춘다.

    빈 그림과 [복사] 단추는 글자가 아니라서, 골라서 복사해도 원문만 나온다.
    """

    def __init__(self, frame, copy, unit):
        self.copy, self.blanks, self.buttons = copy, {}, []
        self.text = tk.Text(frame, width=10, height=5, font=(FONT, 10), wrap="none", bg=CARD, fg=INK, padx=8, pady=6)
        down = tk.Scrollbar(frame, command=self.text.yview)
        side = tk.Scrollbar(frame, orient="horizontal", command=self.text.xview)
        self.text.config(yscrollcommand=down.set, xscrollcommand=side.set)
        down.pack(side="right", fill="y")
        side.pack(side="bottom", fill="x")
        self.text.pack(fill="both", expand=True)
        self.font = font.Font(root=self.text, family=CODE_FONT, size=10)
        # 줄바꿈은 보통 글에만 준다. 거꾸로 하면 Tk가 표에 끼운 빈 그림마다 줄을 끊는다.
        self.text.tag_config("prose", wrap="word")
        self.text.tag_config("fixed", font=self.font)
        self.text.tag_config("code", background=SOFT)
        self.text.tag_config("head", font=(FONT, 11, "bold"))
        self.text.bind("<Key>", self.read_only)
        self.text.bind("<<Paste>>", lambda _: "break")
        self.text.bind("<<Cut>>", lambda _: "break")

    @staticmethod
    def read_only(event):
        control = event.state & 4
        if event.keysym in ("Up", "Down", "Left", "Right", "Prior", "Next", "Home", "End") or (
                control and event.keysym.lower() in ("c", "a", "insert")):
            return None
        return "break"

    def forget(self):
        """그림과 글꼴을 여기서 지운다. 그냥 두면 쓰레기 수거가 다른 스레드에서 지우려다 못 지우고 쌓인다."""
        self.blanks.clear()
        self.font = None

    def fill(self, raw):
        for button in self.buttons:
            button.destroy()
        self.buttons.clear()
        self.text.delete("1.0", "end")
        lines, i = raw.split("\n"), 0
        while i < len(lines):
            stop = self.code_end(lines, i)
            if stop:
                self.add_code(lines[i:stop])
            elif stop := self.table_end(lines, i):
                self.add_table(lines[i:stop])
            else:
                stop = i + 1
                self.text.insert("end", lines[i] + "\n", ("prose", "head") if re.match(r"#{1,6} ", lines[i]) else "prose")
            i = stop
        self.text.delete("end-2c")  # 마지막 줄 뒤에 붙인 줄바꿈 하나
        self.text.yview_moveto(0)

    @staticmethod
    def code_end(lines, start):
        """start가 ``` 줄이면 블록이 끝난 다음 줄 번호, 아니면 0."""
        fence = re.match(r"\s*(`{3,}|~{3,})([^`]*)$", lines[start])
        if not fence:
            return 0
        closing = re.compile(rf"\s*{re.escape(fence[1][0])}{{{len(fence[1])},}}\s*$")
        return next((i + 1 for i in range(start + 1, len(lines)) if closing.match(lines[i])), len(lines))

    @staticmethod
    def table_end(lines, start):
        """start가 표의 머리줄이면 표가 끝난 다음 줄 번호, 아니면 0."""
        if start + 1 >= len(lines) or "|" not in lines[start] or "-" not in lines[start + 1] or \
                not re.fullmatch(r"\s*\|?(\s*:?-+:?\s*\|)*\s*:?-+:?\s*\|?\s*", lines[start + 1]):
            return 0
        return next((i for i in range(start + 2, len(lines)) if "|" not in lines[i]), len(lines))

    def add_code(self, lines):
        indent = len(lines[0]) - len(lines[0].lstrip())
        closed = len(lines) > 1 and re.fullmatch(r"\s*(`{3,}|~{3,})\s*", lines[-1])
        inside = "\n".join(re.sub(rf"^\s{{0,{indent}}}", "", x) for x in (lines[1:-1] if closed else lines[1:]))
        button = tk.Button(self.text, text="복사", font=(FONT, 8), cursor="arrow", command=lambda: self.copy(inside))
        self.buttons.append(button)
        self.text.window_create("end", window=button)
        for line in lines:
            # 한글 한 글자가 영문 두 칸이 되게 맞춘다. 그래야 글자로 그린 그림이 어긋나지 않는다.
            for part in re.split(r"([ᄀ-ᇿ⺀-鿿가-힯豈-﫿＀-｠]+)", line):
                self.text.insert("end", part, ("fixed", "code"))
                if part and unicodedata.east_asian_width(part[0]) in "WF":
                    self.blank(2 * self.font.measure("0") * len(part) - self.font.measure(part), "code")
            self.text.insert("end", "\n", ("fixed", "code"))

    def add_table(self, lines):
        rows = [re.findall(r"(?:\\.|[^|\\]|\\$)*\|?", line)[:-1] for line in lines]  # 칸마다 "내용|"
        sizes = [[self.font.measure(cell) for cell in row] for row in rows]
        widest = [max(row[i] for row in sizes if i < len(row)) for i in range(max(map(len, sizes)))]
        for row, size in zip(rows, sizes):
            for i, cell in enumerate(row):
                bar = cell.endswith("|")
                self.text.insert("end", cell[:-1] if bar else cell, "fixed")
                if bar:
                    self.blank(widest[i] - size[i])
                    self.text.insert("end", "|", "fixed")
            self.text.insert("end", "\n", "fixed")

    def blank(self, width, *tags):
        """글자가 아닌 빈칸."""
        if width > 0:
            if width not in self.blanks:
                self.blanks[width] = tk.PhotoImage(master=self.text, width=width, height=1)
            self.text.image_create("end", image=self.blanks[width])
            for tag in ("fixed", *tags):
                self.text.tag_add(tag, "end-2c")


def finish_hangul(widget):
    """조합 중인 마지막 한글 글자를 칸에 확정한다. 이것이 없으면 "한글"이 "한"만 간다."""
    imm = ctypes.WinDLL("imm32")
    imm.ImmGetContext.restype = ctypes.c_void_p
    hwnd = ctypes.c_void_p(widget.winfo_id())
    context = ctypes.c_void_p(imm.ImmGetContext(hwnd))
    imm.ImmNotifyIME(context, 0x15, 1, 0)  # NI_COMPOSITIONSTR, CPS_COMPLETE
    imm.ImmReleaseContext(hwnd, context)
    widget.update()
