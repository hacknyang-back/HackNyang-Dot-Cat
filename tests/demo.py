"""진짜 VM 없이 창을 구경한다: python tests/demo.py"""
import importlib.machinery
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import sessions  # noqa: E402

sessions.SSH = [sys.executable, os.path.join(HERE, "fake_ssh.py")]


def load_app():
    path = os.path.join(os.path.dirname(HERE), "dotcat.pyw")
    loader = importlib.machinery.SourceFileLoader("dotcat", path)
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("dotcat", loader))
    loader.exec_module(module)
    return module


if __name__ == "__main__":
    kinds = sys.argv[1:] or ["ok", "hook", "slow", "cut", "down"]
    dotcat = load_app()
    dotcat.ctypes.WinDLL("shcore").SetProcessDpiAwareness(1)
    dotcat.App({"vms": [{"name": f"vm-{k}", "ssh": f"{k}@vm"} for k in kinds]}).root.mainloop()
