# Mac Codex

Install from a checkout with computer_setting.ps1. On the Mac, run
`/usr/bin/python3 mac_codex/install.py` once from a GUI user session.
Requires macOS Remote Login, a logged-in Codex login shell, Homebrew devtunnel
and two owner-only tunnels (SSH 22 and approval 48231). The installer registers
two per-user LaunchAgents. Remove with the same command plus --uninstall.
Do not grant anonymous access. The tunnel IDs and Mac host public key in
client.py are specific to this setup. Update the installer SHA256 on edits.

On Windows use a new PowerShell window. Sign in with
`devtunnel user login -g -d` if needed. Run `mac-codex -Hours 4` (1–8).
Compare the entire SHA256 fingerprint on both screens. Reject unsolicited
prompts. Approval grants shell access as taeyoung. Only use trusted clients.
Select study-mac-codex in Codex. Use mac-codex-status and mac-codex-stop.
The PowerShell wac shortcut with no arguments stops the managed session before
opening the cleaner. wac.cmd, direct EXE and preview options do not.

A temporary unencrypted key lives under ~/.ssh/study-mac-codex. The Mac
expires keys independently and stops supervised foreground commands.
Detached jobs, Codex app metadata, pre-existing tunnels, my-macbook and
other credentials are outside this cleanup. If Windows reboots run
mac-codex-stop again. Sign out of Codex and any pre-existing Dev Tunnel login
separately. A trusted Mac GUI session is essential. Do not share remote
screen control with untrusted parties who could approve their own request.
