"""Profile-only renewal: overlay patcher and AltServer source patch."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
OVERLAY = ROOT / "overlay"
PATCHER = OVERLAY / "patch-profile-only.py"

REFRESH = '''#!/usr/bin/env bash
set -euo pipefail
log() { echo "$*"; }
[[ -r "$IPA_PATH" ]] || exit 1
log "STAGE 3/4: Asking AltServer to sign and reinstall the refreshed app. One 2FA code may be required."
if verify_completed_install; then
  log "OK $msg"; record ok "$msg"
  prune_profiles || log "WARNING: profile pruning failed after a verified install"
  exit 0
fi
n=$(( $(read_fails) + 1 )); echo "$n" > "$FAILS"
exit 1
'''


def run_patcher(checkout):
    return subprocess.run([sys.executable, str(PATCHER), str(checkout), str(OVERLAY)],
                          capture_output=True, text=True)


class ProfileOnlyPatch(unittest.TestCase):
    def make_checkout(self, folder):
        checkout = Path(folder)
        (checkout / "scripts").mkdir()
        (checkout / "altserver").mkdir()
        (checkout / "scripts" / "refresh.sh").write_text(REFRESH)
        return checkout

    def test_patches_refresh_once_and_stays_valid_bash(self):
        with tempfile.TemporaryDirectory() as folder:
            checkout = self.make_checkout(folder)
            for _ in range(2):
                result = run_patcher(checkout)
                self.assertEqual(result.returncode, 0, result.stderr)
            shell = (checkout / "scripts" / "refresh.sh").read_text()
            self.assertEqual(shell.count('export ALTSERVER_PROFILE_ONLY="$installed_cert"'), 1)
            self.assertEqual(shell.count('echo "$IPA_HASH" > "$IPA_HASH_FILE"'), 1)
            self.assertEqual(shell.count(': > "$IPA_HASH_FILE"'), 1)
            # The decision runs before AltServer, the record only after a verified install.
            self.assertLess(shell.index("ALTSERVER_PROFILE_ONLY="), shell.index("STAGE 3/4"))
            self.assertLess(shell.index("if verify_completed_install"),
                            shell.index('echo "$IPA_HASH" > "$IPA_HASH_FILE"'))
            subprocess.run(["bash", "-n", str(checkout / "scripts" / "refresh.sh")], check=True)
            self.assertEqual((checkout / "altserver" / "profile-only.patch").read_bytes(),
                             (OVERLAY / "altserver-profile-only.patch").read_bytes())

    def test_missing_anchor_fails_loudly(self):
        with tempfile.TemporaryDirectory() as folder:
            checkout = self.make_checkout(folder)
            (checkout / "scripts" / "refresh.sh").write_text("#!/usr/bin/env bash\n")
            result = run_patcher(checkout)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("anchors", result.stderr)


class AltServerSourcePatch(unittest.TestCase):
    patch = (OVERLAY / "altserver-profile-only.patch").read_bytes().decode()

    def test_touches_only_expected_files(self):
        files = [line.split(" b/", 1)[1] for line in self.patch.splitlines()
                 if line.startswith("diff --git ")]
        self.assertEqual(files, ["upstream_repo/AltServer/AltServerApp.cpp",
                                 "upstream_repo/AltServer/DeviceManager.cpp"])

    def test_profile_only_requires_matching_certificate(self):
        self.assertIn('getenv("ALTSERVER_PROFILE_ONLY")', self.patch)
        self.assertIn("actual == expected", self.patch)
        self.assertIn("InstallProvisioningProfiles(renewed", self.patch)
        # A mismatch still reaches the normal install.
        self.assertIn("return this->InstallApp(app, device, team, certificate, profiles);", self.patch)

    def test_keep_profiles_also_guards_profile_install(self):
        self.assertIn('else if (getenv("ALTSERVER_KEEP_PROFILES") == NULL)', self.patch)


if __name__ == "__main__":
    unittest.main()
