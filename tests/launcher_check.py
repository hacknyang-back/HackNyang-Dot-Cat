"""Only fixture processes. CLI argument boundaries, tty, exit, no stored prompts."""
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import uuid

import safe
import launches

ROOT = Path(__file__).resolve().parents[1]
HOME = Path(safe.HOME)
WORK = HOME/"한글 폴더"
WORK.mkdir()
ARGS = ['첫 줄 "a"\n두 번째 줄', '', 'C:\\folder space\\', '--name', '$(not-a-command) %PATH% &|<>']
EXE = HOME/("claude.exe" if os.name == "nt" else "claude")
env = dict(os.environ, PATH=str(HOME)+os.pathsep+os.environ["PATH"])
if os.name == "nt":
    shutil.copyfile(sys._base_executable, EXE)
    env["PYTHONHOME"] = sys.base_prefix
    env["PATH"] = str(HOME)+";"+sys.base_prefix+";"+os.environ["PATH"]
    # PowerShell script parameters use array splatting, even for empty strings.
    wrapper = HOME/"test.ps1"
    wrapper.write_text("""$a = ConvertFrom-Json $env:DOTCAT_TEST_ARGS
& $env:DOTCAT_TEST_SCRIPT @a
exit $LASTEXITCODE
""",encoding="utf-8-sig")
    env["DOTCAT_TEST_SCRIPT"] = str(ROOT/"nyang.ps1")
    command = ["powershell.exe","-NoProfile","-NonInteractive","-File",str(wrapper)]
else:
    EXE.symlink_to(sys.executable)
    command = [sys.executable,str(ROOT/"nyang")]


def spawn(args, **kw):
    argv = ["claude","--name","시험 이름","--",*args]
    return subprocess.Popen(command+([] if os.name=="nt" else argv),cwd=WORK,
                            env=dict(env,DOTCAT_TEST_ARGS=json.dumps(argv)),**kw)


def check():
    code = "import sys,json,os;print(json.dumps([os.getcwd(),sys.argv[1:]]));sys.exit(17)"
    children = [spawn(["-c",code,*ARGS],stdout=-1) for _ in range(2)]
    for p in children:
        raw = p.communicate(timeout=20)[0]
        assert p.returncode == 17, p.returncode
        actual, passed = json.loads(raw)
        assert WORK.samefile(actual) and passed == ARGS, raw
    signals = launches.pending()
    assert len(signals)==2 and all(v[:3]==("claude","시험 이름","") for v in signals.values()),signals
    folder = HOME/".local/share/dot-cat/launch"
    assert all(set(json.loads(p.read_text("utf8")))=={"engine","name","uid","at"} for p in folder.glob("*.json"))
    folder.rename(folder.with_name("saved"))
    folder.write_text("unwritable fixture")
    assert spawn(["-c","import sys;sys.exit(33)"]).wait(20)==33
    folder.unlink()
    uid = str(uuid.uuid4())
    # Fake Python will reject Claude options. Verify only the launcher hint, never launch a real CLI.
    assert spawn(["--resume",uid],stderr=-3).wait(15)!=0
    assert [x[2] for x in launches.pending().values()] == [uid]
    if os.name=="nt":
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 0
        script = """import ctypes as c, os, signal, time
from pathlib import Path
pids = (c.c_ulong*4)()
kernel = c.windll.kernel32
assert kernel.GetConsoleProcessList(pids,4)==2
assert set(pids[:2])=={os.getpid(),os.getppid()}
with open('CONIN$') as terminal:
    assert terminal.isatty()
def stopped(*args):
    Path('interrupted').touch()
    raise SystemExit(130)
signal.signal(signal.SIGINT,stopped)
assert kernel.GenerateConsoleCtrlEvent(0,0)
time.sleep(5)
"""
        child = spawn(["-c",script],startupinfo=startup,creationflags=subprocess.CREATE_NEW_CONSOLE)
        child.wait(20)
        assert (WORK/"interrupted").exists()
    else:
        import pty
        import select
        a,b = pty.openpty()
        child = spawn(["-c","import os,time;print(os.isatty(0),flush=True);time.sleep(60)"],
                      stdin=b,stdout=b,stderr=b,start_new_session=True)
        try:
            assert select.select([a],[],[],5)[0] and b"True" in os.read(a,64)
            child.send_signal(signal.SIGINT)
            assert child.wait(4)!=0
        finally:
            os.close(a)
            os.close(b)
            if child.poll() is None:
                child.kill()
    print("launcher OK",os.name)


if __name__=="__main__":
    check()
