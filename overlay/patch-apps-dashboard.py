#!/usr/bin/env python3
"""Merge imported IPA and scanned iPhone apps into a single Step 3.

Idempotent overlay for SideLoader's persistent, already patched checkout. Works
AFTER all earlier navigation, signing, responsive and provenance overlays.
Never changes /data or starts an Apple authentication request.
"""
from pathlib import Path
import re
import sys

if len(sys.argv) != 3:
    sys.exit('Usage: patch-apps-dashboard.py <sideloop-checkout> <overlay-dir>')
checkout, overlays = Path(sys.argv[1]), Path(sys.argv[2])
server = checkout / 'sideloop' / 'server.py'
index = checkout / 'sideloop' / 'index.html'
marker = '/* SideLoader unified iPhone Apps step v1 */'
s = server.read_text()
h = index.read_text()


def replace(source, old, new, label):
    if new in source:
        return source
    if source.count(old) != 1:
        sys.exit(f'Apps dashboard patch {label}: expected one anchor, got {source.count(old)}')
    return source.replace(old, new, 1)


# Import beside the upstream module import, which is unique across overlay
# generations. Earlier overlays may legitimately repeat the log_maintenance
# import in old persistent checkouts; its count is not a migration invariant.
# Existing inventory import is accepted wherever it appears in the import block.
if 'from . import device_app_inventory' not in s:
    s = replace(s, 'from . import auth, config, ipa, pairing, store',
                'from . import auth, config, ipa, pairing, store\n'
                'from . import device_app_inventory', 'inventory import')
s = replace(s,
            '    def signing_resume(self, data):',
            '''    def remove_phone_apps(self, data):
        if data.get("acknowledge") is not True:
            raise ValueError("Confirm which iPhone apps will be uninstalled, including their data")
        self.idle()
        udid = self.device({"device": data.get("device", "")})
        if not udid:
            raise ValueError("Select a registered iPhone")
        return device_app_inventory.remove_apps(self, udid, data.get("bundles", []))

    def signing_resume(self, data):''', 'explicit uninstall handler')
# Locate the active routes() and do_GET() structurally. Older builds may
# contain duplicate log route entries from interacting overlays; do not add an
# inventory route per duplicate or rely on the number of log anchors.
def insert_scoped(source, start, end, anchor, addition, present, label, after=False):
    if source.count(start) != 1 or source.count(end) != 1:
        sys.exit(f'Apps dashboard patch {label}: ambiguous handler boundaries')
    a = source.index(start)
    b = source.index(end, a + len(start))
    section = source[a:b]
    if present in section:
        return source
    if section.count(anchor) != 1:
        sys.exit(f'Apps dashboard patch {label}: expected one insertion boundary, got {section.count(anchor)}')
    section = section.replace(anchor, anchor + addition if after else addition + anchor, 1)
    return source[:a] + section + source[b:]


s = insert_scoped(
    s, '    def routes(self):', '\n\ndef handler(app):',
    '        return {\n',
    '            "/api/device/apps/remove": self.remove_phone_apps,\n',
    '"/api/device/apps/remove": self.remove_phone_apps',
    'uninstall POST route', after=True)
s = insert_scoped(
    s, '        def do_GET(self):', '        def do_POST(self):',
    '            self.error(404, "not found")',
    '''            if path == "/api/device/apps":
                udid = app.device({"device": urllib.parse.parse_qs(query).get("device", [""])[0]})
                if not udid:
                    return self.error(400, "Select a registered iPhone")
                try:
                    return self.send(200, device_app_inventory.inventory(udid, include_app_ids=True))
                except (RuntimeError, ValueError) as e:
                    return self.error(409, str(e))
''',
    'if path == "/api/device/apps":',
    'protected read-only inventory GET')

# Migrate the original inventory response in persistent checkouts. The route
# already exists there, so insert_scoped() intentionally leaves its body alone.
# Without this explicit replacement, a rebuilt UI receives no app_ids array.
legacy_inventory_response = 'return self.send(200, {"apps": device_app_inventory.inventory(udid)})'
detailed_inventory_response = 'return self.send(200, device_app_inventory.inventory(udid, include_app_ids=True))'
if legacy_inventory_response in s:
    s = s.replace(legacy_inventory_response, detailed_inventory_response, 1)

