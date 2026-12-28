"""두 번 눌러 켜는 바로가기를 바탕 화면에 만든다:  python shortcut.py  (다른 폴더에 만들려면 폴더를 뒤에 적는다)

바로가기 파일 하나와 그림(dotcat.ico)만 만든다. 자동 시작은 넣지 않고, 레지스트리도 건드리지 않는다.
"""
import base64
import os
import struct
import subprocess
import sys

import sprites

HERE = os.path.dirname(os.path.abspath(__file__))
# 경로는 환경 변수로 넘긴다. 명령 글에 끼워 넣으면 따옴표가 든 폴더 이름에서 깨진다.
MAKE = r"""
$folder = if ($env:DOTCAT_FOLDER) { $env:DOTCAT_FOLDER } else { [Environment]::GetFolderPath('Desktop') }
$link = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $folder 'dot-cat.lnk'))
$link.TargetPath = $env:DOTCAT_PYTHON
$link.Arguments = '"' + $env:DOTCAT_APP + '"'
$link.WorkingDirectory = Split-Path $env:DOTCAT_APP
$link.IconLocation = $env:DOTCAT_ICON
$link.Save()
"""


def icon(path):
    """PNG 하나를 담은 .ico (Vista부터 읽는다)."""
    scale = 10
    picture = base64.b64decode(sprites.png("idle", 0, sprites.FURS[0], scale))
    side = sprites.SIZE * scale
    with open(path, "wb") as f:
        f.write(struct.pack("<HHH", 0, 1, 1) + struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32, len(picture), 22))
        f.write(picture)


def main(folder=""):
    # 가상 환경이나 WindowsApps의 pythonw.exe는 진짜를 한 번 더 켜는 껍데기라 메모리를 15MB 더 쓴다.
    python = os.path.join(sys.base_prefix, "pythonw.exe")
    if not os.path.exists(python):
        sys.exit(f"pythonw.exe를 찾지 못했어요: {python}")
    image = os.path.join(HERE, "dotcat.ico")
    icon(image)
    done = subprocess.run(["powershell", "-NoProfile", "-Command", MAKE], env=dict(
        os.environ, DOTCAT_FOLDER=os.path.abspath(folder) if folder else "", DOTCAT_PYTHON=python,
        DOTCAT_APP=os.path.join(HERE, "dotcat.pyw"), DOTCAT_ICON=image))
    sys.exit(done.returncode or print("dot-cat 바로가기를 만들었어요."))


if __name__ == "__main__":
    main(*sys.argv[1:2])
