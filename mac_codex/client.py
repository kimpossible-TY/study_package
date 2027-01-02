"""Temporary Windows Codex SSH client. Requires Python 3.10+ and OpenSSH."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess as sp
import sys
import time
import uuid

SSH = Path.home() / ".ssh"
CONFIG = SSH / "config"
ROOT = SSH / "study-mac-codex"
STATE = ROOT / "state.json"
ALIAS = "study-mac-codex"
HOST = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBde4frh1Y+9mvzIuZrcooSWu1pM3l8a7WCZBS+alI++"
APPROVAL = "taeyoung-codex-approval.jpe1"
TUNNEL = "taeyoung-mac-ssh.jpe1"
BLOCK = f"""
# BEGIN study_package mac-codex
Host {ALIAS}
    HostName 127.0.0.1
    Port 22
    User taeyoung
    HostKeyAlias {ALIAS}
    HostKeyAlgorithms ssh-ed25519
    UserKnownHostsFile ~/.ssh/{ALIAS}/hosts
    GlobalKnownHostsFile none
    StrictHostKeyChecking yes
    IdentityFile ~/.ssh/{ALIAS}/key
    IdentitiesOnly yes
    ForwardAgent no
    BatchMode yes
# END study_package mac-codex
""".encode()


def save(state):
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    tmp.replace(STATE)


def running(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def tunnel(name, port, state):
    if running(port):
        if name == APPROVAL:
            raise RuntimeError("Approval port already in use")
        return
    proc = sp.Popen(["devtunnel.exe", "connect", name], creationflags=sp.CREATE_NO_WINDOW,
                    stdout=sp.DEVNULL, stderr=sp.DEVNULL, stdin=sp.DEVNULL)
    state["processes"][name] = proc.pid
    save(state)
    for _ in range(80):
        if proc.poll() is not None:
            break
        if running(port):
            return
        time.sleep(.25)
    raise RuntimeError("Cannot connect to " + name)


def close_tunnel(name, state):
    pid = state["processes"].get(name)
    if pid and name in (TUNNEL, APPROVAL):
        # Only close this client's matching process, never a pre-existing tunnel.
        script = f"""$p=Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}'