if marker not in h:
    step3_start = h.find('${renderSetupStep(3, "Add an IPA"')
    step4_start = h.find('${renderSetupStep(4, "Install on iPhone"', step3_start)
    ending = ', expanded)}'
    if step3_start < 0 or step4_start < 0:
        sys.exit('Apps dashboard patch: cannot locate installed four-step wizard')
    # Accept whitespace variants in the closing expression while keeping
    # each match within its own wizard step.
    closing_pattern = re.compile(r',\s*expanded\s*\)\s*\}')
    footer = h.find('${sideloopCoreCard()}', step4_start)
    if footer < 0:
        sys.exit('Apps dashboard patch: cannot locate wizard footer')
    closing3 = list(closing_pattern.finditer(h, step3_start, step4_start))
    closing4 = list(closing_pattern.finditer(h, step4_start, footer))
    if not closing3 or not closing4:
        sys.exit('Apps dashboard patch: unexpected wizard template closing '
                 f'(step3={len(closing3)}, step4={len(closing4)})')
    step3_end = closing3[-1].end()
    step4_end = closing4[-1].end()
    old3 = h[step3_start:step3_end]
    old4 = h[step4_start:step4_end]
    if ('id="recheck"' not in old4 or 'data-sign=' not in old4 or
            'step-source' not in old3):
        sys.exit('Apps dashboard patch: previous install/import controls differ; refusing migration')
    open3 = old3.find(', `')
    close3 = old3.rfind('`', 0, closing3[-1].start() - step3_start)
    if open3 < 0 or close3 < open3:
        sys.exit('Apps dashboard patch: cannot retain IPA import controls')
    import_body = old3[open3 + 3:close3]
    # Step 3 is now the one always-open Apps view. Imported IPAs are retained
    # below device scanning and selection; the standalone Install step is gone.
    new3 = '''${renderSetupStep(3, "Apps",
  deviceAppScannedFor ? `${deviceAppRows.filter(deviceAppIsSideloaded).length} installed sideloaded app${deviceAppRows.filter(deviceAppIsSideloaded).length === 1 ? "" : "s"}` : "Scan iPhone to view installed apps",
  appReady || deviceAppRows.length > 0,
  `${deviceAppsManager()}
    <div class="device-app-import-label">IMPORT AN IPA / ALTSTORE SOURCES</div>
''' + import_body + '''`, expanded)}'''
    # Remove Step 4 and reuse Step 3's existing import controls. Keeping the
    # original controls prevents regressions in upload, source browsing, etc.
    h = h[:step3_start] + new3 + h[step3_end:step4_start] + h[step4_end:]
    h = replace(h,
                '  const completed = [deviceDone, appleDone, appReady, everyAppInstalled];',
                '  const completed = [deviceDone, appleDone, appReady];', '3-step completion')
    h = replace(h,
                '  const ready = [deviceDone, accountReady, appReady, everyAppInstalled];',
                '  const ready = [deviceDone, accountReady, appReady];', '3-step readiness')
    h = replace(h,
                '  const preferredStep = !deviceDone ? 1 : !accountReady ? 2 : !appReady ? 3 : !everyAppInstalled ? 4 : 0;',
                '  const preferredStep = 3; // The Apps step remains expanded by default.', 'expand Apps')
    h = replace(h,
                'devs.length ? `${esc(devs[0].name)} · ${connectionLabel} · Last checked ${checkedTime}` : `Connect or scan for a device · Last checked ${checkedTime}`',
                'devs.length ? `${esc(devs[0].name)} · ${connectionLabel}` : "Not connected"', 'short connected status')
    step2start = h.find('${renderSetupStep(2, "Apple Account",')
    step2end = h.find(', appleDone, `', step2start)
    if step2start < 0 or step2end < 0 or step2end-step2start > 1200:
        sys.exit('Apps dashboard patch: cannot locate Apple status subtitle')
    h = h[:step2start] + '${renderSetupStep(2, "Apple Account", appleDone ? "Verified" : c.apple_id && c.has_password ? (appleInfo.state === "failed" ? "Sign-in failed" : "Saved · unverified") : "Not configured"' + h[step2end:]
    # Drop the big developer-build cards. Preserve the underlying functions so
    # older repeat-build migrations remain idempotent after this overlay.
    h = replace(h,
                '  ${sideloopCoreCard()}\n  ${altserverBackendCard()}',
                '  ${sideLoaderVersionStrip()}', 'replace full build provenance cards')
    h = replace(h, 'function settingsView() {',
                ((overlays / 'apps-dashboard-ui.js').read_text() + '\n' +
                 (overlays / 'screen-flow-ui.js').read_text()).rstrip('\n') +
                '\nfunction settingsView() {', 'apps manager helper')
    h = replace(h,
                '  on("reload", "onclick", loadLogs);',
                '  on("reload", "onclick", loadLogs);\n' +
                (overlays / 'apps-dashboard-wire.js').read_text().rstrip('\n'),
                'apps manager events')
    css = (overlays / 'apps-dashboard.css').read_text()
    h = replace(h, '</style>', css + '\n</style>', 'compact responsive styling')

