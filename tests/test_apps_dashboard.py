import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PATCH = ROOT/'overlay'/'patch-apps-dashboard.py'
SERVER = '''from . import auth, config, ipa, pairing, store
from . import log_maintenance
class App:
    def signing_resume(self, data):
        return {}
    def routes(self):
        return {
            "/api/logs/clear": self.clear_activity_logs,
        }


def handler(app):
    class Handler:
        def do_GET(self):
            path, _, query = self.path.partition("?")
            if not self.authed():
                return self.error(401, "sign in first")
            if path == "/api/logs":
                return self.send(200, app.logs())
            self.error(404, "not found")

        def do_POST(self):
            pass
'''

PAGE = '''<html><head><style>body{color:blue}</style></head><body><script>
const setupChoice = null;
async function boot() {
  await refresh();
  if (!S.configured) view = "apps";
  render(); poll();
}
function renderAuth(first) {}
function sideloopCoreCard(){return 'core';}
function altserverBackendCard(){return 'backend';}
function settingsView() {
  const completed = [deviceDone, appleDone, appReady, everyAppInstalled];
  const ready = [deviceDone, accountReady, appReady, everyAppInstalled];
  const preferredStep = !deviceDone ? 1 : !accountReady ? 2 : !appReady ? 3 : !everyAppInstalled ? 4 : 0;
  const expanded = setupChoice === null ? preferredStep : setupChoice;
  return `
    ${renderSetupStep(1, "Connect your iPhone", devs.length ? `${esc(devs[0].name)} · ${connectionLabel} · Last checked ${checkedTime}` : `Connect or scan for a device · Last checked ${checkedTime}`, deviceDone, `<p>device</p>`, expanded)}
    ${renderSetupStep(2, "Apple Account", appleDone ? `Verified by successful install · ${new Date(appleInfo.verified_at * 1000).toLocaleString()}` : c.apple_id && c.has_password ? (appleInfo.state === "failed" ? `Apple authentication failed (${appleInfo.code || "unknown"}) · retry paused` : "Credentials saved · Apple sign-in not yet verified") : "Enter account and password", appleDone, `<p>credentials</p>`, expanded)}
    ${renderSetupStep(3, "Add an IPA", appReady ? `${apps.length} IPA${apps.length === 1 ? "" : "s"} saved · continue to Step 4 to install` : "Import an IPA or browse Sources; no installation yet", appReady, `<div class="drop">Import IPA</div><div class="step-source">Browse sources</div>`, expanded)}
    ${renderSetupStep(4, "Install on iPhone",
      !appReady ? "Add an IPA in Step 3 first" : "Ready for manual installation",
      everyAppInstalled,
      `<div class="list"><button data-sign="${esc(a.id)}">Install</button>
      <button type="button" id="recheck">Check</button></div>`, expanded)}
  ${sideloopCoreCard()}
  ${altserverBackendCard()}
  `;
}
function startJob(path, body={}) { return act(async () => { const r = await api(path, {json: body}); if (r.job) watched.add(r.job); }); }
function wire() {
  const on = (name,event,fun)=>{};
  on("reload", "onclick", loadLogs);
}
</script></body></html>
'''

