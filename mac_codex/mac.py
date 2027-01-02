"""Local approval UI and deadline guard for temporary OpenSSH sessions."""
import base64
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import socketserver
import subprocess
import sys
import time

ROOT = Path.home() / ".mac-codex"
AUTH = Path.home() / ".ssh/authorized_keys"
TAG = re.compile(rb" mac-codex-([0-9a-f]{32})-([0-9]+)$")
DIALOG = """
on run argv
    set resultBox to display dialog (item 1 of argv) with title "Codex SSH" buttons {"거절", "승인"} default button 1 cancel button 1 with icon caution giving up after 90
    if gave up of resultBox then return "timeout"
    return button returned of resultBox
end run
"""


def validate(obj):
    name, hours, key = obj["pc"], obj["hours"], obj["key"]
    if not re.fullmatch(r"[a-zA-Z0-9_.가-힣-]{1,63}", name):
        raise ValueError("name")
    if type(hours) is not int or not 1 <= hours <= 8:
        raise ValueError("hours")
    if not re.fullmatch(r"[A-Za-z0-9+/]{68}", key):
        raise ValueError("key")
    raw = base64.b64decode(key, validate=True)
    if raw[:19] != b"\0\0\0\x0bssh-ed25519\0\0\0 " or len(raw) != 51:
        raise ValueError("type")
    fp = base64.b64encode(hashlib.sha256(raw).digest()).decode().rstrip("=")
    return name, hours, key, "SHA256:" + fp


def edit(add=b"", remove=None):
    # Serialize our own writers. Do not rewrite unrelated entries on a no-op.
    with (ROOT / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if AUTH.is_symlink():
            raise ValueError("symlink")
        old = AUTH.read_bytes() if AUTH.exists() else b""
        keep = []
        for line in old.splitlines(True):
            m = TAG.search(line.rstrip())
            if m and (m[1] == remove or int(m[2]) <= time.time()):
                continue
            keep.append(line)
        data = b"".join(keep)
        if add:
            data += (b"\n" if data and not data.endswith(b"\n") else b"") + add + b"\n"
        if data != old:
            import tempfile
            with tempfile.NamedTemporaryFile(dir=AUTH.parent, delete=False) as tmp:
                tmp.write(data)
            os.replace(tmp.name, AUTH)


def approve(obj):
    name, hours, key, fp = validate(obj)
    prompt = (f"이 Mac의 계정으로 명령 실행과 파일 접근을 허용합니다.\n"
              f"요청 기기 (자체 표시): {name}\n기간: {hours}시간\n\n{fp}\n\n"
              "직접 요청했고 PC의 지문이 일치할 때만 승인하세요.")
    result = subprocess.run(["/usr/bin/osascript", "-e", DIALOG, "--", prompt],
                            capture_output=True, text=True, timeout=100)
    if result.returncode or result.stdout.strip() != "승인":
        return {"approved": False}
    until = int(time.time()) + hours * 3600
    expiry = datetime.datetime.utcfromtimestamp(until).strftime("%Y%m%d%H%M%SZ")
    sid = os.urandom(16).hex()
    command = f"/usr/bin/python3 ~/.mac-codex/mac.py guard {sid} {until}"
    line = (f'restrict,expiry-time="{expiry}",command="{command}" '
            f'ssh-ed25519 {key} mac-codex-{sid}-{until}')
    edit(add=line.encode())
    return {"approved": True, "until": until}


class Handler(socketserver.StreamRequestHandler):
    last = 0.0

    def handle(self):
        self.connection.settimeout(4)
        try:
            msg = self.rfile.readline(1025)
            if msg == b"ping\n":
                self.wfile.write(b"ready\n")
                return
            if len(msg) > 1024 or time.monotonic() - Handler.last < 15:
                raise ValueError("busy")
            obj = json.loads(msg)
            validate(obj)
            Handler.last = time.monotonic()
            reply = approve(obj)
        except Exception:
            reply = {"approved": False}
        self.wfile.write(json.dumps(reply).encode() + b"\n")


class Server(socketserver.TCPServer):
    allow_reuse_address = True

    def service_actions(self):
        if time.monotonic() >= getattr(self, "next_check", 0):
            edit()
            self.next_check = time.monotonic() + 30


def guard(sid, until):
    cmd = os.environ.get("SSH_ORIGINAL_COMMAND", "")
    if cmd == "mac-codex-revoke":
        edit(remove=sid.encode())
        return 0
    marker = f" mac-codex-{sid}-{until}".encode()

    def valid():
        return time.time() < until and marker in AUTH.read_bytes()

    if not cmd or not valid():
        return 1
    child = subprocess.Popen([os.environ["SHELL"], "-c", cmd], start_new_session=True)
    try:
        while valid():
            try:
                return child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
        return 124
    finally:
        if child.poll() is None:
            os.killpg(child.pid, signal.SIGTERM)
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1] == "guard":
        sys.exit(guard(sys.argv[2], int(sys.argv[3])))
    if sys.argv[1] == "serve":
        with Server(("127.0.0.1", 48231), Handler) as server:
            server.serve_forever()