# Refresh Apps manager code inside a persistent, already unified dashboard.
# Without this migration, the marker above skips the new UI on future builds.
else:
    current_ui = ((overlays / 'apps-dashboard-ui.js').read_text() + '\n' +
                  (overlays / 'screen-flow-ui.js').read_text())
    start = h.find(marker)
    end = h.find('\nfunction settingsView() {', start)
    if start < 0 or end < 0 or h.count(marker) != 1:
        sys.exit('Apps dashboard patch: cannot safely refresh existing Apps helper')
    previous_ui = h[start:end].rstrip('\n')
    if 'function deviceAppsManager()' not in previous_ui:
        sys.exit('Apps dashboard patch: unrecognized existing Apps helper')
    h = h[:start] + current_ui.rstrip('\n') + h[end:]

    # Refresh ALL Apps handlers on repeated builds, not only the filter.
    # Source imports and confirmation actions must not leave older handlers
    # behind in the ignored, persistent upstream checkout.
    # Older checkouts lack the marker and hold one stale copy of the remote
    # handlers per past rebuild; start at the first so all are replaced.
    wire_start = ('  /* SideLoader Apps events v1 */',
                  '  on("sideloader-remote-refresh", "onclick"',
                  '  on("sideloader-compact-altserver-check", "onclick", () => {')
    wire_end = '  for (const id of ["auto", "auto2"])'
    ws = min((at for at in map(h.find, wire_start) if at >= 0), default=-1)
    we = h.find(wire_end, ws)
    if ws >= 0 and we < 0:
        # Minimal test fixtures have no auto-renew handlers after this group.
        # The next unindented brace is the end of wire(), not an event.
        boundary = h.find('\n}', ws)
        if boundary >= 0:
            we = boundary + 1
    if ws < 0 or we < 0 or we <= ws:
        sys.exit('Apps dashboard patch: cannot safely migrate event handlers')
    h = h[:ws] + (overlays / 'apps-dashboard-wire.js').read_text().rstrip('\n') + '\n' + h[we:]
    # Refresh the complete Apps stylesheet on every build. Older repeat builds
    # refreshed the helper JavaScript but left stale CSS, causing giant rows,
    # tiny text and the retired IPA block to remain visible.
    css = (overlays / 'apps-dashboard.css').read_text().rstrip()
    css_start = h.find('/* SideLoader compact Apps manager and version corners */')
    css_end = h.find('/* SideLoader in-page workflow v1', css_start)
    if css_end < 0:
        css_end = h.find('</style>', css_start)
    if css_start < 0 or css_end < 0 or css_end <= css_start:
        sys.exit('Apps dashboard patch: cannot safely refresh existing Apps CSS')
    h = h[:css_start] + css + '\n\n' + h[css_end:]

# The System row now holds both version cards, and the Apps toolbar holds
# auto-renew. Drop the separate copies left in the page template.
h = h.replace('  ${sideLoaderVersionStrip()}\n  ${sideloopCoreCard()}\n  ${altserverBackendCard()}\n',
              '  ${sideLoaderVersionStrip()}\n', 1)
h = re.sub(r'  <div class="setup-heading">SETTINGS · OPTIONAL</div>\n'
           r'  <div class="sect renewal-settings">.*?\n  </div>\n', '', h, count=1, flags=re.S)
h = h.replace('devs.length ? `${esc(devs[0].name)} · ${connectionLabel}` : "Not connected"',
              'devs.length ? slDeviceSummary(devs) : "Not connected"', 1)

# Keep the Step 3 summary about installed phone apps, not stored IPA files.
old_apps_caption = '''deviceAppRows.length ? `${deviceAppRows.length} installed on iPhone` :
    apps.length ? `${apps.length} IPA${apps.length === 1 ? "" : "s"} imported · scan iPhone` : "Scan your iPhone or import an IPA"'''
new_apps_caption = '''deviceAppScannedFor ? `${deviceAppRows.filter(deviceAppIsSideloaded).length} installed sideloaded app${deviceAppRows.filter(deviceAppIsSideloaded).length === 1 ? "" : "s"}` : "Scan iPhone to view installed apps"'''
if old_apps_caption in h:
    h = h.replace(old_apps_caption, new_apps_caption, 1)