if ($p.Name -eq 'devtunnel.exe' -and $p.CommandLine.EndsWith('connect {name}')) {{
    Stop-Process -Id $p.ProcessId -ErrorAction Stop
}}"""
        sp.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], check=True)
        del state["processes"][name]
        save(state)


def remote(command):
    return sp.run(["ssh.exe", "-F", str(ROOT / "config"), "-o", "ConnectTimeout=6",
                   ALIAS, command], timeout=20).returncode


def cleanup(state):
    if state.get("until", 0) > time.time():
        try:
            if remote("mac-codex-revoke"):
                raise RuntimeError()
        except (OSError, RuntimeError, sp.TimeoutExpired):
            print("Remote revocation unconfirmed. Mac expiry still applies.", file=sys.stderr)
    for name in list(state["processes"]):
        close_tunnel(name, state)
    if CONFIG.exists() and state.get("managed"):
        data = CONFIG.read_bytes()
        if BLOCK in data:
            CONFIG.write_bytes(data.replace(BLOCK, b"", 1))
        elif b"# BEGIN study_package mac-codex" in data:
            print("Edited SSH block retained. Review ~/.ssh/config.", file=sys.stderr)
    if state.get("login"):
        sp.run(["devtunnel.exe","user","logout"])
    for name in ("key", "key.pub", "config", "hosts", "state.json"):
        (ROOT / name).unlink(missing_ok=True)


def request(hours, state, probe):
    tunnel(APPROVAL, 48231, state)
    try:
        with socket.create_connection(("127.0.0.1", 48231), timeout=5) as sock:
            sock.settimeout(110)
            if probe:
                payload = b"ping"
            else:
                key = (ROOT / "key.pub").read_text().split()[1]
                payload = json.dumps(dict(key=key, hours=hours, pc=socket.gethostname())).encode()
            sock.sendall(payload + b"\n")
            reply = sock.makefile("rb").readline(512)
            if probe:
                if reply != b"ready\n":
                    raise RuntimeError("Approval service unavailable")
                print("Mac approval service ready")
                return
            result = json.loads(reply)
            if result.get("approved") is not True:
                raise RuntimeError("Mac did not approve this request")
            state["until"] = min(int(result["until"]), int(time.time()) + hours * 3600)
            save(state)
    finally:
        close_tunnel(APPROVAL, state)


def connect(hours, state):
    data = CONFIG.read_bytes() if CONFIG.exists() else b""
    if ALIAS.encode() in data.lower() or data.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise RuntimeError("SSH config conflict")
    sp.run(["ssh-keygen.exe", "-q", "-t", "ed25519", "-N", "", "-C", ALIAS,
            "-f", str(ROOT / "key")], check=True)
    (ROOT / "hosts").write_text(f"{ALIAS} {HOST}\n", encoding="ascii")
    (ROOT / "config").write_bytes(BLOCK)
    tunnel(TUNNEL, 22, state)
    print("Compare this fingerprint on the Mac before approving:", flush=True)
    sp.run(["ssh-keygen.exe", "-lf", str(ROOT / "key.pub")], check=True)
    request(hours, state, False)
    if remote("exec /bin/zsh -lc 'codex --version && codex login status'"):
        raise RuntimeError("SSH / Codex check failed")
    if data != (CONFIG.read_bytes() if CONFIG.exists() else b""):
        raise RuntimeError("SSH config changed during approval")
    state["managed"] = True
    save(state)
    with CONFIG.open("ab") as f:
        f.write(BLOCK)
    # Abort if earlier wildcard rules override our pinned connection settings.
    resolved = sp.check_output(["ssh.exe", "-G", ALIAS]).decode(errors="replace").splitlines()
    for expected in ["hostname 127.0.0.1", "port 22", "user taeyoung", "hostkeyalias " + ALIAS,
                     "stricthostkeychecking true", "forwardagent no", "identitiesonly yes"]:
        if expected not in resolved:
            raise RuntimeError("Unexpected SSH option: " + expected)
    sp.run(["ssh.exe", ALIAS, "true"], timeout=15, check=True)
    os.startfile("codex://settings/connections/ssh/add?name=" + ALIAS)
    print("Approved until", time.ctime(state["until"]))
    sp.Popen([sys.executable, str(Path(__file__).resolve()), "watch", "--id", state["id"]],
             creationflags=sp.CREATE_NO_WINDOW, stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["start", "stop", "status", "watch", "probe"])
    parser.add_argument("--hours", type=int, choices=range(1, 9), default=4)
    parser.add_argument("--id")
    args = parser.parse_args()
    if args.action == "watch":
        while STATE.exists():
            state = json.loads(STATE.read_text())
            if state["id"] != args.id:
                return
            if time.time() >= state.get("until", 0):
                cleanup(state)
                return
            time.sleep(5)
        return
    if STATE.exists():
        state = json.loads(STATE.read_text())
        if args.action == "stop":
            cleanup(state)
            return
        if args.action == "status":
            if not state.get("until"):
                print("Approval pending or interrupted. Use mac-codex-stop if interrupted.")
                return
            print("Local lease until:", time.ctime(state.get("until", 0)))
            if state.get("managed"):
                print("SSH:", "connected" if remote("true") == 0 else "unavailable")
            return
        raise RuntimeError("Run mac-codex-stop before starting again")
    if args.action in ("stop", "status"):
        print("No managed session")
        return
    ROOT.mkdir(parents=True, exist_ok=True)
    if any(ROOT.iterdir()):
        raise RuntimeError("Unexpected files in " + str(ROOT))
    state = {"id": uuid.uuid4().hex, "processes": {}}
    with STATE.open("x") as f:
        json.dump(state, f)
    try:
        if args.action == "probe":
            request(0, state, True)
            cleanup(state)
            return
        if sp.run(["devtunnel.exe", "user", "show"]).returncode:
            sp.run(["devtunnel.exe", "user", "login", "-g", "-d"], check=True)
            state["login"] = True
            save(state)
        connect(args.hours, state)
    except BaseException:
        cleanup(state)
        raise


if __name__ == "__main__":
    main()
