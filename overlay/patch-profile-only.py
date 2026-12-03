#!/usr/bin/env python3
"""Profile-only renewal: renew provisioning profiles without re-signing or reinstalling.

Adds overlay/altserver-profile-only.patch to the AltServer build (ALTSERVER_PROFILE_ONLY) and
teaches refresh.sh when to use it:

- the app is confirmed installed on the iPhone,
- app.ipa is byte-identical to the IPA of the last verified install (SHA-256),
- the signing certificate of the installed app is on record ($APP_STATE/certificate),
- the run is automatic, bulk, or not forced (a manual forced Re-sign always reinstalls).

AltServer then compares the certificate it reuses with the recorded one. Equal: it installs fresh
profiles only. Different: it re-signs and reinstalls as before, in the same run and sign-in.
A failed profile-only run clears the IPA record, so the next run re-signs and reinstalls.

Run AFTER patch-one-attempt.py and patch-apple-verification.py. Repeatable. Does not touch /data.
"""
from pathlib import Path
import sys

if len(sys.argv) != 3:
    sys.exit("Usage: patch-profile-only.py <sideloop-checkout> <overlay-dir>")
root, overlay = Path(sys.argv[1]), Path(sys.argv[2])

# 1. AltServer source patch; the Dockerfile applies altserver/*.patch in name order.
(root / "altserver" / "profile-only.patch").write_bytes(
    (overlay / "altserver-profile-only.patch").read_bytes())

# 2. refresh.sh
shell = root / "scripts" / "refresh.sh"
source = shell.read_text()


def insert_before(anchor, block, label):
    global source
    if block in source:
        return
    n = source.count(anchor)
    if n != 1:
        sys.exit(f"Profile-only patch {label}: {n} anchors, expected 1")
    source = source.replace(anchor, block + anchor, 1)


DECIDE = '''# SideLoader profile-only renewal: when this exact IPA is already installed, AltServer renews the
# provisioning profiles and skips re-signing and reinstalling (ALTSERVER_PROFILE_ONLY = SHA-1 of
# the installed app's certificate). A missing app, a changed IPA, an unknown certificate or a manual
# forced run always re-signs and reinstalls.
IPA_HASH_FILE="$APP_STATE/ipa_sha256"
IPA_HASH="$(sha256sum "$IPA_PATH" | cut -d' ' -f1)"
unset ALTSERVER_PROFILE_ONLY
installed_cert=""
[[ -r "$CERT" ]] && installed_cert="$(tr -cd '0-9a-f' < "$CERT")"
if [[ "${status:-}" == installed && ${#installed_cert} == 40 && -r "$IPA_HASH_FILE" ]] \\
   && [[ "$(cat "$IPA_HASH_FILE")" == "$IPA_HASH" ]] && (( AUTO || BULK || ! FORCE )); then
  export ALTSERVER_PROFILE_ONLY="$installed_cert"
  log "Profile-only renewal: this IPA is already installed; AltServer renews its provisioning profiles without reinstalling (falls back to a full re-sign if the certificate changed)."
fi
'''
insert_before(
    'log "STAGE 3/4: Asking AltServer to sign and reinstall the refreshed app. One 2FA code may be required."\n',
    DECIDE, "decision before AltServer")

RECORD = '''  # SideLoader profile-only renewal: remember the IPA of this verified install.
  echo "$IPA_HASH" > "$IPA_HASH_FILE"
'''
insert_before('  prune_profiles || log "WARNING: profile pruning failed after a verified install"\n',
              RECORD, "record IPA after verified install")

FAILED = '''if [[ -n "${ALTSERVER_PROFILE_ONLY:-}" ]]; then
  : > "$IPA_HASH_FILE"
  log "Profile-only renewal failed; the next run re-signs and reinstalls the app."
fi
'''
insert_before('n=$(( $(read_fails) + 1 )); echo "$n" > "$FAILS"\n', FAILED, "fallback after failure")

shell.write_text(source)
print("Profile-only renewal patch applied.")
