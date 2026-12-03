#!/usr/bin/env python3
"""Add one-failure signing circuit breaker, persistent status, and progress."""
from pathlib import Path
import sys
if len(sys.argv) != 3:
    sys.exit("Usage: patch-retry-guard.py <checkout> <overlay-dir>")
root, overlays = Path(sys.argv[1]), Path(sys.argv[2])
pkg = root / "sideloop"
(pkg / "retry_guard.py").write_bytes((overlays / "retry_guard.py").read_bytes())

def replace(path, before, after, name):
    s = path.read_text()
    if after in s:
        return
    count = s.count(before)
    if count != 1:
        sys.exit(f"Signing safety patch {name}: expected 1 anchor, got {count}")
    path.write_text(s.replace(before, after, 1))

server = pkg / "server.py"
replace(server,
    "from .account import forget_account",
    "from .account import forget_account\nfrom . import retry_guard",
    "server import")
replace(server,
    '            "job": self.jobs.current.view() if self.jobs.current else None,',
    '            "job": self.jobs.current.view() if self.jobs.current else None,\n'
    '            "signing_guard": retry_guard.status(),',
    "server state")

# Keep the guard at the method boundary so every signing backend is covered.
# The remote-server overlay runs later and inserts its branch immediately after
# this definition. On a persistent checkout that newer branch is already here,
# so the original adjacent ``if not configured()`` anchor no longer exists.
server_source = server.read_text()
refresh_start = '    def refresh(self, data):\n'
if server_source.count(refresh_start) != 1:
    sys.exit(f"Signing safety patch manual install preflight: expected 1 refresh method, got {server_source.count(refresh_start)}")
start = server_source.index(refresh_start)
end = server_source.find('\n    def ', start + len(refresh_start))
if end < 0:
    end = len(server_source)
refresh_block = server_source[start:end]
guard_line = '        retry_guard.assert_allowed()\n'
guard_count = refresh_block.count(guard_line)
if guard_count > 1:
    sys.exit(f"Signing safety patch manual install preflight: expected at most 1 guard, got {guard_count}")
if guard_count == 1:
    refresh_block = refresh_block.replace(guard_line, '', 1)
elif '        if not configured():\n' not in refresh_block:
    sys.exit("Signing safety patch manual install preflight: no recognized insertion anchor")
refresh_block = refresh_block.replace(refresh_start, refresh_start + guard_line, 1)
server.write_text(server_source[:start] + refresh_block + server_source[end:])
replace(server,
    '    def recheck(self, data):',
    '    def signing_resume(self, data):\n'
    '        self.idle()\n'
    '        if not data.get("acknowledge"):\n'
    '            raise ValueError("confirm that you reviewed the signing failure")\n'
    '        return retry_guard.resume()\n\n'
    '    def recheck(self, data):',
    "explicit resume")
replace(server,
    '            "/api/refresh": self.refresh,',
    '            "/api/refresh": self.refresh,\n'
    '            "/api/signing/resume": self.signing_resume,',
    "resume route")
watcher = pkg / "watcher.py"
watcher_source = watcher.read_text()
# Earlier builds installed a watcher with only the RENEW_BEFORE_SECONDS line.
canonical_watcher = ("# SideLoader canonical watcher" in watcher_source
                     or "RENEW_BEFORE_SECONDS = " in watcher_source)
if not canonical_watcher:
    replace(watcher,
        "from . import config, store",
        "from . import config, store, retry_guard",
        "watcher import")
    replace(watcher,
        '            job = self.jobs.claim_auto()',
        '''            # Never retry failed Apple signing automatically.
            if retry_guard.status().get("blocked"):
                with self.lock:
                    self.queue.clear()
                self.schedule()
                continue
            job = self.jobs.claim_auto()''',
        "watcher safety")
jobs = pkg / "jobs.py"
replace(jobs,
    '    job.rc = os.waitstatus_to_exitcode(status)\n    if job.partial.strip():\n        job.say("")',
    '''    job.rc = os.waitstatus_to_exitcode(status)
    if job.partial.strip():
        job.say("")
    # Interactive PTY output is not captured by the shell's temporary log.
    # Refine a generic failure with the actual AltServer error after exit.
    if job.rc and argv and argv[0] == "refresh.sh" and "--recheck" not in argv:
        from . import retry_guard
        retry_guard.failed("\\n".join(job.lines[-100:]), job.rc)''',
    "PTY error classification")
