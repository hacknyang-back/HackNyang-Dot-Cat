"""빠진 것이 없는지 스스로 살핀다:  dot-cat.exe --check 결과.txt   (또는 python dotcat.pyw --check)

exe로 묶을 때 모듈 하나가 빠지면 켜지기는 하는데 SSH만 안 된다. 그래서 이름만 확인하지 않고, 이 PC 안에
SSH 서버를 잠깐 켜서 냥이 창이 노드에 붙는 길(remote.py) 그대로 붙어 본다.
~/.ssh, ~/.claude, 설정 파일은 읽지도 쓰지도 않는다. 밖으로 나가는 접속도 없다.
"""
import os
import sys
import traceback

import config

KEYS = "ssh-ed25519", "ecdsa-sha2-nistp256", "ssh-rsa"           # 노드가 가질 수 있는 열쇠
CIPHERS = "chacha20-poly1305@openssh.com", "aes256-gcm@openssh.com", "aes256-ctr"
EXCHANGES = "curve25519-sha256", "ecdh-sha2-nistp256", "diffie-hellman-group14-sha256"


def check_ssh():
    import ipaddress
    import socket
    import remote
    import sessions
    asyncssh, kept = remote.asyncssh, dict(remote.CONNECT)
    loopback = str(ipaddress.IPv4Address(socket.INADDR_LOOPBACK))
    mine = asyncssh.generate_private_key("ssh-ed25519")

    class Server(asyncssh.SSHServer):
        def public_key_auth_supported(self):
            return True

        def validate_public_key(self, username, key):
            return key.export_public_key() == mine.export_public_key()

    async def answer(process):
        process.stdout.write(process.command)
        process.exit(0)

    def visit(kind, cipher, exchange, known=True):
        host = asyncssh.generate_private_key(kind)
        server = remote.wait(asyncssh.listen(loopback, 0, server_factory=Server, server_host_keys=[host],
                                             process_factory=answer), 10)
        port = server.sockets[0].getsockname()[1]
        line = f"[{loopback}]:{port} {host.export_public_key().decode()}".encode()
        remote.CONNECT.update(port=port, client_keys=[mine], config=None, agent_path=None, encryption_algs=[cipher],
                              kex_algs=[exchange], known_hosts=line if known else b"")
        node = remote.Node("check", f"check@{loopback}")
        try:
            return node.run("echo", "안녕")
        finally:
            node.close()
            remote.LOOP.call_soon_threadsafe(server.close)
    try:
        plans = [(key, CIPHERS[0], EXCHANGES[0]) for key in KEYS]
        plans += [(KEYS[0], cipher, EXCHANGES[0]) for cipher in CIPHERS]
        plans += [(KEYS[0], CIPHERS[0], exchange) for exchange in EXCHANGES]
        for plan in plans:
            assert "안녕" in visit(*plan), plan
        try:
            visit(*plans[0], known=False)
        except sessions.ProbeError:
            pass
        else:
            raise AssertionError("모르는 컴퓨터를 거절하지 않았다")
    finally:
        remote.CONNECT.clear()
        remote.CONNECT.update(kept)
    return f"asyncssh {asyncssh.__version__}, 접속 {len(plans)}가지, 모르는 컴퓨터는 거절"


def check_window():
    import tkinter as tk

    import sprites
    root = tk.Tk()
    root.withdraw()
    try:
        tk.PhotoImage(master=root, data=sprites.png("idle", 0, sprites.FURS[0], 2))
        root.update()
        return f"Tk {root.tk.call('info', 'patchlevel')}"
    finally:
        root.destroy()


def check_parts():
    import codex_rpc
    import sqlite3
    import journal
    db = sqlite3.connect(":memory:")
    db.executescript(journal.SCHEMA)
    db.close()
    import providers  # noqa: F401
    import hooks
    import realwindow  # noqa: F401
    import win_send  # noqa: F401
    assert b"def with_ours" in hooks.source()   # 노드에 훅을 넣을 때 이 파일을 그대로 보낸다
    assert os.path.isfile(os.path.join(config.HERE, "codex_history.py"))
    assert "thread/queue/add" in codex_rpc.METHODS
    return "훅 파일, 글 넣기, 진짜 창 찾기, Codex WebSocket, SQLite 작업 기록"


def main(path=None):
    """모두 되면 0, 하나라도 안 되면 1. 결과는 화면(있으면)과 path에 적는다."""
    lines, bad = [f"dot-cat {config.VERSION} · Python {sys.version.split()[0]} · {'exe' if config.FROZEN else '소스'}"], 0
    for name, check in ("SSH", check_ssh), ("창", check_window), ("딸린 것", check_parts):
        try:
            lines.append(f"PASS {name} — {check()}")
        except Exception:
            bad = 1
            lines.append(f"FAIL {name}\n{traceback.format_exc()}")
    text = "\n".join(lines) + "\n"
    if path:
        with open(os.path.abspath(path), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    if sys.stdout:
        sys.stdout.buffer.write(text.encode("utf-8"))
        sys.stdout.flush()
    return bad
