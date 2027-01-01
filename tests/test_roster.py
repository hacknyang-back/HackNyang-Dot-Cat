"""Independent fixture IDs and expected state transitions. No providers or user data."""
from dataclasses import replace
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import json
import unittest
import uuid
from unittest.mock import patch

import safe
import codex_history
import codex_provider
import demo
import roster
import sender
import sessions

WATCH = {"W":SimpleNamespace(address=None,engines=("claude","codex")),
         "L":SimpleNamespace(address="fixture@example.invalid",engines=("claude","codex"))}
IDS = [str(uuid.uuid4()) for _ in range(6)]


def cat(i, machine="W"):
    uid = IDS[i]
    return sessions.Session(machine,"codex:"+uid,"busy","/same",talk=uid,provider="codex")


def writer(i, result="inProgress", machine="W"):
    return replace(cat(i,machine), state="running", latest=("t",result),block="writer",capabilities=())


FIVE = [cat(0),cat(1),writer(2),writer(3,machine="L"),writer(4,"completed")]


class ChoiceTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(dir=safe.HOME)
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name)/"roster.json"
        self.r = roster.Roster(self.path)

    def view(self, rows, now=100, protected=False):
        return self.r.visible(rows,WATCH,True,lambda s:protected,now)

    def test_report_100(self):
        extra = FIVE[-1]
        key = self.r.key(WATCH, extra)
        for _ in range(100):
            self.assertEqual(len(self.view(FIVE)),5)
            self.r.change({key:dict(hidden=True)})
            self.r = roster.Roster(self.path)
            for rows in (FIVE, FIVE+[replace(extra,history=True)], [*FIVE[:4],cat(4)]):
                shown = self.view(rows)
                self.assertEqual([s.talk for s in shown],IDS[:4])
                text = roster.summary(shown)
                for label in ("표시 4", "실행 확인 4", "작업 2", "조치 대기 0", "승인 여부 미확인 2"):
                    self.assertIn(label,text)
            self.r.restore([key])
            self.assertEqual(self.view(FIVE),FIVE)

    def test_same_directory_other_observation_scopes(self):
        key = self.r.key(WATCH,FIVE[0])
        self.r.change({key:dict(hidden=True)})
        other = replace(cat(0),provider="claude",key="claude:1",pid=44)
        self.assertEqual(self.view([replace(cat(0),pid=44,name="changed"),cat(0,"L"),other,cat(5)]),
                         [cat(0,"L"),other,cat(5)])
        self.r.revert()
        self.assertEqual(self.view([writer(0),cat(0)]),[cat(0)])
        self.r.change(temporary={key})
        self.assertFalse(self.view([cat(0)]))
        self.r = roster.Roster(self.path)
        self.assertEqual(self.view([cat(0)]),[cat(0)])

    def test_manual_unconfirmed_cannot_send_and_history_scope(self):
        key = self.r.key(WATCH,FIVE[0])
        self.r.change({key:dict(manual=True,history=True)})
        for mode,n in (("자동",5),("수동",1),("혼합",5)):
            self.r.change(options=dict(mode=mode))
            self.assertEqual(len(self.view(FIVE)),n)
        self.assertEqual(self.view([cat(0)]),[cat(0)])
        pending, = self.view([replace(cat(0),history=True)])
        self.assertTrue(sender.why_not(pending))
        self.assertEqual(sessions.counts([pending]),(0,1,0))
        self.assertFalse(pending.capabilities)
        self.r.change({key:dict(hidden=True,manual=True)})
        self.assertFalse(self.view([cat(0)]))

    def test_clock_protections(self):
        done = writer(1,"completed")
        self.assertEqual(self.view([done]),[done])
        self.r.change(options=dict(delay="5분 후",age="7일 이전"))
        self.assertEqual(self.view([done],399),[done])
        self.assertEqual(self.view([done],400,True),[done])
        self.assertFalse(self.view([done],401))
        self.assertEqual(self.view([writer(1)],402),[writer(1)])
        for state in ("waiting","approval","lost","failed","unknown","stopped","busy"):
            live = replace(done,state=state)
            self.assertEqual(self.view([live],999),[live])
        old = replace(cat(0),history=True,state="unknown",updated=100)
        self.assertFalse(self.view([old],700000))
        self.assertEqual(self.view([old],700000,True),[old])

    def test_read_only_page_after_exclusions(self):
        folder = self.path.parent
        file = folder/"state_5.sqlite"
        db = sqlite3.connect(file)
        db.executescript("""CREATE TABLE threads(id TEXT,cwd TEXT,updated_at INTEGER,source TEXT,
            thread_source TEXT,agent_role TEXT,agent_nickname TEXT,attached_thread_parent_id TEXT,archived INTEGER);
            CREATE INDEX by_date ON threads(updated_at,id);""")
        ids = [str(uuid.uuid4()) for _ in range(20001)]
        with db:
            db.executemany("INSERT INTO threads VALUES(?,'/same',?,'cli','user',NULL,NULL,NULL,0)",
                           [(uid,len(ids)-i) for i,uid in enumerate(ids)])
        db.close()
        before = file.read_bytes()
        self.assertEqual(len(codex_history.page(folder)),48)
        p = codex_provider.Codex("W",None,lambda:None)
        p.home = folder
        p.excluded = frozenset(ids[:96])
        self.assertEqual([s.talk for s in p.recent([])],ids[96:144])
        p.next_history = 0
        p.history_page = 1
        self.assertEqual([s.talk for s in p.recent([])],ids[144:192])
        self.assertEqual(before,file.read_bytes())

    def test_hook_replay_and_late_delivery(self):
        tracker = sessions.Tracker("W")
        s = sessions.Session("W","c","busy",pid=2,talk="fixture",turn=("busy","10"))
        tracker.update([s])
        idle = replace(s,state="idle",turn=("done","12"))
        self.assertEqual(len(tracker.update([idle])),1)
        tracker.seen("c")
        for turn in (("busy","11"),("done","12")):
            self.assertFalse(tracker.update([replace(idle,turn=turn)]))
        tracker.update([])
        self.assertFalse(tracker.update([idle]))

    def test_report_counters_are_not_card_counts(self):
        import providers
        import remote
        for name,shared,independent,held,excluded,departures in (
                ("W",FIVE[:2],[FIVE[2],FIVE[4]],6,3,0),
                ("L",[],[FIVE[3]],2,1,1)):
            watcher = providers.Watcher(name,WATCH[name].address,2,None,lambda:None,["codex"])
            self.addCleanup(watcher.stop)
            p = watcher.providers["codex"]
            p.first_shared = None
            p.has_locks = True
            p.info = f"로드 {len(shared)} · 조회 실패 0"
            watcher.presence["codex"].departures = departures
            data = dict(held=held,excluded=excluded,offset=0,
                        rows=[[s.talk,s.cwd,*s.latest] for s in independent])
            with patch.object(p,"shared",return_value=shared.copy()), patch.object(
                    codex_history,"writers",return_value=data), patch.object(
                    remote.Node,"writer_probe",return_value=json.dumps(data)):
                rows = p.ask()
            self.assertEqual({s.talk for s in rows},{s.talk for s in shared+independent})
            text = watcher.diagnose("codex",rows)
            for part in (f"확인 {len(shared)+len(independent)}", f"로드 {len(shared)}", "조회 실패 0",
                         f"보조 {len(independent)}", f"추가 잠금 {held}", f"비대상 {excluded}",
                         f"색인 전 {held-excluded-len(independent)}",f"누적 이탈 {departures}"):
                self.assertIn(part,text)

    def test_windows_ui_selection(self):
        module = demo.load_app()
        with patch.object(module.Watcher,"start"), patch("rosterwindow.messagebox.askokcancel",return_value=True):
            app = module.App(dict(always_on_top=False,local=dict(name="W"),
                                  vms=[dict(name="L",ssh="fixture@example.invalid")]))
            try:
                app.roster = self.r
                for s in FIVE:
                    app.trackers[s.machine].cats[s.key] = s
                app.redraw()
                self.assertEqual(len(app.seats),5)
                app.hide_rows(FIVE[4:])
                self.assertEqual(len(app.seats),4)
                app.roster = roster.Roster(self.path)
                for value in (True,False):
                    app.history.set(value)
                    app.toggle_history()
                    self.assertEqual({s.talk for s in app.seats.values()},set(IDS[:4]))
                manager = app.manage("숨김")
                manager.all()
                manager.restore()
                self.assertEqual(len(app.seats),5)
                app.manage("등록")
                manager.ai.set("codex")
                manager.uid.insert(0,IDS[5])
                manager.connect()
                self.assertEqual(len(app.seats),6)
                self.assertEqual(sum(s.block=="manual" for s in app.seats.values()),1)
                self.assertIn("실행 확인 5",app.summary["text"])
                manager.all()
                manager.forget()
                self.assertEqual(len(app.seats),5)
                past = [codex_provider.history("W",str(uuid.uuid4()),"/old") for _ in range(3)]
                for item in past:
                    app.trackers["W"].cats[item.key] = item
                app.history.set(True)
                app.toggle_history()
                app.manage("Codex 기록")
                manager.all()
                self.assertEqual(len(manager.picked()),3)
                manager.delete()
                self.assertEqual(len(app.seats),5)
                app.undo_choice()
                self.assertEqual(len(app.seats),8)
                app.history.set(False)
                app.toggle_history()
                app.enroll(FIVE[:2])
                app.apply_choice(app.roster.change,options=dict(mode="수동"))
                self.assertEqual(len(app.seats),2)
                app.toggle_mini()
                app.toggle_mini()
                app.preferences().reset()
                self.assertFalse(app.history.get())
                self.assertEqual(len(app.seats),5)
            finally:
                for timer in app.root.tk.splitlist(app.root.tk.call("after","info")):
                    app.root.after_cancel(timer)
                app.quit()
