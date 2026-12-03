"""Compatibility regression tests for persistent one-AltServer-call signing guard."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import types
import unittest

PKG = "sideloader_guard_under_test"
pkg = types.ModuleType(PKG)
pkg.__path__ = []
cfg = types.ModuleType(PKG + ".config")
cfg.STATE = Path('/tmp/sideloader-guard-test-placeholder')
sys.modules[PKG] = pkg
sys.modules[PKG + ".config"] = cfg
path = Path(__file__).resolve().parents[1] / "overlay" / "retry_guard.py"
spec = importlib.util.spec_from_file_location(PKG + ".retry_guard", path)
guard = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = guard
spec.loader.exec_module(guard)


class RetryGuardTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        cfg.STATE = Path(td.name) / "state"
        self.state = {"APPLE_ID": "one@example.com", "APPLE_PASSWORD": "never-store"}
        cfg.read = lambda: self.state
        guard.FILE = cfg.STATE / "sideloader-signing-block.json"
        guard.LOCK = cfg.STATE / ".sideloader-signing-block.lock"

    def test_repeat_build_removes_retired_signing_pause_banner(self):
        patcher = (Path(__file__).resolve().parents[1] / "overlay" / "patch-retry-guard.py").read_text()
        self.assertIn("banner_start = page.find", patcher)
        self.assertIn("retired pause banner", patcher)
        self.assertIn("page.replace(resume_wiring, '', 1)", patcher)

    def test_repeat_build_recognizes_newer_install_verification_wait(self):
        patcher = (Path(__file__).resolve().parents[1] / "overlay" / "patch-retry-guard.py").read_text()
        self.assertIn("patch-one-attempt.py later upgrades this block", patcher)
        self.assertIn("if (( rc == 0 )) && verify_completed_install; then", patcher)
        self.assertIn("or 'if verify_completed_install; then' in _shell_text", patcher)
        self.assertIn("unrecognized existing STAGE 4 block", patcher)

    def test_repeat_build_removes_legacy_duplicate_reservation(self):
        patcher = (Path(__file__).resolve().parents[1] / "overlay" / "patch-one-attempt.py").read_text()
        self.assertIn("LEGACY_RESERVATION", patcher)
        self.assertIn("source.replace(LEGACY_RESERVATION, '')", patcher)
        self.assertIn("source.replace(PRE_PID_RESERVATION, '')", patcher)
        self.assertIn('retry_guard begin "$$"', patcher)

    def test_legacy_running_record_without_pid_is_not_blocking(self):
        guard.FILE.parent.mkdir(parents=True)
        guard.FILE.write_text('{"phase":"running","blocked":true}')
        self.assertFalse(guard.status()["blocked"])

    def test_dead_owner_process_is_not_blocking(self):
        guard.FILE.parent.mkdir(parents=True)
        guard.FILE.write_text('{"phase":"running","blocked":true,"pid":999999999}')
        self.assertFalse(guard.status()["blocked"])

    def test_repeat_build_normalizes_guard_before_remote_signing_branch(self):
        patcher = (Path(__file__).resolve().parents[1] / "overlay" / "patch-retry-guard.py").read_text()
        self.assertIn("Keep the guard at the method boundary", patcher)
        self.assertIn("refresh_block.count(guard_line)", patcher)
        self.assertIn("refresh_start + guard_line", patcher)

    def test_locked_account_error_releases_new_invocation(self):
        token = guard.begin()
        outcome = guard.failed("This Apple Account has been locked for security reasons. (-20209)", 1, token)
        self.assertEqual(outcome["code"], "-20209")
        self.assertFalse(outcome["blocked"])
        self.assertFalse(guard.status()["blocked"])
        self.assertTrue(guard.begin())

    def test_repeated_failure_cannot_recreate_pause(self):
        token = guard.begin()
        initial = guard.failed("(-80046)", 1, token)
        after = guard.failed("Another failure", 1)
        self.assertEqual(initial["code"], "-80046")
        self.assertFalse(after["blocked"])

    def test_generic_shell_error_releases_reservation(self):
        token = guard.begin()
        result = guard.failed("", 1, token)
        self.assertEqual(result["code"], "install_unverified")
        self.assertFalse(guard.status()["blocked"])

    def test_apple_signin_error_is_returned_without_persisting_pause(self):
        token = guard.begin()
        result = guard.failed("Alert: Could not install app.ipa\\nUnable to sign you in to your Apple Account. Try again later. (-36607)", 1, token)
        self.assertEqual(result["code"], "-36607")
        self.assertEqual(result["reason"], "apple_authentication_unavailable")
        self.assertFalse(guard.status()["blocked"])

    def test_failure_allows_new_launch_without_resume(self):
        token = guard.begin()
        guard.failed("verification failed", 1, token)
        self.assertFalse(guard.status()["blocked"])
        self.assertTrue(guard.begin())

    def test_timeout_releases_reservation_without_pausing(self):
        token = guard.begin()
        result = guard.failed("timed out", 124, token)
        self.assertFalse(result["blocked"])
        self.assertEqual(result["code"], "timeout")
        self.assertFalse(guard.status()["blocked"])

    def test_apple_error_still_wins_over_timeout_text(self):
        token = guard.begin()
        result = guard.failed("Request timed out\nlocked for security reasons (-20209)", 124, token)
        self.assertEqual(result["code"], "-20209")
        self.assertFalse(guard.status()["blocked"])

    def test_job_failure_after_verified_success_does_not_pause(self):
        token = guard.begin()
        guard.succeeded(token)
        # PTY job runner reports a nonzero exit from post-install housekeeping.
        guard.failed("ideviceprovision timed out", 1)
        self.assertFalse(guard.status()["blocked"])

    def test_changing_apple_account_after_failure_is_not_blocked(self):
        token = guard.begin()
        guard.failed("(-20209)", 1, token)
        self.state["APPLE_ID"] = "two@example.com"
        self.assertFalse(guard.status()["blocked"])
        self.assertTrue(guard.begin())

    def test_corrupted_legacy_state_does_not_create_persistent_pause(self):
        guard.FILE.parent.mkdir(parents=True)
        guard.FILE.write_text("{corrupted")
        self.assertFalse(guard.status()["blocked"])
        self.assertTrue(guard.begin())

    def test_app_specific_password_rejected_22406_does_not_block_retries(self):
        token = guard.begin()
        status = guard.failed("Enter the correct password for this Apple Account. (-22406)", 1, token)
        self.assertFalse(status["blocked"])
        self.assertEqual(status["code"], "-22406")
        self.assertEqual(status["reason"], "password_rejected")
        self.assertIn("app-specific password", status["message"])
        self.assertTrue(guard.begin())

    def test_36607_no_lock_inference(self):
        token = guard.begin()
        state = guard.failed("Unable to sign you in to your Apple Account. Try again later. (-36607)", 1, token)
        self.assertEqual(state["code"], "-36607")
        self.assertEqual(state["reason"], "apple_authentication_unavailable")
        self.assertIn("anisette", state["message"])
        self.assertNotIn("locked", state["message"])

    def test_unanswered_verification_is_cancelled_not_failed(self):
        token = guard.begin()
        state = guard.cancelled_2fa_timeout()
        self.assertEqual(state["code"], "2fa_timeout")
        self.assertEqual(state["reason"], "user_cancelled")
        self.assertFalse(state["blocked"])
        self.assertIn("60 seconds", state["message"])
        # Late shell errors cannot recreate a persistent pause.
        guard.failed("AltServer terminated", 143, token)
        self.assertFalse(guard.status()["blocked"])
        self.assertTrue(guard.begin())

    def test_interrupt_does_not_require_manual_resume(self):
        token = guard.begin()
        state = guard.failed("Terminated", 143, token)
        self.assertEqual(state["code"], "interrupted")
        self.assertFalse(state["blocked"])
        self.assertTrue(guard.begin())


if __name__ == "__main__":
    unittest.main()
