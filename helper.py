"""창과 따로 도는 일을 부른다. exe에는 python이 없어서 "python 파일.py"라고 부를 수 없으므로 자기 자신을 한 번 더 켠다."""
import os
import sys

import config


def command(name, *args):
    """win_send.py나 realwindow.py를 다른 프로세스로 돌리는 명령."""
    if config.FROZEN:
        return [sys.executable, "--" + name, *args]
    return [sys.executable, os.path.join(config.HERE, name + ".py"), *args]


def main(args):
    """exe가 옵션과 함께 불렸을 때. 창은 띄우지 않는다."""
    if args[0] == "--win_send":
        import win_send
        win_send.main(*args[1:])
    elif args[0] == "--realwindow":
        import realwindow
        realwindow.main(*args[1:])
    elif args[0] == "--check":
        import selfcheck
        sys.exit(selfcheck.main(*args[1:]))
    else:
        sys.exit(f"모르는 옵션이에요: {args[0]}")
