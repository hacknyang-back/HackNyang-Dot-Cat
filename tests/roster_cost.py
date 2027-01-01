"""Measure the committed selection change through Tk layout, excluding human confirmation time."""
import json
from statistics import median
import time
from unittest.mock import patch
import uuid

import safe
import demo
import sessions


def measure():
    module = demo.load_app()
    with patch.object(module.Watcher,"start"), patch("rosterwindow.messagebox.askokcancel",return_value=True):
        app = module.App(dict(always_on_top=False,local=dict(name="W",providers=["codex"])))
        try:
            app.alerts.set(False)
            measurements = []
            for count in (1,5,10,20,60):
                app.roster.change({k:None for k in app.roster.entries})
                ids = [str(uuid.uuid4()) for _ in range(count)]
                cats = [sessions.Session("W","codex:"+uid,"busy","/fixture",provider="codex",talk=uid) for uid in ids]
                app.trackers["W"].update(cats)
                app.redraw()
                app.root.update()
                def timed(action, n):
                    start = time.perf_counter()
                    action()
                    app.root.update_idletasks()
                    assert len(app.seats)==n,(len(app.seats),n)
                    return round((time.perf_counter()-start)*1000,3)
                stats = {"enroll":[],"hide":[],"restore":[]}
                key = app.selected_key(cats[-1])
                for _ in range(20):
                    app.roster.change({key:None})
                    stats["enroll"].append(timed(lambda:app.enroll([cats[-1]]),count))
                    stats["hide"].append(timed(lambda:app.hide_rows([cats[-1]]),count-1))
                    stats["restore"].append(timed(lambda:app.apply_choice(app.roster.restore,[key]),count))
                measurements.append(dict(n=count,median_ms={k:median(v) for k,v in stats.items()},
                                         max_ms={k:max(v) for k,v in stats.items()}))
            print(json.dumps(measurements))
        finally:
            app.quit()


if __name__=="__main__":
    measure()
