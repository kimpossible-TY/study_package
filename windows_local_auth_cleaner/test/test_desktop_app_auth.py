"""Tests for ChatGPT Desktop and Google Antigravity local authentication cleanup."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from local_auth_cleaner.config import BrowserCatalog
from local_auth_cleaner.desktop_apps import DesktopAppAuthManager
from local_auth_cleaner.developer_auth import (
    CommandResult,
    CredentialEntry,
    DeveloperAuthService,
    UserEnvironmentStore,
    WindowsCredentialStore,
)
from local_auth_cleaner.models import CleanerOptions
from local_auth_cleaner.processes import BrowserProcessManager
from local_auth_cleaner.profiles import ProfileFinder
from local_auth_cleaner.verification import VerificationService


class _FakeRunner:
    def __init__(self, logout_returncode: int = 0) -> None:
        self.commands: list[tuple[str, ...]] = []
        self.logout_returncode = logout_returncode

    def run(self, command: tuple[str, ...]) -> CommandResult | None:
        self.commands.append(command)
        if len(command) >= 2 and command[1] == "logout":
            return CommandResult(self.logout_returncode, "", "")
        return CommandResult(0, "", "")


class _FakeProcessManager(BrowserProcessManager):
    def __init__(self, running: set[str] | None = None) -> None:
        self.currently_running = {name.lower() for name in (running or set())}
        self.closed_calls: list[list[str]] = []

    def running_processes(self, process_names):
        return {name.lower() for name in process_names if name.lower() in self.currently_running}

    def close_processes(self, process_names, graceful=True, timeout=2.0):
        self.closed_calls.append(list(process_names))
        for name in process_names:
            self.currently_running.discard(name.lower())


class _EmptyCredentialStore:
    def list_supported_entries(self):
        return []

    def delete(self, _entry):
        return True


class _EmptyEnvironmentStore:
    def list_token_names(self):
        return set()

    def audit_names(self):
        return []

    def delete(self, _name):
        return True


class DesktopAppAuthTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.app_data = self.root / "AppData" / "Roaming"
        self.local_app_data = self.root / "AppData" / "Local"
        self.user_profile = self.root / "UserProfile"
        self.app_data.mkdir(parents=True)
        self.local_app_data.mkdir(parents=True)
        self.user_profile.mkdir(parents=True)

    def test_chatgpt_msix_and_standalone_audit_dry_run_remove_and_verify(self) -> None:
        msix_pkg = self.local_app_data / "Packages" / "OpenAI.ChatGPT-Desktop_2p2nqsd0c76g0"
        (msix_pkg / "LocalState").mkdir(parents=True)
        (msix_pkg / "LocalState" / "auth.json").write_text("fixture-secret-token", encoding="utf-8")
        (msix_pkg / "LocalCache" / "Roaming").mkdir(parents=True)
        (msix_pkg / "LocalCache" / "Roaming" / "Cookies").write_text("cookie-data", encoding="utf-8")
        (msix_pkg / "Settings").mkdir(parents=True)
        (msix_pkg / "Settings" / "settings.dat").write_text("keep-msix-hive", encoding="utf-8")

        standalone = self.app_data / "ChatGPT"
        standalone.mkdir(parents=True)
        (standalone / "Cookies").write_text("standalone-cookie", encoding="utf-8")

        codex_dir = self.user_profile / ".codex"
        codex_dir.mkdir(parents=True)
        (codex_dir / "auth.json").write_text('{"tokens": "fixture-secret-token"}', encoding="utf-8")
        (codex_dir / "config.toml").write_text('model = "gpt-5"\n', encoding="utf-8")

        proc_manager = _FakeProcessManager(running={"ChatGPT.exe"})
        manager = DesktopAppAuthManager(
            runner=_FakeRunner(),
            app_data=self.app_data,
            local_app_data=self.local_app_data,
            user_profile=self.user_profile,
            process_manager=proc_manager,
            agy_command=None,
            close_apps=True,
        )

        # Audit reports presence without leaking secret contents
        audit = manager.audit()
        chatgpt_audit = next(entry for entry in audit if entry.provider == "ChatGPT Desktop")
        self.assertEqual(chatgpt_audit.login_status, "present")
        self.assertEqual(chatgpt_audit.automatic_removal, "yes")
        self.assertNotIn("fixture-secret-token", str(audit))

        # Dry-run leaves everything untouched and does not close processes
        dry = manager.remove(False, lambda *_: self.fail("dry-run must not confirm"))
        self.assertEqual(len(dry), 1)
        self.assertEqual(dry[0].status, "dry-run")
        self.assertEqual(proc_manager.closed_calls, [])
        self.assertTrue((msix_pkg / "LocalState" / "auth.json").exists())

        # Declined confirmation leaves everything untouched
        declined = manager.remove(True, lambda *_: False)
        self.assertEqual(declined[0].status, "manual")
        self.assertEqual(proc_manager.closed_calls, [])
        self.assertTrue((msix_pkg / "LocalState" / "auth.json").exists())

        # Live removal closes ChatGPT.exe and removes MSIX auth dirs + standalone dir
        confirmations: list[str] = []
        live = manager.remove(True, lambda _subject, phrase: (confirmations.append(phrase) or True))
        self.assertEqual(confirmations, ["REMOVE CHATGPT AUTH"])
        self.assertEqual(live[0].status, "removed")
        self.assertEqual(len(proc_manager.closed_calls), 1)
        self.assertIn("ChatGPT.exe", proc_manager.closed_calls[0])
        self.assertFalse((msix_pkg / "LocalState").exists())
        self.assertFalse((msix_pkg / "LocalCache").exists())
        self.assertFalse(standalone.exists())
        self.assertFalse((codex_dir / "auth.json").exists())
        # Non-auth MSIX Settings hive and Codex config.toml are intentionally preserved
        self.assertTrue((msix_pkg / "Settings" / "settings.dat").exists())
        self.assertTrue((codex_dir / "config.toml").exists())

        # Verification confirms no local evidence remains
        verified = manager.verify()
        chatgpt_verify = next(entry for entry in verified if entry.subject == "ChatGPT Desktop")
        self.assertEqual(chatgpt_verify.status, "no local evidence found")

    def test_chatgpt_reports_locked_when_close_apps_is_disabled(self) -> None:
        msix_pkg = self.local_app_data / "Packages" / "OpenAI.ChatGPT-Desktop_2p2nqsd0c76g0"
        (msix_pkg / "LocalState").mkdir(parents=True)
        (msix_pkg / "LocalState" / "token").write_text("secret", encoding="utf-8")

        proc_manager = _FakeProcessManager(running={"ChatGPT.exe"})
        manager = DesktopAppAuthManager(
            runner=_FakeRunner(),
            app_data=self.app_data,
            local_app_data=self.local_app_data,
            user_profile=self.user_profile,
            process_manager=proc_manager,
            close_apps=False,
        )

        results = manager.remove(True, lambda *_: True)
        self.assertEqual(results[0].status, "locked")
        self.assertEqual(proc_manager.closed_calls, [])
        self.assertTrue((msix_pkg / "LocalState" / "token").exists())

    def test_antigravity_cleans_auth_files_runs_agy_logout_and_preserves_settings(self) -> None:
        ag_roaming = self.app_data / "Antigravity"
        (ag_roaming / "User" / "globalStorage").mkdir(parents=True)
        (ag_roaming / "User" / "globalStorage" / "state.vscdb").write_text("ya29.fixture-secret", encoding="utf-8")
        (ag_roaming / "User" / "settings.json").write_text('{"theme": "dark"}', encoding="utf-8")
        (ag_roaming / "Network").mkdir(parents=True)
        (ag_roaming / "Network" / "Cookies").write_text("cookie", encoding="utf-8")
        (ag_roaming / "Local State").write_text("dpapi-key", encoding="utf-8")

        gemini_dir = self.user_profile / ".gemini"
        ag_dotdir = gemini_dir / "antigravity"
        (ag_dotdir / "daemon").mkdir(parents=True)
        (ag_dotdir / "daemon" / "session.sock").write_text("sock", encoding="utf-8")
        (ag_dotdir / "antigravity_state.pbtxt").write_text("account: secret", encoding="utf-8")
        (ag_dotdir / "onboarding.json").write_text("{}", encoding="utf-8")
        (ag_dotdir / "brain").mkdir(parents=True)
        (ag_dotdir / "brain" / "keep.md").write_text("artifact", encoding="utf-8")
        (gemini_dir / "oauth_creds.json").write_text("oauth", encoding="utf-8")
        (gemini_dir / "antigravity-cli").mkdir(parents=True)
        (gemini_dir / "antigravity-cli" / "session.json").write_text("cli-session", encoding="utf-8")

        runner = _FakeRunner(logout_returncode=0)
        proc_manager = _FakeProcessManager(running={"Antigravity.exe", "agy.exe"})
        manager = DesktopAppAuthManager(
            runner=runner,
            app_data=self.app_data,
            local_app_data=self.local_app_data,
            user_profile=self.user_profile,
            process_manager=proc_manager,
            agy_command="agy",
            close_apps=True,
        )

        # Audit
        audit = manager.audit()
        ag_audit = next(entry for entry in audit if entry.provider == "Google Antigravity")
        self.assertEqual(ag_audit.login_status, "present")
        self.assertNotIn("ya29.fixture-secret", str(audit))

        # Apply
        confirmations: list[str] = []
        results = manager.remove(True, lambda _subject, phrase: (confirmations.append(phrase) or True))
        self.assertEqual(confirmations, ["REMOVE ANTIGRAVITY AUTH"])
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].status, "removed")
        self.assertIn(("agy", "logout"), runner.commands)
        self.assertEqual(len(proc_manager.closed_calls), 1)

        # Auth/session files are removed
        self.assertFalse((ag_roaming / "User" / "globalStorage" / "state.vscdb").exists())
        self.assertFalse((ag_roaming / "Network").exists())
        self.assertFalse((ag_roaming / "Local State").exists())
        self.assertFalse((ag_dotdir / "antigravity_state.pbtxt").exists())
        self.assertFalse((ag_dotdir / "onboarding.json").exists())
        self.assertFalse((ag_dotdir / "daemon").exists())
        self.assertFalse((gemini_dir / "oauth_creds.json").exists())
        self.assertFalse((gemini_dir / "antigravity-cli").exists())

        # Non-auth user settings and artifacts are preserved
        self.assertTrue((ag_roaming / "User" / "settings.json").exists())
        self.assertTrue((ag_dotdir / "brain" / "keep.md").exists())

        # Verification confirms clean state
        verified = manager.verify()
        ag_verify = next(entry for entry in verified if entry.subject == "Google Antigravity")
        self.assertEqual(ag_verify.status, "no local evidence found")

    def test_symlink_inside_chatgpt_package_is_refused(self) -> None:
        outside = self.root / "outside-secret.txt"
        outside.write_text("do-not-delete", encoding="utf-8")
        msix_pkg = self.local_app_data / "Packages" / "OpenAI.ChatGPT-Desktop_2p2nqsd0c76g0"
        msix_pkg.mkdir(parents=True)
        (msix_pkg / "LocalState").symlink_to(outside)

        manager = DesktopAppAuthManager(
            runner=_FakeRunner(),
            app_data=self.app_data,
            local_app_data=self.local_app_data,
            user_profile=self.user_profile,
            process_manager=_FakeProcessManager(),
        )

        results = manager.remove(True, lambda *_: True)
        self.assertEqual(results[0].status, "error")
        self.assertTrue(outside.exists())

    def test_credential_manager_and_env_allowlists_include_chatgpt_and_antigravity(self) -> None:
        cred_store = WindowsCredentialStore()
        self.assertTrue(cred_store._is_supported_target("ChatGPT:session"))
        self.assertTrue(cred_store._is_supported_target("OpenAI Desktop Auth"))
        self.assertTrue(cred_store._is_supported_target("gemini:antigravity"))
        self.assertTrue(cred_store._is_supported_target("gemini:antigravity-unified"))
        self.assertFalse(cred_store._is_supported_target("TERMSRV/corp.example.com"))
        self.assertFalse(cred_store._is_supported_target("WindowsLive:target=virtualapp/didlogical"))

        env_store = UserEnvironmentStore()
        self.assertTrue(env_store._is_allowed("AGY_ADC_AUTH"))
        self.assertFalse(env_store._is_allowed("PATH"))

    def test_developer_auth_and_verification_service_integration(self) -> None:
        with patch("local_auth_cleaner.powershell.PowerShellProfileManager._find_documents", return_value=None):
            msix_pkg = self.local_app_data / "Packages" / "OpenAI.ChatGPT-Desktop_2p2nqsd0c76g0"
            (msix_pkg / "LocalState").mkdir(parents=True)
            (msix_pkg / "LocalState" / "session").write_text("x", encoding="utf-8")

            desktop_apps = DesktopAppAuthManager(
                runner=_FakeRunner(),
                app_data=self.app_data,
                local_app_data=self.local_app_data,
                user_profile=self.user_profile,
                process_manager=_FakeProcessManager(),
            )
            service = DeveloperAuthService(
                runner=_FakeRunner(),
                credential_store=_EmptyCredentialStore(),
                environment_store=_EmptyEnvironmentStore(),
                code_commands=(),
                devtunnel_command="devtunnel",
                desktop_apps=desktop_apps,
            )

            audit_providers = {entry.provider for entry in service.audit()}
            self.assertIn("ChatGPT Desktop", audit_providers)
            self.assertIn("Google Antigravity", audit_providers)

            results = service.remove_supported(True, lambda *_: True)
            chatgpt_result = next(r for r in results if r.provider == "ChatGPT Desktop")
            self.assertEqual(chatgpt_result.status, "removed")

            verifier = VerificationService(service, BrowserCatalog(), ProfileFinder(), None)  # type: ignore[arg-type]
            verified = verifier.verify(
                CleanerOptions(False, False, False, "all", categories=("developer-auth",), verify=True),
            )
            verified_map = {entry.subject: entry.status for entry in verified}
            self.assertEqual(verified_map["ChatGPT Desktop"], "no local evidence found")
            self.assertEqual(verified_map["Google Antigravity"], "no local evidence found")


if __name__ == "__main__":
    unittest.main()
