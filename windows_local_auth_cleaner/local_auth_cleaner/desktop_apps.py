"""Local authentication and session cleanup for ChatGPT Desktop and Google Antigravity on Windows.

This module discovers and removes only known current-user authentication,
session, cookie, and local state artifacts for ChatGPT Desktop and Google
Antigravity. It never reads or displays token, cookie, or database contents,
and every deletion goes through PathCleaner's lexical containment and
reparse-point safety checks.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Callable, Protocol

from .cleaning import PathCleaner
from .models import AccountAuditEntry, ActionResult, CleanTarget, VerificationEntry
from .processes import BrowserProcessManager


class _CommandRunnerProtocol(Protocol):
    def run(self, command: tuple[str, ...]): ...


class DesktopAppAuthManager:
    """Audit, remove, and verify local auth state for ChatGPT Desktop and Antigravity."""

    CHATGPT_PROCESSES = ("ChatGPT.exe", "OpenAI.ChatGPT.exe", "Codex.exe")
    CHATGPT_MSIX_PREFIXES = ("OpenAI.ChatGPT-Desktop_", "OpenAI.Codex_")
    CHATGPT_MSIX_SUBDIRS = ("LocalState", "LocalCache", "RoamingState", "TempState")
    CODEX_DOTDIR_AUTH_FILES = (Path("auth.json"),)

    ANTIGRAVITY_PROCESSES = (
        "Antigravity.exe",
        "antigravity.exe",
        "agy.exe",
        "language_server_windows_x64.exe",
        "language_server_windows_arm64.exe",
    )
    ANTIGRAVITY_APPDATA_DIRS = ("Antigravity", "Antigravity IDE")
    ANTIGRAVITY_APPDATA_RELPATHS = (
        Path("User") / "globalStorage" / "state.vscdb",
        Path("User") / "globalStorage" / "state.vscdb.backup",
        Path("User") / "globalStorage" / "storage.json",
        Path("Network"),
        Path("Cookies"),
        Path("Cookies-journal"),
        Path("Local Storage"),
        Path("Session Storage"),
        Path("IndexedDB"),
        Path("SharedStorage"),
        Path("WebStorage"),
        Path("Local State"),
        Path("Preferences"),
        Path("DIPS"),
        Path("DIPS-wal"),
        Path("DIPS-shm"),
        Path("Partitions"),
    )
    ANTIGRAVITY_DOTDIR_RELPATHS = (
        Path("antigravity_state.pbtxt"),
        Path("onboarding.json"),
        Path("onboarding.json.lock"),
        Path("installation_id"),
        Path("user_settings.pb"),
        Path("daemon"),
        Path("oauth_creds.json"),
        Path("google_accounts.json"),
    )
    GEMINI_DOTDIR_AUTH_FILES = (
        Path("oauth_creds.json"),
        Path("google_accounts.json"),
    )

    def __init__(
        self,
        runner: _CommandRunnerProtocol | None = None,
        app_data: Path | None = None,
        local_app_data: Path | None = None,
        user_profile: Path | None = None,
        cleaner: PathCleaner | None = None,
        process_manager: BrowserProcessManager | None = None,
        agy_command: str | None = None,
        close_apps: bool = True,
    ) -> None:
        self._runner = runner
        app_data_value = os.environ.get("APPDATA")
        local_app_data_value = os.environ.get("LOCALAPPDATA")
        user_profile_value = os.environ.get("USERPROFILE")
        self._app_data = app_data if app_data is not None else (Path(app_data_value) if app_data_value else None)
        self._local_app_data = (
            local_app_data
            if local_app_data is not None
            else (Path(local_app_data_value) if local_app_data_value else None)
        )
        self._user_profile = (
            user_profile
            if user_profile is not None
            else (Path(user_profile_value) if user_profile_value else None)
        )
        self._cleaner = cleaner or PathCleaner()
        self._process_manager = process_manager or BrowserProcessManager()
        self._agy_command = (
            agy_command if agy_command is not None else self._find_agy_command(self._local_app_data)
        )
        self._close_apps = close_apps

    @property
    def agy_command(self) -> str | None:
        """Discovered Antigravity CLI executable, if available."""
        return self._agy_command

    @staticmethod
    def _find_agy_command(local_app_data: Path | None) -> str | None:
        if local_app_data is not None:
            candidates = (
                local_app_data / "agy" / "bin" / "agy.exe",
                local_app_data / "Programs" / "Antigravity" / "bin" / "agy.exe",
                local_app_data / "Programs" / "Antigravity" / "resources" / "app" / "bin" / "agy.cmd",
            )
            for candidate in candidates:
                if candidate.is_file():
                    return str(candidate)
        if os.name == "nt":
            found = shutil.which("agy")
            if found:
                return found
        return None

    def chatgpt_targets(self) -> list[CleanTarget]:
        """Discover existing ChatGPT Desktop local auth/session paths."""
        targets: list[CleanTarget] = []
        if self._local_app_data is not None:
            packages_root = self._local_app_data / "Packages"
            if packages_root.is_dir() and not self._is_symlink_or_reparse(packages_root):
                try:
                    children = sorted(packages_root.iterdir(), key=lambda p: p.name.casefold())
                except OSError:
                    children = []
                for package_dir in children:
                    if not package_dir.name.startswith(self.CHATGPT_MSIX_PREFIXES):
                        continue
                    if not package_dir.is_dir() or self._is_symlink_or_reparse(package_dir):
                        continue
                    for subdir in self.CHATGPT_MSIX_SUBDIRS:
                        candidate = package_dir / subdir
                        if self._exists_or_symlink(candidate):
                            targets.append(
                                CleanTarget("ChatGPT Desktop", package_dir.name, candidate, "developer-auth", package_dir)
                            )

            for fallback in (
                self._local_app_data / "ChatGPT",
                self._local_app_data / "OpenAI" / "ChatGPT",
                self._local_app_data / "OpenAI" / "Codex",
            ):
                if self._exists_or_symlink(fallback):
                    targets.append(CleanTarget("ChatGPT Desktop", "local app data", fallback, "developer-auth", fallback))

        if self._app_data is not None:
            roaming = self._app_data / "ChatGPT"
            if self._exists_or_symlink(roaming):
                targets.append(CleanTarget("ChatGPT Desktop", "roaming app data", roaming, "developer-auth", roaming))

        if self._user_profile is not None:
            codex_dotdir = self._user_profile / ".codex"
            if codex_dotdir.is_dir() and not self._is_symlink_or_reparse(codex_dotdir):
                for relpath in self.CODEX_DOTDIR_AUTH_FILES:
                    candidate = codex_dotdir / relpath
                    if self._exists_or_symlink(candidate):
                        targets.append(CleanTarget("ChatGPT Desktop", ".codex", candidate, "developer-auth", codex_dotdir))

        return targets

    def antigravity_targets(self) -> list[CleanTarget]:
        """Discover existing Google Antigravity local auth/session paths."""
        targets: list[CleanTarget] = []
        if self._app_data is not None:
            for dirname in self.ANTIGRAVITY_APPDATA_DIRS:
                root = self._app_data / dirname
                if not root.is_dir() or self._is_symlink_or_reparse(root):
                    continue
                for relpath in self.ANTIGRAVITY_APPDATA_RELPATHS:
                    candidate = root / relpath
                    if self._exists_or_symlink(candidate):
                        targets.append(CleanTarget("Google Antigravity", dirname, candidate, "developer-auth", root))

        if self._user_profile is not None:
            gemini_root = self._user_profile / ".gemini"
            if gemini_root.is_dir() and not self._is_symlink_or_reparse(gemini_root):
                for relpath in self.GEMINI_DOTDIR_AUTH_FILES:
                    candidate = gemini_root / relpath
                    if self._exists_or_symlink(candidate):
                        targets.append(CleanTarget("Google Antigravity", ".gemini", candidate, "developer-auth", gemini_root))

                ag_dotdir = gemini_root / "antigravity"
                if ag_dotdir.is_dir() and not self._is_symlink_or_reparse(ag_dotdir):
                    for relpath in self.ANTIGRAVITY_DOTDIR_RELPATHS:
                        candidate = ag_dotdir / relpath
                        if self._exists_or_symlink(candidate):
                            targets.append(
                                CleanTarget("Google Antigravity", ".gemini/antigravity", candidate, "developer-auth", ag_dotdir)
                            )

                ag_cli_dir = gemini_root / "antigravity-cli"
                if self._exists_or_symlink(ag_cli_dir):
                    targets.append(
                        CleanTarget("Google Antigravity", ".gemini/antigravity-cli", ag_cli_dir, "developer-auth", ag_cli_dir)
                    )

        return targets

    def audit(self) -> list[AccountAuditEntry]:
        """Return secret-free local presence records for ChatGPT Desktop and Antigravity."""
        entries: list[AccountAuditEntry] = []

        chatgpt = self.chatgpt_targets()
        if chatgpt:
            entries.append(
                AccountAuditEntry(
                    "ChatGPT Desktop",
                    f"local session / auth data ({len(chatgpt)} path(s); contents not inspected)",
                    str(chatgpt[0].allowed_root or chatgpt[0].path),
                    "present",
                    "yes",
                    "no",
                )
            )
        else:
            entries.append(
                AccountAuditEntry(
                    "ChatGPT Desktop",
                    "no local session / auth data found",
                    self._default_chatgpt_location(),
                    "no local evidence found",
                    "no",
                    "no",
                )
            )

        antigravity = self.antigravity_targets()
        if antigravity or self._agy_command is not None:
            location = str(antigravity[0].allowed_root or antigravity[0].path) if antigravity else str(self._agy_command)
            subject = (
                f"local session / auth data ({len(antigravity)} path(s); contents not inspected)"
                if antigravity
                else "CLI login cache (agy logout)"
            )
            entries.append(
                AccountAuditEntry(
                    "Google Antigravity",
                    subject,
                    location,
                    "present",
                    "yes",
                    "no",
                )
            )
        else:
            entries.append(
                AccountAuditEntry(
                    "Google Antigravity",
                    "no local session / auth data found",
                    self._default_antigravity_location(),
                    "no local evidence found",
                    "no",
                    "no",
                )
            )

        return entries

    def remove(self, apply: bool, confirm: Callable[[str, str], bool]) -> list[ActionResult]:
        """Remove local auth/session data for ChatGPT Desktop and Google Antigravity."""
        results: list[ActionResult] = []
        results.extend(self._remove_chatgpt(apply, confirm))
        results.extend(self._remove_antigravity(apply, confirm))
        return results

    def verify(self) -> list[VerificationEntry]:
        """Verify whether local ChatGPT Desktop or Antigravity auth artifacts remain."""
        entries: list[VerificationEntry] = []

        chatgpt = self.chatgpt_targets()
        if chatgpt:
            entries.append(
                VerificationEntry(
                    "ChatGPT Desktop",
                    str(chatgpt[0].allowed_root or chatgpt[0].path),
                    "manual verification required",
                    f"{len(chatgpt)} local auth/session path(s) remain; close ChatGPT and retry or reset app in Windows Settings",
                )
            )
        else:
            entries.append(
                VerificationEntry(
                    "ChatGPT Desktop",
                    self._default_chatgpt_location(),
                    "no local evidence found",
                    "no local ChatGPT Desktop auth/session data was found",
                )
            )

        antigravity = self.antigravity_targets()
        if antigravity:
            entries.append(
                VerificationEntry(
                    "Google Antigravity",
                    str(antigravity[0].allowed_root or antigravity[0].path),
                    "manual verification required",
                    f"{len(antigravity)} local auth/session path(s) remain; close Antigravity and retry",
                )
            )
        else:
            entries.append(
                VerificationEntry(
                    "Google Antigravity",
                    self._default_antigravity_location(),
                    "no local evidence found",
                    "no local Antigravity auth/session data was found",
                )
            )

        return entries

    def _remove_chatgpt(self, apply: bool, confirm: Callable[[str, str], bool]) -> list[ActionResult]:
        targets = self.chatgpt_targets()
        if not targets:
            return []

        location = str(targets[0].allowed_root or targets[0].path)
        if not apply:
            return [
                self._action(
                    "ChatGPT Desktop",
                    f"local auth/session data ({len(targets)} path(s))",
                    location,
                    "dry-run",
                    "would close ChatGPT Desktop if running and remove local session/cache directories",
                )
            ]
        if not confirm(f"ChatGPT Desktop local login/session data ({len(targets)} path(s))", "REMOVE CHATGPT AUTH"):
            return [
                self._action(
                    "ChatGPT Desktop",
                    f"local auth/session data ({len(targets)} path(s))",
                    location,
                    "manual",
                    "strong confirmation declined",
                )
            ]

        running = self._ensure_processes_closed(self.CHATGPT_PROCESSES)
        if running:
            return [
                self._action(
                    "ChatGPT Desktop",
                    f"local auth/session data ({len(targets)} path(s))",
                    location,
                    "locked",
                    f"ChatGPT Desktop is running ({', '.join(sorted(running))}); close it and retry",
                )
            ]

        return [self._clean_target_group("ChatGPT Desktop", targets, location, "removed local ChatGPT Desktop session and auth data")]

    def _remove_antigravity(self, apply: bool, confirm: Callable[[str, str], bool]) -> list[ActionResult]:
        targets = self.antigravity_targets()
        if not targets and self._agy_command is None:
            return []

        location = str(targets[0].allowed_root or targets[0].path) if targets else str(self._agy_command)
        subject = (
            f"local auth/session data ({len(targets)} path(s))"
            if targets
            else "CLI login cache (agy logout)"
        )
        if not apply:
            detail = "would close Antigravity if running, run agy logout if available, and remove local auth/session files"
            return [self._action("Google Antigravity", subject, location, "dry-run", detail)]

        if not confirm(f"Google Antigravity local login/session data ({subject})", "REMOVE ANTIGRAVITY AUTH"):
            return [self._action("Google Antigravity", subject, location, "manual", "strong confirmation declined")]

        running = self._ensure_processes_closed(self.ANTIGRAVITY_PROCESSES)
        if running:
            return [
                self._action(
                    "Google Antigravity",
                    subject,
                    location,
                    "locked",
                    f"Google Antigravity is running ({', '.join(sorted(running))}); close it and retry",
                )
            ]

        cli_logout_ok: bool | None = None
        if self._agy_command is not None and self._runner is not None:
            try:
                outcome = self._runner.run((self._agy_command, "logout"))
                cli_logout_ok = outcome is not None and outcome.returncode == 0
            except OSError:
                cli_logout_ok = False

        if not targets:
            if cli_logout_ok:
                return [self._action("Google Antigravity", subject, location, "removed", "ran agy logout")]
            return [
                self._action(
                    "Google Antigravity",
                    subject,
                    location,
                    "error",
                    "agy logout did not confirm success; no command output is shown",
                )
            ]

        result = self._clean_target_group(
            "Google Antigravity",
            targets,
            location,
            "removed local Antigravity auth/session data" + (" and ran agy logout" if cli_logout_ok else ""),
        )
        return [result]

    def _ensure_processes_closed(self, process_names: tuple[str, ...]) -> set[str]:
        running = self._process_manager.running_processes(process_names)
        if running and self._close_apps:
            self._process_manager.close_processes(process_names)
            running = self._process_manager.running_processes(process_names)
        return running

    def _clean_target_group(
        self,
        provider: str,
        targets: list[CleanTarget],
        location: str,
        success_detail: str,
    ) -> ActionResult:
        locked: list[str] = []
        errors: list[str] = []
        for target in targets:
            clean_result = self._cleaner.clean(target, apply_changes=True)
            if clean_result.status == "locked":
                locked.append(target.path.name)
            elif clean_result.status == "error":
                errors.append(f"{target.path.name}: {clean_result.details}")

        subject = f"local auth/session data ({len(targets)} path(s))"
        if locked and not errors:
            return self._action(provider, subject, location, "locked", f"locked path(s): {', '.join(locked)}; close app and retry")
        if errors or locked:
            parts = errors + ([f"locked: {', '.join(locked)}"] if locked else [])
            return self._action(provider, subject, location, "error", "; ".join(parts))
        return self._action(provider, subject, location, "removed", success_detail)

    def _default_chatgpt_location(self) -> str:
        if self._local_app_data is not None:
            return str(self._local_app_data / "Packages" / f"{self.CHATGPT_MSIX_PREFIXES[0]}*")
        return "%LOCALAPPDATA%\\Packages\\OpenAI.ChatGPT-Desktop_*"

    def _default_antigravity_location(self) -> str:
        if self._app_data is not None:
            return str(self._app_data / "Antigravity")
        return "%APPDATA%\\Antigravity"

    @staticmethod
    def _exists_or_symlink(path: Path) -> bool:
        return path.exists() or path.is_symlink()

    def _is_symlink_or_reparse(self, path: Path) -> bool:
        try:
            return self._cleaner._is_link_or_reparse(path)
        except OSError:
            return True

    @staticmethod
    def _action(provider: str, subject: str, location: str, status: str, details: str) -> ActionResult:
        return ActionResult(provider, subject, location, "developer-auth", status, details)
