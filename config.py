"""config.json을 읽고 살핀다. 틀렸으면 어디가 틀렸는지 한국어로 알린다. 창 자리는 window.json에 적는다.

둘 다 %LOCALAPPDATA%\\dot-cat 에 둔다. 새 버전을 다른 폴더에 풀어도 설정이 남는다.
"""
import json
import os
import re
import shutil
import sys
import tempfile

VERSION = "0.4.2"
ENGINES = ("claude", "codex")
FROZEN = getattr(sys, "frozen", False)               # exe로 켰는가
HERE = os.path.dirname(os.path.abspath(__file__))    # 코드가 있는 폴더. exe면 _internal
APP = os.path.dirname(sys.executable) if FROZEN else HERE   # 사용자가 보는 폴더. 0.1.0은 설정을 여기 두었다
DATA = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/AppData/Local"), "dot-cat")
CONFIG, WINDOW = os.path.join(DATA, "config.json"), os.path.join(DATA, "window.json")
ADDRESS = re.compile(r"([\w.][\w.+-]*@)?\w[\w.:-]*")   # 사용자이름@주소, 또는 ~/.ssh/config에 적은 이름


class ConfigError(Exception):
    path = ""   # 틀린 파일


def load(path=None):
    """설정. 파일이 없으면 이 PC만 본다."""
    try:
        return _load(path or CONFIG)
    except ConfigError as error:
        error.path = path or CONFIG
        raise