shell = root / "scripts" / "refresh.sh"
# Later overlays insert lines inside these blocks (Apple Account log, token
# argument), so "after in source" stops matching on the next build and the
# block was re-inserted every time. Detect each block by its own line.
_shell_text = shell.read_text()
if 'STAGE 1/4: Checking signing safety lock' not in _shell_text:
  replace(shell,
    'log "signing and installing $(basename "$IPA_PATH") on $DEVICE_UDID"',
    '''log "STAGE 1/4: Checking signing safety lock. No Apple request has been sent."
if ! python3 -m sideloop.retry_guard check; then
  log "STOPPED: a previous signing attempt failed; review Activity and explicitly resume before retrying."
  record blocked "signing paused after a failed attempt"
  exit 73
fi
log "STAGE 2/4: iPhone reachable and IPA ready. Preparing Apple developer signing."
log "STAGE 3/4: Asking AltServer to sign and install. One 2FA code may be required."
log "signing and installing $(basename "$IPA_PATH") on $DEVICE_UDID"''',
    "signing stages")
# patch-one-attempt.py later upgrades this block to retry only the local iOS
# inventory/profile checks. A repeat build must accept that newer form instead
# of demanding the original one-line condition again.
_shell_text = shell.read_text()
stage_four = 'log "STAGE 4/4:'
if stage_four not in _shell_text:
  replace(shell,
      'if (( rc == 0 )) && [[ "$(app_state)" == installed ]] && stamp_success; then',
      'log "STAGE 4/4: AltServer exited $rc; checking the installed app and provisioning profile."\n'
      'if (( rc == 0 )) && [[ "$(app_state)" == installed ]] && stamp_success; then',
      "installation verification")
else:
  supported_verification = (
      'if (( rc == 0 )) && [[ "$(app_state)" == installed ]] && stamp_success; then'
      in _shell_text
      or 'if (( rc == 0 )) && verify_completed_install; then' in _shell_text
      or 'if verify_completed_install; then' in _shell_text
  )
  if _shell_text.count(stage_four) != 1 or not supported_verification:
    sys.exit("Signing safety patch installation verification: unrecognized existing STAGE 4 block")
if 'python3 -m sideloop.retry_guard failed "$out"' not in _shell_text:
  replace(shell,
    'n=$(( $(read_fails) + 1 )); echo "$n" > "$FAILS"',
    '''# Record a classified result and release the active-run reservation.
# Never save raw authentication output.
python3 -m sideloop.retry_guard failed "$out" "$rc" || true
n=$(( $(read_fails) + 1 )); echo "$n" > "$FAILS"''',
    "persist stop on failure")
index = pkg / "index.html"
# Remove the retired persistent-pause UI from new and repeat builds. An active
# attempt is represented by the ordinary job/Activity progress UI; it is not a
# failure and must never be labelled "paused" or offer a resume control.
page = index.read_text()
banner_start = page.find('return `${S.signing_guard?.blocked')
content_start = page.find('${settingsView()}${autoCard}${issues.map(', banner_start)
if banner_start >= 0:
    if content_start < 0:
        sys.exit("Signing concurrency migration: cannot locate end of retired pause banner")
    page = page[:banner_start] + 'return `' + page[content_start:]

resume_wiring = '''  if (S.signing_guard?.blocked) {
    root.querySelectorAll("[data-sign], #signall").forEach(b => b.disabled = true);
  }
  on("sideloader-resume", "onclick", () => {
    if (!window.confirm("Resume only after resolving the failure. One new signing attempt will be allowed; another failure pauses signing again. Continue?")) return;
    act(() => api("/api/signing/resume", {json:{acknowledge:true}}), "Signing resumed; one new attempt permitted");
  });
'''
page = page.replace(resume_wiring, '', 1)
index.write_text(page)

print("Signing concurrency guard applied; failed attempts do not pause later runs.")