# Route every install through the existing job sheet, even if Apple rejects it
# before the ordinary 1.5-second polling interval. Sources carries its job ID
# in sessionStorage during the same-tab navigation back to Apps.
old_start = 'function startJob(path, body={}) { return act(async () => { const r = await api(path, {json: body}); if (r.job) watched.add(r.job); }); }'
new_start = '''async function startJob(path, body={}) {
  try {
    const r = await api(path, {json:body});
    if (!r.job) throw new Error("Install did not return a signing job");
    watched.add(r.job);
    dismissedJob = null;
    await refresh();
    if (S.job?.id === r.job) {
      await pullJob();
      render();
      renderSheet();
    } else {
      await poll();
    }
  } catch (e) {
    // A signing lock or setup error must be shown, not lost in a toast.
    window.alert("Installation was not started: " + e.message);
    await poll();
  }
}'''
if old_start in h:
    h = h.replace(old_start, new_start, 1)
elif new_start not in h:
    # Newer builds intentionally route the same job into an in-page screen.
    if 'function startJob(path, body={}) { return slStartJob(path, body); }' not in h:
        sys.exit('Apps dashboard patch: unrecognized install job launcher')

# Boot can occur after a Sources installation has already finished, so the
# completed job must still be watched to show its result.
old_boot = '  await refresh();\n  if (!S.configured) view = "apps";'
handoff_boot = '''  let pendingSourceJob = null;
  try {
    pendingSourceJob = sessionStorage.getItem("sideloaderPendingJob");
    sessionStorage.removeItem("sideloaderPendingJob");
  } catch {}
  if (pendingSourceJob) {
    watched.add(pendingSourceJob);
    dismissedJob = null;
    view = "apps";
  }
  if (!S.configured) view = "apps";'''
new_boot = '  await refresh();\n' + handoff_boot
screen_flow_boot = (
    '  await refresh();\n'
    '  if (S.job?.running && S.job.kind === "refresh" && !slFlow) slFlow = {mode:"job",jobId:S.job.id,title:S.job.title};\n'
    + handoff_boot
)
if old_boot in h:
    h = h.replace(old_boot, new_boot, 1)
elif new_boot not in h and screen_flow_boot not in h:
    sys.exit('Apps dashboard patch: unrecognized boot method for Sources handoff')

# Load source apps automatically after authentication; keep Sources as a
# list manager and put every IPA import/install action in Apps Step 3.
boot_start = h.find('async function boot() {')
boot_end = h.find('\nfunction renderAuth(', boot_start)
if boot_start < 0 or boot_end < 0:
    sys.exit('Apps dashboard patch: cannot find authenticated boot')
boot = h[boot_start:boot_end]
load_catalog = '  if (!sourceCatalogLoaded && !sourceCatalogBusy) loadSourceCatalog();'
if load_catalog not in boot:
    if boot.count('  render(); poll();') != 1:
        sys.exit('Apps dashboard patch: cannot wire source catalog boot')
    boot = boot.replace('  render(); poll();', '  render(); poll();\n' + load_catalog, 1)
    h = h[:boot_start] + boot + h[boot_end:]

# Populate installed apps immediately on page load. This is a read-only phone
# inventory/profile scan and does not contact Apple or start signing.
boot_start = h.find('async function boot() {')
boot_end = h.find('\nfunction renderAuth(', boot_start)
boot = h[boot_start:boot_end]
old_auto_scan = '  if (!deviceAppScannedFor && !deviceAppBusy && (S.registered || []).length) scanDeviceApps(slPreferredDevice().udid);'
auto_scan = '  if (!deviceAppScannedFor && !deviceAppBusy && slPreferredDevice()?.live?.reachable) scanDeviceApps(slPreferredDevice().udid);'
# An older build scanned the first registered phone even while it was away.
boot = boot.replace('  if (!deviceAppScannedFor && !deviceAppBusy && (S.registered || []).length) '
                    'scanDeviceApps((S.registered || [])[0].udid);\n', '')
if old_auto_scan in boot:
    boot = boot.replace(old_auto_scan, auto_scan, 1)
if auto_scan not in boot:
    if load_catalog not in boot:
        sys.exit('Apps dashboard patch: source catalog boot hook missing before auto scan')
    boot = boot.replace(load_catalog, load_catalog + '\n' + auto_scan, 1)
h = h[:boot_start] + boot + h[boot_end:]

# Only commit when ALL validation and transformations succeed.
server.write_text(s)
index.write_text(h)
(checkout / 'sideloop' / 'device_app_inventory.py').write_bytes(
    (overlays / 'device_app_inventory.py').read_bytes())
print('Unified three-step Apps dashboard, iPhone inventory and compact version status applied (repeatable).')