def _load(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            config = json.load(f)
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError as error:
        raise ConfigError(f"{error.lineno}번째 줄 근처의 쉼표나 따옴표를 살펴보세요.")
    except UnicodeDecodeError:
        raise ConfigError("UTF-8로 다시 저장하세요.")
    except (OSError, RecursionError):
        raise ConfigError("파일을 읽지 못했어요.")
    check(config)
    return config


def check(config):
    if not isinstance(config, dict):
        raise ConfigError("전체를 { }로 감싸야 해요.")
    local, vms = config.get("local", {}), config.get("vms", [])
    if not isinstance(local, dict):
        raise ConfigError('"local"은 { "name": "내 PC" } 모양이어야 해요.')
    if not isinstance(vms, list):
        raise ConfigError('"vms"는 [ ]로 감싼 목록이어야 해요.')
    if not isinstance(config.get("always_on_top", True), bool):
        raise ConfigError('"always_on_top"은 true나 false여야 해요.')
    names = [local.get("name", "내 PC")]
    for number, vm in enumerate(vms, 1):
        if not isinstance(vm, dict) or not isinstance(vm.get("name"), str) or not isinstance(vm.get("ssh"), str):
            raise ConfigError(f'{number}번째 노드는 {{ "name": "이름", "ssh": "사용자@주소" }} 모양이어야 해요.')
        if not ADDRESS.fullmatch(vm["ssh"]):
            raise ConfigError(f"{number}번째 노드의 주소가 이상해요: {vm['ssh']}")
        names.append(vm["name"])
    for one in [local, *vms]:
        providers = one.get("providers", list(ENGINES))
        if (not isinstance(providers, list) or not providers or any(p not in ENGINES for p in providers)
                or len(providers) != len(set(providers))):
            raise ConfigError("감시할 AI를 하나 이상 고르세요 (claude, codex).")
        every = one.get("every", 1)
        if type(every) not in (int, float) or not 1 <= every <= 45:  # 60초 동안 묻지 않으면 노드의 셸이 끝난다
            raise ConfigError(f"\"every\"는 1에서 45 사이의 숫자(초)여야 해요: {every}")
    for name in names:
        if not isinstance(name, str) or not name.strip():
            raise ConfigError("이름이 빈 노드가 있어요.")
        if names.count(name) > 1:
            raise ConfigError(f"이름이 겹쳐요: {name}")


def bring_old():
    """프로그램 폴더에 있던 0.1.0의 설정을 새 자리로 베껴 온다. 원본은 그대로 둔다.

    새 자리에 이미 있으면 아무것도 하지 않는다. 가져왔으면 원본의 경로, 아니면 "".
    """
    old = os.path.join(APP, "config.json")
    if os.path.exists(CONFIG) or not os.path.exists(old):
        return ""
    load(old)   # 틀린 설정이면 여기서 ConfigError. 고칠 파일이 하나뿐이게 베끼기 전에 본다
    os.makedirs(DATA, exist_ok=True)
    if os.path.exists(os.path.join(APP, "window.json")) and not os.path.exists(WINDOW):
        shutil.copyfile(os.path.join(APP, "window.json"), WINDOW)
    temp = CONFIG + ".new"
    shutil.copyfile(old, temp)
    os.replace(temp, CONFIG)
    return old


def bring_nodes(path):
    """다른 곳에 있는 config.json의 노드를 더한다. 이름이나 주소가 이미 있는 것은 건너뛴다. 더한 노드들을 돌려준다."""
    config, found = load(), load(path).get("vms", [])
    mine = config.setdefault("vms", [])
    names = {config.get("local", {}).get("name", "내 PC"), *(vm["name"] for vm in mine)}
    new = [vm for vm in found if vm["name"] not in names and vm["ssh"] not in {m["ssh"] for m in mine}]
    if new:
        mine += new
        check(config)
        save(CONFIG, config)
    return new


def change_node(old, name, address, providers=None):
    """노드(또는 이 PC) 한 줄의 이름과 주소를 바꾼다. 적어 둔 다른 값(every 따위)은 그대로 둔다."""
    config = load()
    if old == config.get("local", {}).get("name", "내 PC"):
        entry = config.setdefault("local", {})
        entry["name"] = name
    else:
        entry = next(vm for vm in config.get("vms", []) if vm["name"] == old)
        entry.update(name=name, ssh=address)
    if providers is not None:
        entry["providers"] = list(providers)
    check(config)
    save(CONFIG, config)


def remove_node(name):
    config = load()
    config["vms"] = [vm for vm in config.get("vms", []) if vm["name"] != name]
    save(CONFIG, config)


def free_name(base, taken):
    """겹치지 않는 이름. docker가 있으면 docker 2."""
    name, number = base, 2
    while name in taken:
        name, number = f"{base} {number}", number + 1
    return name


def add_node(name, address, path=None):
    """노드 한 줄을 더한다. 나머지 설정은 그대로 둔다."""
    path = path or CONFIG
    config = load(path)
    config.setdefault("vms", []).append({"name": name, "ssh": address})
    check(config)
    save(path, config)


def save(path, data):
    """반쯤 쓴 파일이 생기지 않게 옆에 다 쓴 뒤 한 번에 바꾼다."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    backup = str(path) + ".pre-0.3.0.bak"
    if os.path.isfile(path) and not os.path.exists(backup):
        handle, temp = tempfile.mkstemp(dir=os.path.dirname(path))
        try:
            with os.fdopen(handle, "wb") as target, open(path, "rb") as source:
                shutil.copyfileobj(source, target)
            os.rename(temp, backup)  # Windows에서는 이미 있는 백업을 덮지 않는다.
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
    handle, temp = tempfile.mkstemp(dir=os.path.dirname(path))
    with open(handle, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(temp, path)


def load_window(path=None):
    """지난번 창 자리. 없거나 망가졌으면 빈 것으로 친다."""
    try:
        with open(path or WINDOW, encoding="utf-8") as f:
            place = json.load(f)
        good = isinstance(place, dict) and all(type(place.get(k)) is int for k in ("x", "y", "width"))
        if not good:
            return {}
        for field in ("mini", "alerts", "always_on_top"):
            if field in place and type(place[field]) is not bool:
                place.pop(field)
        if type(place.get("height")) is not int or place["height"] <= 0:
            place.pop("height", None)
        return place
    except (OSError, ValueError, RecursionError):
        return {}
