"""격리된 서버에만 압축을 요청한다. 제품 감시기의 허용 메서드에는 추가하지 않는다."""
import base64
import json
import threading

import safe
import sprites
import mixed
import codex_provider
import codex_rpc
import remote


class Model(mixed.fixture.Fixture):
    count = 0
    compact = threading.Event()
    release = threading.Event()

    def do_POST(self):
        data = self.rfile.read(int(self.headers["Content-Length"]))
        Model.count += 1
        n = Model.count
        if n==3:
            result = [str(t.get("output")) for t in json.loads(data)["input"] if t.get("call_id")=="probe"]
            Model.verified = any("data:image/" in value for value in result)
        if n==4:
            Model.compact.set()
            Model.release.wait(20)
        self.send_response(200)
        self.send_header("Content-Type","text/event-stream")
        self.end_headers()
        text = "large output\n"*80000 if n==3 else "short summary"
        item = dict(type="message", role="assistant", id=f"m{n}", phase="final_answer",
                    content=[dict(type="output_text", text=text)])
        if n==2:
            item = dict(type="function_call", id="tool1", call_id="probe", name="view_image",
                        arguments=json.dumps(dict(path=str(mixed.HOME/"test.png"))))
        for event, payload in [
            ("response.created",dict(response=dict(id=f"r{n}"))),
            ("response.output_item.done",dict(output_index=0,item=item)),
            ("response.completed",dict(response=dict(id=f"r{n}",status="completed",output=[item]))),
        ]:
            self.wfile.write(("event: "+event+"\ndata: "+json.dumps(dict(type=event,**payload))+"\n\n").encode())


with mixed.servers(Model) as (ids, private, owner):
    (mixed.HOME/"test.png").write_bytes(base64.b64decode(sprites.png("idle",0,sprites.FURS[0],3)))
    wait = mixed.fixture.until
    wait(lambda: Model.count==1)
    wait(lambda: private.call("thread/read",threadId=private.uid,includeTurns=False)["thread"]["status"]["type"]=="idle")
    events = []
    original = owner.dispatch
    def intercept(message):
        if message.get("method") in ("turn/plan/updated","turn/completed","item/completed","thread/compacted"):
            item = message["params"].get("item",{})
            events.append((message["method"],item.get("type")))
        original(message)
    owner.dispatch = intercept
    client = codex_provider.Codex("lab",None,lambda:None)
    def first():
        rows = client.ask()
        assert len(rows)==3 and set(s.talk for s in rows)=={*ids,private.uid}
        return next(s for s in rows if s.talk==ids[0])
    try:
        wait(lambda:len(client.ask())==3)
        assert client.send(first(),"temporary test input")=="queued"
        wait(lambda:Model.count==3 and first().state=="idle" and first().latest)
        assert Model.verified
        print("view_image tool result confirmed",flush=True)
        assert len(client.read(first()).answers[-1][0])==1040000
        print("1,040,000 characters, three targets",flush=True)
        before = first().latest
        codex_rpc.METHODS.add("thread/compact/start")
        try:
            remote.wait(owner.call("thread/compact/start",threadId=ids[0]),7)
        finally:
            codex_rpc.METHODS.remove("thread/compact/start")
        assert Model.compact.wait(10)
        print("compaction active",first().state,flush=True)
        Model.release.set()
        wait(lambda:first().state=="idle" and any(m=="thread/compacted" or kind=="contextCompaction"
                                                  for m,kind in events))
        print("compaction confirmed, three targets, changed turn",first().latest!=before,flush=True)
    finally:
        Model.release.set()
        client.close()
