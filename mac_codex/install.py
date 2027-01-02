"""Run with /usr/bin/python3 as the signed-in Mac user."""
import os
import pathlib
import plistlib
import shutil
import subprocess
import sys

home = pathlib.Path.home()
root = home / ".mac-codex"
domain = f"gui/{os.getuid()}"
os.umask(0o077)
root.mkdir(exist_ok=True)
(home / ".ssh").mkdir(exist_ok=True)
agents = home / "Library/LaunchAgents"
agents.mkdir(exist_ok=True)
uninstall = "--uninstall" in sys.argv
if not uninstall:
    shutil.copyfile(pathlib.Path(__file__).with_name("mac.py"), root / "mac.py")
for suffix, args in [
    ("approval", ["/usr/bin/python3", str(root / "mac.py"), "serve"]),
    ("tunnel", ["/opt/homebrew/bin/devtunnel", "host", "taeyoung-codex-approval.jpe1"])
]:
    label = "com.taeyoung.mac-codex." + suffix
    path = agents / (label + ".plist")
    subprocess.run(["launchctl", "bootout", domain + "/" + label], capture_output=True)
    if uninstall:
        path.unlink(missing_ok=True)
        continue
    path.write_bytes(plistlib.dumps(dict(Label=label, ProgramArguments=args,
        KeepAlive=True, ThrottleInterval=15, StandardErrorPath=str(root / (suffix + ".log")))))
    subprocess.run(["launchctl", "bootstrap", domain, str(path)], check=True)
if uninstall:
    import mac
    for line in mac.AUTH.read_bytes().splitlines() if mac.AUTH.exists() else []:
        match = mac.TAG.search(line)
        if match:
            mac.edit(remove=match[1])
