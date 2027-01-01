"""화면과 로컬 작업 기록의 경계. 세션이 사라져도 다시 보내지 않는다."""
import sqlite3
import time
from tkinter import messagebox

from journal import Journal, node_key, ACTIVE
import sessions


class Continuity:
    def start_journal(self):
        self.next_expiry = time.monotonic()+60
        self.mids = {}
        self.cancelling = set()
        self.book = None
        try:
            self.book = Journal()
        except (OSError, sqlite3.Error):
            self.storage_warning()

    def storage_warning(self):
        messagebox.showerror("작업 기록", "작업 기록을 읽거나 저장할 수 없어요. 중복 방지를 위해 전송을 잠급니다.\n"
                             "저장 공간과 tasks.sqlite3 파일을 확인한 뒤 다시 켜세요.", parent=self.root)
        if self.book:
            self.book.db.close()
            self.book = None

    def identity(self, s):
        return node_key(self.watchers[s.machine].address), s.provider, s.talk, s.cwd

    def project(self, s):
        if self.book and s.machine in self.watchers:
            node, _, _, cwd = self.identity(s)
            return self.book.projects.get((node, cwd))

    def restore(self, watcher):
        if not self.book:
            return
        watcher.pending = {}
        for row in self.book.pending(node_key(watcher.address)):
            engine, uid, status = row["engine"], row["talk"], row["status"]
            if engine not in watcher.providers:
                continue
            if engine == "codex":
                provider = watcher.providers[engine]
                key = uid, row["mid"]
                if status == "started":
                    provider.running[key] = 0
                else:
                    provider.receipts[key] = status == "queued", 0
            if status in ACTIVE:
                watcher.pending[engine, uid] = row["mid"], status

    def observe(self, watcher, before, after):
        if not self.book:
            return
        try:
            for k in before.keys()-after.keys():
                s = before[k]
                if s.talk and not s.history:
                    self.book.observe(self.identity(s), "목록 이탈 · 종료 미확인")
            for k, s in after.items():
                if not s.talk or s == before.get(k):
                    continue
                pending = watcher.pending.get((s.provider, s.talk))
                id = s.machine, s.key
                if pending and id not in self.mids:
                    self.mids[id] = pending[0]
                    self.receipts[id] = pending[1], ""
                if s.history:
                    if k in before and not before[k].history:
                        self.book.observe(self.identity(s), "기록만 · 실행 미확인")
                else:
                    self.book.observe(self.identity(s), sessions.LABEL[s.state])
        except sqlite3.Error:
            self.storage_warning()

    def begin_delivery(self, s):
        if not self.book:
            self.storage_warning()
            return False
        try:
            self.mids[s.machine, s.key] = self.book.reserve(self.identity(s))
            return True
        except sqlite3.IntegrityError:
            messagebox.showwarning("전송 보류", "이 대화에 확인 중인 요청이 있어요. 원래 창에서 확인하세요.", parent=self.root)
        except sqlite3.Error:
            self.storage_warning()
        return False

    def outcome(self, mid, result):
        if self.book and mid:
            try:
                self.book.outcome(mid, result)
            except sqlite3.Error:
                self.storage_warning()

    def record_result(self, id, result):
        mid = self.mids.get(id)
        self.outcome(mid, result)
        if result not in ACTIVE:
            self.mids.pop(id, None)
            if id[0] in self.watchers:
                watcher = self.watchers[id[0]]
                watcher.pending = {k:v for k,v in watcher.pending.items() if v[0] != mid}

    def cancel_queue(self, window, release=False):
        s, id = window.session(), window.id
        mid = self.mids.get(id)
        if not s or not mid or id in self.cancelling or id in self.sending:
            return
        if s.provider == "claude":
            if messagebox.askyesno("입력 확인", "원래 창의 대화와 입력 칸을 확인했나요?\n잠금만 풀어요. 다시 보내지 않아요.",
                                   parent=window.root) and self.mids.get(id) == mid:
                self.record_result(id, "released")
                self.receipts.pop(id, None)
                self.marks.pop(id, None)
                window.note.config(text="직접 확인 후 잠금을 풀었어요.")
                self.redraw()
            return
        if (s.cwd, s.talk) != (window.origin.cwd, window.origin.talk):
            window.note.config(text="대상 경로가 바뀌었어요. 원래 대화를 확인하세요.")
            return
        title = "전송 잠금 해제" if release else "예약 취소"
        question = ("원래 CLI에서 대화와 대기열을 모두 확인했나요?\n"
                    "서버에서 이 요청을 찾지 못하면 잠금만 풀어요. 이미 실행됐을 수 있어요.\n"
                    "글을 다시 보내거나 진행 중인 일을 멈추지 않아요." if release else
                    "아직 시작하지 않은 이 예약을 취소할까요?")
        if not messagebox.askyesno(title, question, default="no", parent=window.root):
            return
        if self.mids.get(id) != mid or id in self.cancelling or s != window.session():
            return
        self.cancelling.add(id)
        provider = window.provider

        def done(ok):
            self.cancelling.discard(id)
            if self.mids.get(id) != mid:
                return
            if ok:
                self.record_result(id, "released" if release else "cancelled")
                self.receipts.pop(id, None)
                self.marks.pop(id, None)
                self.redraw()
            if id in self.windows:
                if release:
                    text = "잠금만 풀었어요. 재전송하지 않았어요." if ok else "해제 보류 · 연결, 큐와 최근 실행을 확인하세요."
                else:
                    text = "예약 취소 확인" if ok else "취소 미확인 · 원래 CLI를 확인하세요."
                self.windows[id].note.config(text=text)

        def work():
            try:
                import remote
                action = provider.release_missing if release else provider.cancel
                ok = remote.wait(action(s, mid), 15)
            except Exception:
                ok = False
            self.calls.put(lambda: done(ok))
        if not self.background(work):
            done(False)