class DashboardPatchTests(unittest.TestCase):
    def setup(self, tmp):
        p = pathlib.Path(tmp)/'sideloop'
        p.mkdir()
        (p/'server.py').write_text(SERVER)
        (p/'index.html').write_text(PAGE)
        return p

    def run_patch(self, tmp):
        return subprocess.run([sys.executable,str(PATCH),tmp,str(ROOT/'overlay')], capture_output=True,text=True)

    def test_merges_ipa_and_install_into_one_apps_step(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=self.setup(tmp)
            a=self.run_patch(tmp)
            self.assertEqual(a.returncode,0,a.stderr+a.stdout)
            ui=(p/'index.html').read_text()
            self.assertIn('renderSetupStep(3, "Apps"',ui)
            self.assertNotIn('renderSetupStep(4, "Install on iPhone"',ui)
            self.assertIn('deviceAppsManager()',ui)
            self.assertIn('Import IPA',ui)
            self.assertIn('sideLoaderVersionStrip()',ui)
            self.assertNotIn('${sideloopCoreCard()}',ui)
            self.assertNotIn('${altserverBackendCard()}',ui)
            self.assertIn('data-device-app-remove',ui)
            self.assertIn('id="sl-system"',ui)
            self.assertNotIn('id="sideloader-altserver-updates"',ui)
            self.assertIn('const preferredStep = 3;',ui)
            self.assertIn('not([open])',ui)
            server=(p/'server.py').read_text()
            self.assertIn('"/api/device/apps/remove": self.remove_phone_apps',server)
            self.assertIn('"/api/device/apps":',server)
            self.assertIn('app.device({"device":',server)
            self.assertTrue((p/'device_app_inventory.py').exists())
            b=self.run_patch(tmp)
            self.assertEqual(b.returncode,0,b.stderr+b.stdout)
            self.assertEqual(ui,(p/'index.html').read_text())
            self.assertEqual(server,(p/'server.py').read_text())


    def test_persistent_checkout_with_repeated_log_imports(self):
        # Reproduces real-world build failure: the log maintenance import
        # appeared three times, but the upstream base import stayed unique.
        with tempfile.TemporaryDirectory() as tmp:
            p=self.setup(tmp)
            prior=SERVER.replace('from . import log_maintenance',
                                 '\n'.join(['from . import log_maintenance']*3))
            self.assertEqual(prior.count('from . import log_maintenance'),3)
            (p/'server.py').write_text(prior)
            first=self.run_patch(tmp)
            self.assertEqual(first.returncode,0,first.stderr+first.stdout)
            server=(p/'server.py').read_text()
            ui=(p/'index.html').read_text()
            self.assertEqual(server.count('from . import device_app_inventory'),1)
            self.assertIn('renderSetupStep(3, "Apps"',ui)
            again=self.run_patch(tmp)
            self.assertEqual(again.returncode,0,again.stderr+again.stdout)
            self.assertEqual(server,(p/'server.py').read_text())
            self.assertEqual(ui,(p/'index.html').read_text())

    def test_repeat_build_migrates_inventory_route_to_return_app_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=self.setup(tmp)
            first=self.run_patch(tmp)
            self.assertEqual(first.returncode,0,first.stderr+first.stdout)
            server=(p/'server.py').read_text()
            detailed='return self.send(200, device_app_inventory.inventory(udid, include_app_ids=True))'
            legacy='return self.send(200, {"apps": device_app_inventory.inventory(udid)})'
            self.assertIn(detailed,server)
            (p/'server.py').write_text(server.replace(detailed,legacy,1))
            second=self.run_patch(tmp)
            self.assertEqual(second.returncode,0,second.stderr+second.stdout)
            migrated=(p/'server.py').read_text()
            self.assertIn(detailed,migrated)
            self.assertNotIn(legacy,migrated)

    def test_wizard_closing_with_extra_whitespace(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = self.setup(tmp)
            altered = PAGE.replace(', expanded)}', ',  expanded  ) }')
            (p/'index.html').write_text(altered)
            out = self.run_patch(tmp)
            self.assertEqual(out.returncode, 0, out.stderr + out.stdout)
            self.assertIn('renderSetupStep(3, "Apps"', (p/'index.html').read_text())

    def test_repeated_log_routes_migrate_once_and_stay_stable(self):
        # Old versions accidentally generated several route entries in the
        # same dictionary and GET handler. Only one new endpoint is needed.
        for copies in (3, 4, 5, 10):
            with self.subTest(copies=copies), tempfile.TemporaryDirectory() as tmp:
                p = self.setup(tmp)
                route = '            "/api/logs/clear": self.clear_activity_logs,'
                log_get = '            if path == "/api/logs":\n                return self.send(200, app.logs())'
                src = SERVER.replace(route, '\n'.join([route] * copies))
                src = src.replace(log_get, '\n'.join([log_get] * copies))
                (p/'server.py').write_text(src)
                first = self.run_patch(tmp)
                self.assertEqual(first.returncode, 0, first.stderr + first.stdout)
                after = (p/'server.py').read_text()
                self.assertEqual(after.count('"/api/logs/clear": self.clear_activity_logs'), copies)
                self.assertEqual(after.count('"/api/device/apps/remove": self.remove_phone_apps'), 1)
                self.assertEqual(after.count('if path == "/api/device/apps":'), 1)
                import py_compile
                py_compile.compile(str(p/'server.py'), doraise=True)
                again = self.run_patch(tmp)
                self.assertEqual(again.returncode, 0, again.stderr + again.stdout)
                self.assertEqual((p/'server.py').read_text(), after)

    def test_unknown_get_handler_fails_without_partial_server_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = self.setup(tmp)
            invalid = SERVER.replace('            self.error(404, "not found")', '')
            (p/'server.py').write_text(invalid)
            out = self.run_patch(tmp)
            self.assertNotEqual(out.returncode, 0)
            self.assertIn('protected read-only inventory GET', out.stderr)
            self.assertEqual((p/'server.py').read_text(), invalid)
            self.assertEqual((p/'index.html').read_text(), PAGE)

    def test_wizard_step_closing_whitespace_variants(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = self.setup(tmp)
            (p/'index.html').write_text(PAGE.replace(', expanded)}', ',  expanded  ) }'))
            result = self.run_patch(tmp)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.assertIn('renderSetupStep(3, "Apps"', (p/'index.html').read_text())
            again = self.run_patch(tmp)
            self.assertEqual(again.returncode, 0, again.stderr + again.stdout)

    def test_existing_inventory_import_in_other_position_is_not_duplicated(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=self.setup(tmp)
            (p/'server.py').write_text(SERVER.replace(
                'from . import log_maintenance',
                'from . import device_app_inventory\nfrom . import log_maintenance'))
            out=self.run_patch(tmp)
            self.assertEqual(out.returncode,0,out.stderr+out.stdout)
            self.assertEqual((p/'server.py').read_text().count(
                'from . import device_app_inventory'),1)

    def test_ambiguous_upstream_import_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=self.setup(tmp)
            bad=SERVER.replace('from . import auth, config, ipa, pairing, store',
                               'from . import auth, config')
            (p/'server.py').write_text(bad)
            result=self.run_patch(tmp)
            self.assertNotEqual(result.returncode,0)
            self.assertIn('inventory import',result.stderr)
            self.assertEqual((p/'server.py').read_text(),bad)
            self.assertEqual((p/'index.html').read_text(),PAGE)

    def test_fail_closed_on_unrecognized_step(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=self.setup(tmp)
            (p/'index.html').write_text(PAGE.replace('renderSetupStep(4, "Install on iPhone"', 'renderSetupStep(4, "Unknown"'))
            a=self.run_patch(tmp)
            self.assertNotEqual(a.returncode,0)
            self.assertEqual((p/'server.py').read_text(),SERVER)

    def test_install_click_uses_in_page_signing_lock_screen(self):
        ui=(ROOT/'overlay'/'apps-dashboard-ui.js').read_text()
        flow=(ROOT/'overlay'/'screen-flow-ui.js').read_text()
        self.assertIn('slInstall(app, udid, installed);',ui)
        self.assertIn('S.signing_guard?.blocked?"paused":"confirm"',flow)
        self.assertIn('No new Apple request was started',flow)
        self.assertNotIn('window.alert(',ui)
        self.assertNotIn('window.confirm(',ui)
        self.assertNotIn('Boolean(row.managed) && blocked',ui)

    def test_altserver_team_suffix_matches_saved_ipa_without_changing_removal_id(self):
        ui=(ROOT/'overlay'/'apps-dashboard-ui.js').read_text()
        wire=(ROOT/'overlay'/'apps-dashboard-wire.js').read_text()
        self.assertIn('/^[A-Z0-9]{10}$/.test', ui)
        self.assertIn('deviceBundleMatches(row.bundle_id, app.bundle_id)', ui)
        self.assertIn('row.managed?.bundle_id || row.bundle_id', ui)
        self.assertIn('deviceBundleMatches(row.bundle_id, app.bundle_id)', wire)

    def test_managed_installed_app_can_be_uninstalled_from_iphone(self):
        ui=(ROOT/'overlay'/'apps-dashboard-ui.js').read_text()
        wire=(ROOT/'overlay'/'apps-dashboard-wire.js').read_text()
        flow=(ROOT/'overlay'/'screen-flow-ui.js').read_text()
        self.assertIn('data-device-app-remove="${esc(row.bundle_id)}"', ui)
        self.assertIn('>Uninstall</button>', ui)
        self.assertIn('root.querySelectorAll("[data-device-app-remove]")', wire)
        self.assertIn('slRemoveApps(slPhoneOf(button), [button.dataset.deviceAppRemove])', wire)
        self.assertIn('These apps and their on-device data may be deleted', flow)
        self.assertIn('/api/device/apps/remove', flow)

    def test_apps_manager_shows_signing_days_remaining(self):
        ui=(ROOT/'overlay'/'apps-dashboard-ui.js').read_text()
        css=(ROOT/'overlay'/'apps-dashboard.css').read_text()
        self.assertIn('function signingDaysLeft(target, scannedExpiry=0)', ui)
        self.assertIn('Math.floor(seconds / 86400)', ui)
        self.assertIn('${days}d ${hours}h remaining', ui)
        self.assertIn('function signingExpiryText(target, scannedExpiry=0)', ui)
        self.assertIn('Expires ${new Date(expiry * 1000).toLocaleString', ui)
        self.assertIn('function sideLoaderAppIdPanel(rows, udid)', ui)
        self.assertIn('Expiring within 6 days', ui)
        self.assertIn('Next expiration', ui)
        self.assertIn('Apple account quota unavailable', ui)
        self.assertLess(ui.index('<div class="list sl-app-list">'),
                        ui.index('${rows.length ? sideLoaderAppIdPanel(rows, udid) : ""}'))
        self.assertIn('.sl-app-update-hint {color:var(--red)!important', css)
        self.assertIn('.sl-update-badge {background:var(--red)', css)

    def test_full_installed_app_inventory_opens_with_exports(self):
        ui=(ROOT/'overlay'/'apps-dashboard-ui.js').read_text()
        wire=(ROOT/'overlay'/'apps-dashboard-wire.js').read_text()
        self.assertIn('id="sideloader-all-installed-apps"',ui)
        self.assertIn('function slOpenInstalledApps()',ui)
        self.assertIn('window.open("", "_blank")',ui)
        self.assertIn('Export JSON',ui)
        self.assertIn('Export CSV',ui)
        self.assertIn('Copy for Claude / Codex',ui)
        self.assertIn('Last used',ui)
        self.assertIn('Data stored',ui)
        self.assertIn('Total storage',ui)
        self.assertIn('inventory_observed_at',ui)
        self.assertIn('data-column-filter=',ui)
        self.assertIn('function columnValues(x)',ui)
        self.assertIn("querySelectorAll('[data-column-filter]')",ui)
        self.assertIn('on("sideloader-all-installed-apps", "onclick", slOpenInstalledApps)',wire)

    def test_resign_all_starts_background_job_without_confirmation(self):
        ui=(ROOT/'overlay'/'apps-dashboard-ui.js').read_text()
        wire=(ROOT/'overlay'/'apps-dashboard-wire.js').read_text()
        flow=(ROOT/'overlay'/'screen-flow-ui.js').read_text()
        self.assertIn('data-resign-all', ui)
        self.assertIn('slStartBackgroundResignAll(slPhoneOf(button))', wire)
        self.assertIn('async function slStartBackgroundResignAll(udid)', flow)
        self.assertIn('json:{device:udid,force:true}', flow)
        self.assertIn('Re-sign all started in the background', flow)
        background = flow[flow.index('async function slStartBackgroundResignAll'):flow.index('async function slAcceptInstall')]
        self.assertNotIn('confirm', background.lower())
        self.assertIn('row.signing_expiry', ui)
        self.assertIn('class="sl-installed-main"', ui)

    def test_reinstall_latest_starts_without_second_confirmation(self):
        ui=(ROOT/'overlay'/'apps-dashboard-ui.js').read_text()
        flow=(ROOT/'overlay'/'screen-flow-ui.js').read_text()
        self.assertIn('if (imported && chosen && reinstallLatest)', ui)
        self.assertIn('await slStartQuietInstall(imported, chosen.udid)', ui)
        self.assertIn('async function slStartQuietInstall(app,udid)', flow)
        quiet = flow[flow.index('async function slStartQuietInstall'):flow.index('async function slAcceptInstall')]
        self.assertIn('api("/api/refresh",{json:{app:app.id,device:udid,force:true}})', quiet)
        self.assertNotIn('slScreen("job"', quiet)
        self.assertIn('Activity will open only if attention is needed', quiet)
        reinstall = ui[ui.index('async function importSourceApp'):ui.index('// Not every sideloaded app')]
        self.assertNotIn('singleAppSigning(imported, chosen.udid, installed || reinstallLatest)', reinstall)

    def test_installed_app_can_resign_from_exact_matching_source(self):
        ui=(ROOT/'overlay'/'apps-dashboard-ui.js').read_text()
        wire=(ROOT/'overlay'/'apps-dashboard-wire.js').read_text()
        self.assertIn('const sourceMatch = sourceCatalog.find', ui)
        self.assertIn('data-device-source-action', ui)
        self.assertIn('importSourceApp(selected, true, false, slPhoneOf(button))', wire)

    def test_unique_same_name_bundle_change_is_one_installed_row(self):
        ui=(ROOT/'overlay'/'apps-dashboard-ui.js').read_text()
        self.assertIn('function relatedSavedApp(deviceRow, savedApps)', ui)
        self.assertIn('matches.length === 1 ? matches[0] : null', ui)
        self.assertIn('(row.managed || row.relatedManaged)?.bundle_id', ui)
        self.assertIn('saved IPA uses different bundle ID', ui)

    def test_step3_source_catalog_and_device_verification(self):
        ui=(ROOT/'overlay'/'apps-dashboard-ui.js').read_text()
        wire=(ROOT/'overlay'/'apps-dashboard-wire.js').read_text()
        patch=(ROOT/'overlay'/'patch-apps-dashboard.py').read_text()
        sources=(ROOT/'overlay'/'sources.html').read_text()
        self.assertIn('async function loadSourceCatalog()',ui)
        self.assertIn('install_now:false',ui)
        self.assertIn('${catalogMarkup}',ui)
        self.assertIn('target?.installation?.state === "installed"',ui)
        self.assertIn('class="sl-signing-days"',ui)
        self.assertIn('id="sideloader-add-app"',ui)
        self.assertIn('id="sideloader-import-ipa"',ui)
        self.assertIn('on("sideloader-add-app", "onclick"',wire)
        self.assertIn('data-source-app',wire)
        self.assertIn('loadSourceCatalog();',patch)
        self.assertIn('slPreferredDevice()?.live?.reachable',patch)
        self.assertIn('device.name || "").trim() === "S"', ui)
        self.assertIn('async function slMaybeAutoUpdate()', ui)
        self.assertIn('await importSourceApp(latest, true, true, device.udid)', ui)
        self.assertIn('`Update to ${esc(update.version)}`:"Reinstall latest"', ui)
        self.assertIn('slDeviceSummary(devs)', patch)
        self.assertIn('id="sl-checked"', ui)
        self.assertNotIn("installed?'Update':'Install'",sources)
        self.assertNotIn("install_now:true",sources)

    def test_version_labels_show_release_dates_without_internal_metadata(self):
        ui=(ROOT/'overlay'/'apps-dashboard-ui.js').read_text()
        self.assertIn('function slVersionRelease(version, date)', ui)
        self.assertIn('Released ${released}', ui)
        self.assertIn('slVersionRelease(app.version, app.date)', ui)
        self.assertIn('slVersionRelease(update.version, update.date)', ui)
        self.assertNotIn('${esc(app.version)} · ${esc(app.source_name)}', ui)
        self.assertNotIn('${esc(app.version)} · ${esc(app.bundle_id)}', ui)

    def test_sources_only_manage_lists_and_apps_owns_installation(self):
        patcher=(ROOT/'overlay'/'patch-apps-dashboard.py').read_text()
        screen=(ROOT/'overlay'/'patch-screen-flow.py').read_text()
        sources=(ROOT/'overlay'/'sources.html').read_text()
        self.assertIn("screen-flow-ui.js",patcher)
        self.assertIn("wire_start =",patcher)
        self.assertIn("slActivityRail()",screen)
        self.assertIn("slWireScreen();",screen)
        self.assertIn("sourceConfirm(",sources)
        self.assertNotIn("install_now:true",sources)
        self.assertNotIn("window.confirm(",sources)

    def test_primary_list_only_shows_installed_sideloaded_apps(self):
        ui=(ROOT/'overlay'/'apps-dashboard-ui.js').read_text()
        self.assertIn('[...result.values()].filter(deviceAppIsSideloaded)', ui)
        self.assertIn('row.managed || row.relatedManaged || row.origin === "Developer signed (reported)"', ui)
        self.assertNotIn('id="sideloader-sideloaded-only"', ui)
        self.assertNotIn('id="sideloader-device-app-sync"', ui)
        self.assertIn('connected.map(device => slPhoneSection(device, busy))', ui)
        self.assertNotIn('sideloader-app-device', ui)

    def test_phone_is_rescanned_after_signing(self):
        # Otherwise an updated app keeps showing its old version.
        ui=(ROOT/'overlay'/'apps-dashboard-ui.js').read_text()
        self.assertIn('scan.signatures !== slSignatures(device.udid)', ui)
        self.assertIn('slSawSigning = false;\n    slRescanPhones();', ui)

    def test_installed_apps_use_compact_readable_cards(self):
        css=(ROOT/'overlay'/'apps-dashboard.css').read_text()
        patch=(ROOT/'overlay'/'patch-apps-dashboard.py').read_text()
        self.assertIn('repeat(auto-fit,minmax(360px,1fr))', css)
        self.assertIn('.sl-app-list>.sl-app-entry', css)
        self.assertIn('.sl-signing-days {font-size:23px', css)
        self.assertIn('Refresh the complete Apps stylesheet on every build', patch)

    def test_imported_ipa_delete_does_not_use_settings_local_helper(self):
        ui=(ROOT/'overlay'/'apps-dashboard-ui.js').read_text()
        self.assertIn('function importedIpaRemoveButton(app)', ui)
        self.assertIn('${importedIpaRemoveButton(app)}', ui)
        self.assertNotIn('${trash("app:", app.id, app.name)}', ui)

    def test_existing_dashboard_refreshes_apps_manager_on_rebuild(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=self.setup(tmp)
            first=self.run_patch(tmp)
            self.assertEqual(first.returncode,0,first.stderr+first.stdout)
            index=p/'index.html'
            original=index.read_text()
            self.assertIn('let appAddOpen = location.hash === "#apps-add";',original)
            index.write_text(original.replace(
                'let appAddOpen = location.hash === "#apps-add";',
                'let appAddOpen = true;',1))
            second=self.run_patch(tmp)
            self.assertEqual(second.returncode,0,second.stderr+second.stdout)
            migrated=index.read_text()
            self.assertIn('let appAddOpen = location.hash === "#apps-add";',migrated)
            self.assertEqual(migrated.count('id="sideloader-add-app"'),1)
            self.assertEqual(migrated.count('on("sideloader-add-app"'),1)
            third=self.run_patch(tmp)
            self.assertEqual(third.returncode,0,third.stderr+third.stdout)
            self.assertEqual(migrated,index.read_text())

    def test_repeat_build_after_screen_flow_patch_preserves_sources_handoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = self.setup(tmp)
            index = p / 'index.html'
            # Include the hooks expected by patch-screen-flow.py so both patches
            # can run in sequence and then repeat, just like bin/build-docker.sh.
            full_page = PAGE.replace(
                'function renderAuth(first) {}',
                'function renderAuth(first) {}\n'
                'async function poll() {\n    if (S.job && S.job.running) watched.add(S.job.id);\n}\n'
                'function render() {\n  return view === "apps" ? appsView() : activityView();\n}\n'
                'function renderSheet() {\n}'
            ).replace(
                '</script>',
                'function upload(f) {}\n</script>'
            )
            index.write_text(full_page)
            screen_patch = [sys.executable, str(ROOT / 'overlay' / 'patch-screen-flow.py'), tmp, str(ROOT / 'overlay')]
            r1 = self.run_patch(tmp)
            self.assertEqual(r1.returncode, 0, r1.stderr + r1.stdout)
            s1 = subprocess.run(screen_patch, capture_output=True, text=True)
            self.assertEqual(s1.returncode, 0, s1.stderr + s1.stdout)
            after_first_cycle = index.read_text()
            r2 = self.run_patch(tmp)
            self.assertEqual(r2.returncode, 0, r2.stderr + r2.stdout)
            s2 = subprocess.run(screen_patch, capture_output=True, text=True)
            self.assertEqual(s2.returncode, 0, s2.stderr + s2.stdout)
            self.assertEqual(after_first_cycle, index.read_text())

    def test_frontend_helper_javascript_syntax(self):
        if subprocess.run(['which','node'],capture_output=True).returncode: self.skipTest('node missing')
        src=(ROOT/'overlay'/'apps-dashboard-ui.js').read_text()
        wire=(ROOT/'overlay'/'apps-dashboard-wire.js').read_text()
        flow=(ROOT/'overlay'/'screen-flow-ui.js').read_text()
        full=src+'\n'+flow+'\nfunction wire(){const on=()=>{};\n'+wire+'\n}\n'
        out=subprocess.run(['node','--check'],input=full,text=True,capture_output=True)
        self.assertEqual(out.returncode,0,out.stderr)

if __name__=='__main__': unittest.main()
