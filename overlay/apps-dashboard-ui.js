/* SideLoader unified iPhone Apps step v1 */
// One scan per phone: udid -> {rows, ids, at, error, stale}. deviceAppRows joins
// them; deviceAppBusy is the phone being read (the server reads one at a time).
const slPhones = {};
let deviceAppRows = [], deviceAppScannedFor = null, deviceAppBusy = "";
// Until this time, phone app scans are written to Activity (set by the Scan iPhones button).
let slScanLogUntil = 0;
// Open the Activity dock (if closed) and show the latest lines; the scan buttons log there.
function slShowActivity() {
  if (!slRailOpen) { slRailOpen = true; lastPage = null; render(); }
  loadLogs();
}
let appAddOpen = location.hash === "#apps-add";
let sourceCatalog = [], sourceCatalogError = "", sourceCatalogBusy = false;
let sourceCatalogLoaded = false;
let slAutoUpdateBusy = false;
const slAutoUpdateAttempts = new Set();
let slSystemOpen = false, slAddPhone = "";
const slAppIdsOpen = new Set(), slAwayOpen = new Set();
let slUpdatesCheckedAt = 0;   // ms, shown by slLive()
let slServerCheck = null;     // the server's last update check this page has seen
const SL_UPDATE_MINUTES = [15, 30, 60, 180, 360, 720, 1440];
let slReinstalling = "", slSawSigning = false, slLiveTimer = null;

// Every registered phone with its own status, not just the first one's name.
function slDeviceSummary(devices) {
  return devices.map(device => {
    const [cls, label] = devState(device);
    return `<span class="sl-phone ${cls}">${esc(device.name)} · ${label}</span>`;
  }).join("");
}

// Clock time in Eastern Time, whatever zone the browser or container uses.
function slClock(at) {
  if (!at) return "not yet";
  const eastern = options => new Intl.DateTimeFormat("en-US", {timeZone:"America/New_York", ...options});
  const day = eastern({month:"short", day:"numeric"});
  const date = day.format(at) === day.format(Date.now()) ? "" : day.format(at) + ", ";
  return date + eastern({hour:"numeric", minute:"2-digit"}).format(at);
}
function slNextCheck() {
  const next = S.config.next_update_check;
  if (!S.config.auto_check) return "off";
  // The server retries every few seconds, so a time well past means it is held up.
  return !next ? "not scheduled" :
    next < S.now - 30 ? "paused" : slClock(next * 1000) + " ET";
}

function slAppProgress(bundle, udid) {
  const app = (S.apps || []).find(item => item.bundle_id === bundle);
  const device = (S.registered || []).find(item => item.udid === udid);
  if (!app || !device) return null;
  const job = S.job?.running && S.job.kind === "refresh" ? S.job : S.watcher?.job;
  if (!job) return slReinstalling === `${udid}:${bundle}` ? {label:"Downloading", percent:3} : null;
  // The server labels work "<app> on <device>"; the title covers the first seconds.
  const label = `${app.name} on ${device.name}`;
  if (job.app ? job.app !== label && job.app !== app.name : !String(job.title || "").includes(label)) return null;
  const stage = {signin:"Signing in to Apple", sign:"Signing", send:"Copying to iPhone", install:"Installing"}[job.stage];
  return {label:job.needs_input ? "Enter the Apple code in Activity" : stage || "Starting",
    percent:stage ? Math.max(5, Math.round(pct(job) * 100)) : 5};
}

// Clock and progress text update in place: a full render each second would
// close open menus and drop focus.
function slLive() {
  if (!S) return;
  const checked = root.querySelector("#sl-checked");
  if (!checked) return;   // signed out, or the Android view is showing
  const scans = slConnected().map(device => slPhones[device.udid]?.at || 0);
  checked.textContent = `Last checked: phones ${deviceAppBusy ? "now…" : slClock(scans.length ? Math.min(...scans) : 0)} · updates ${sourceCatalogBusy ? "now…" : slClock(slUpdatesCheckedAt)} · Next check: ${slNextCheck()}`;
  root.querySelectorAll("[data-progress]").forEach(box => {
    const progress = slAppProgress(box.dataset.progress, slPhoneOf(box));
    box.hidden = !progress;
    if (!progress) return;
    if (!box.firstChild) box.innerHTML = '<span></span><div class="pbar"><i></i></div>';
    box.firstChild.textContent = `${progress.label} · ${progress.percent}%`;
    box.querySelector("i").style.width = progress.percent + "%";
  });
  // Re-read versions and expirations once signing ends.
  const signing = Boolean((S.job?.running && S.job.kind === "refresh") || S.watcher?.running);
  if (signing) slSawSigning = true;
  else if (slSawSigning) {
    slSawSigning = false;
    slRescanPhones();
  }
  // Follow the server's scheduled update check, once anything it installed is done.
  if (slServerCheck === null) slServerCheck = S.config.updates_checked;
  else if (slServerCheck !== S.config.updates_checked && !signing && !sourceCatalogBusy) {
    slServerCheck = S.config.updates_checked;
    slRescanPhones();
    loadSourceCatalog();
  }
  slScanNext();
}

function slPhoneOf(element) {
  return element.closest("[data-phone]")?.dataset.phone || "";
}
function slRescanPhones() {
  Object.values(slPhones).forEach(scan => { scan.stale = true; scan.error = ""; });
}
// Changes whenever any app on the phone is signed again, by any client.
function slSignatures(udid) {
  return (S.apps || []).map(app => app.targets?.find(t => t.udid === udid)?.signature?.expiry || 0).join();
}
// Read each connected phone once, then again when it reconnects or an app on it
// was signed. The latter also catches installs that ran while this tab slept.
function slScanNext() {
  for (const device of S.registered || []) {
    const scan = slPhones[device.udid];
    if (scan && (!device.live?.reachable || scan.signatures !== slSignatures(device.udid))) scan.stale = true;
  }
  if (deviceAppBusy || S.job?.running || S.watcher?.running || S.remote_server?.enabled) return;
  const next = slConnected().find(device => slNeedsScan(device.udid));
  if (next) scanDeviceApps(next.udid);
}
function slNeedsScan(udid) {
  const scan = slPhones[udid];
  // A phone that could not be read is retried once a minute.
  return !scan || (scan.error ? Date.now() - scan.at > 60000 : scan.stale);
}

function slPreferredDevice(devices=S.registered || []) {
  return devices.find(device => String(device.name || "").trim() === "S") || devices[0];
}
function slConnected() {
  return (S.registered || []).filter(device => device.live?.reachable);
}
// Where "Add app" installs: the chosen phone while it stays connected.
function slAddTarget() {
  const connected = slConnected();
  return connected.find(device => device.udid === slAddPhone) || slPreferredDevice(connected) || slPreferredDevice();
}

async function loadSourceCatalog() {
  if (sourceCatalogBusy) return;
  sourceCatalogBusy = true;
  try {
    const data = await api("/api/sources");
    sourceCatalog = (data.sources || []).flatMap(source =>
      (source.apps || []).map(app => ({...app, source_id:source.id, source_name:source.name})));
    sourceCatalogError = "";
    sourceCatalogLoaded = true;
    slUpdatesCheckedAt = Date.now();
  } catch (e) {
    sourceCatalogError = e.message || "Cannot load sources";
  } finally {
    sourceCatalogBusy = false;
    render();
    queueMicrotask(() => slMaybeAutoUpdate());
  }
}

async function importSourceApp(item, installed=false, reinstallLatest=false, device="") {
  if (sourceCatalogBusy) return;
  sourceCatalogBusy = true;
  slReinstalling = reinstallLatest ? `${device}:${item.bundleIdentifier}` : "";
  render();
  try {
    // Re-read the saved source on the server to fetch the freshest IPA.
    // Reinstall latest is itself the explicit action, so after the guarded
    // import succeeds it starts the single signing/install job directly.
    const payload = {
      source:item.source_id, bundleIdentifier:item.bundleIdentifier, install_now:false
    };
    if (reinstallLatest) {
      if (!device || !(slPhones[device]?.rows || []).some(row => deviceBundleMatches(row.bundle_id,item.bundleIdentifier))) {
        throw new Error("Scan the iPhone and confirm this app is installed before reinstalling.");
      }
      payload.device = device;
      payload.reinstall_latest = true;
    }
    const r = await api("/api/sources/install", {json:payload});
    if (!r.app_id) throw new Error("No IPA was imported");
    await refresh();
    const imported = (S.apps || []).find(app => app.id === r.app_id);
    const chosen = (S.registered || []).find(d => d.udid === device) || slAddTarget();
    if (imported && chosen && reinstallLatest) {
      await slStartQuietInstall(imported, chosen.udid);
    } else if (imported && chosen) {
      singleAppSigning(imported, chosen.udid, installed);
    }
    else slMessage("IPA imported", item.name + " is now available under Imported IPAs.");
  } catch (e) {
    slMessage(reinstallLatest ? "Reinstall latest failed" : "IPA import failed", e.message);
  } finally {
    sourceCatalogBusy = false;
    slReinstalling = "";
    render();
  }
}


// Not every sideloaded app carries a readable signer identity in iOS inventory.
// Show confirmed developer-signed apps plus IPAs known to SideLoader by default.
// Keep unknown-origin apps accessible with the filter unchecked.
function deviceAppIsSideloaded(row) {
  return Boolean(row.managed || row.relatedManaged || row.origin === "Developer signed (reported)");
}

function deviceBundleMatches(deviceBundle, sourceBundle) {
  if (deviceBundle === sourceBundle) return true;
  const prefix = sourceBundle + ".";
  return deviceBundle.startsWith(prefix) && /^[A-Z0-9]{10}$/.test(deviceBundle.slice(prefix.length));
}

// Compare conventional dotted app versions. An ambiguous version is never
// presented as a safe upgrade, but manual IPA import remains available.
function slNumericVersion(version) {
  const value = String(version || "").trim();
  return /^[0-9]+(?:\.[0-9]+)*$/.test(value) ? value.split(".").map(Number) : null;
}
function slNewerVersion(version, installedVersion, build="", installedBuild="") {
  const candidate = slNumericVersion(version), current = slNumericVersion(installedVersion);
  if (!candidate || !current) return false;
  for (let i=0;i<Math.max(candidate.length,current.length);i++) {
    const x=candidate[i]||0,y=current[i]||0;
    if (x!==y) return x>y;
  }
  const b=slNumericVersion(build), installed=slNumericVersion(installedBuild);
  if (!b||!installed) return false;
  for (let i=0;i<Math.max(b.length,installed.length);i++) {
    const x=b[i]||0,y=installed[i]||0;
    if (x!==y) return x>y;
  }
  return false;
}
function slLatestSource(row) {
  // Match the actual IPA bundle ID, never just a similar app display name.
  // Reinstallation is allowed for the same version as well as newer versions.
  if (!row.managed || !row.scanReported || !row.installed) return null;
  return sourceCatalog.filter(src => src.bundleIdentifier===row.managed.bundle_id)
    .sort((a,b) =>
      slNewerVersion(a.version,b.version,a.buildVersion,b.buildVersion) ? -1 :
      slNewerVersion(b.version,a.version,b.buildVersion,a.buildVersion) ? 1 : 0)[0] || null;
}
function slAvailableUpdate(row) {
  const latest = slLatestSource(row);
  return latest && slNewerVersion(latest.version,row.version,latest.buildVersion,row.build) ?
    latest : null;
}

// Install newer source versions on every connected phone, one at a time. Only
// apps already on that phone qualify; renewals run in the server's watcher.
async function slMaybeAutoUpdate() {
  if (!S.config.auto_check || slAutoUpdateBusy || sourceCatalogBusy || !sourceCatalogLoaded ||
      deviceAppBusy || S.job?.running || S.watcher?.running || S.remote_server?.enabled) return;
  const connected = slConnected();
  if (connected.some(device => slNeedsScan(device.udid))) return;
  for (const device of connected) for (const row of slPhones[device.udid].rows) {
    const managed = (S.apps || []).find(app => deviceBundleMatches(row.bundle_id, app.bundle_id));
    if (!managed) continue;
    const latest = sourceCatalog.filter(src => src.bundleIdentifier === managed.bundle_id)
      .sort((a,b) => slNewerVersion(a.version,b.version,a.buildVersion,b.buildVersion) ? -1 :
        slNewerVersion(b.version,a.version,b.buildVersion,a.buildVersion) ? 1 : 0)[0];
    if (!latest || !slNewerVersion(latest.version,row.version,latest.buildVersion,row.build)) continue;
    const key = `${device.udid}:${managed.bundle_id}:${latest.version}:${latest.buildVersion || ""}`;
    if (slAutoUpdateAttempts.has(key)) continue;
    slAutoUpdateAttempts.add(key);
    slAutoUpdateBusy = true;
    try {
      await importSourceApp(latest, true, true, device.udid);
    } finally {
      slAutoUpdateBusy = false;
      render();
    }
    return;
  }
}

function normalizedAppName(name) {
  return String(name || "").trim().toLocaleLowerCase().replace(/[^a-z0-9]+/g, "");
}

function relatedSavedApp(deviceRow, savedApps) {
  const name = normalizedAppName(deviceRow.name);
  if (!name) return null;
  const matches = savedApps.filter(app => normalizedAppName(app.name) === name);
  return matches.length === 1 ? matches[0] : null;
}

function signingDaysLeft(target, scannedExpiry=0) {
  const expiry = target?.signature?.expiry || scannedExpiry;
  if (!expiry) return "Signing expiry unavailable";
  const seconds = expiry - S.now;
  if (seconds <= 0) return "Signing expired";
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  if (days > 0) return `${days}d ${hours}h remaining`;
  const minutes = Math.max(1, Math.floor((seconds % 3600) / 60));
  return hours > 0 ? `${hours}h ${minutes}m remaining` : `${minutes}m remaining`;
}

function signingExpiryText(target, scannedExpiry=0) {
  const expiry = target?.signature?.expiry || scannedExpiry;
  if (!expiry) return "Expiration unavailable";
  return `Expires ${new Date(expiry * 1000).toLocaleString([], {
    month:"short", day:"numeric", hour:"numeric", minute:"2-digit"
  })}`;
}

function slReleaseDate(value) {
  if (!value) return "";
  const date = new Date(/^\d{4}-\d{2}-\d{2}$/.test(value) ? value + "T00:00:00" : value);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleDateString([], {
    month:"short", day:"numeric", year:"numeric"
  });
}

function slVersionRelease(version, date) {
  const parts = [];
  if (version) parts.push(`Version ${version}`);
  const released = slReleaseDate(date);
  if (released) parts.push(`Released ${released}`);
  return parts.join(" · ");
}

function sideLoaderObservedAppIds(rows, udid) {
  const apps = rows.map(row => row.managed || row.relatedManaged).filter(Boolean);
  return (slPhones[udid]?.ids || []).filter(profile => {
    return apps.some(app => profile.bundle_id === app.bundle_id ||
      deviceBundleMatches(profile.bundle_id, app.bundle_id) ||
      profile.bundle_id.startsWith(app.bundle_id + "."));
  }).map(profile => ({...profile, app:apps.find(app => profile.bundle_id === app.bundle_id ||
    deviceBundleMatches(profile.bundle_id, app.bundle_id) ||
    profile.bundle_id.startsWith(app.bundle_id + "."))}));
}

function sideLoaderAppIdPanel(rows, udid) {
  const profiles = sideLoaderObservedAppIds(rows, udid);
  if (!profiles.length) return "";
  const renewalWindow = 6 * 86400;
  const expiring = profiles.filter(profile => profile.expiry - S.now <= renewalWindow);
  const next = profiles.reduce((value, profile) => !value || profile.expiry < value ? profile.expiry : value, 0);
  const nextText = next ? new Date(next * 1000).toLocaleString([], {
    month:"short", day:"numeric", hour:"numeric", minute:"2-digit"
  }) : "Unavailable";
  return `<details class="sl-app-ids" ${slAppIdsOpen.has(udid) ? "open" : ""}>
    <summary class="sl-app-id-metrics" aria-label="App IDs on this iPhone">
      <span><strong>${profiles.length}</strong><small>IDs used</small></span>
      <span><strong>${expiring.length}</strong><small>Expiring within 6 days</small></span>
      <span><strong>${esc(nextText)}</strong><small>Next expiration</small></span>
    </summary>
    <div class="sl-app-id-heading"><b>App IDs on this iPhone</b><small>SideLoader-observed · Apple account quota unavailable</small></div>
    <div class="sl-app-id-list">${profiles.map(profile => {
      const remaining = signingDaysLeft(null, profile.expiry);
      const expiry = signingExpiryText(null, profile.expiry);
      return `<div class="sl-app-id-row"><code>${esc(profile.app_id)}</code><span>${esc(profile.app?.name || profile.bundle_id)}</span><strong>${esc(remaining)}</strong><small>${esc(expiry)}</small></div>`;
    }).join("")}</div>
  </details>`;
}

function importedIpaRemoveButton(app) {
  const key = "app:" + app.id;
  const armed = confirmRemove === key;
  return `<button class="iconbtn ${armed ? "armed" : ""}" data-remove="${esc(key)}" aria-label="Remove ${esc(app.name)}">${armed ? "Remove" : ic("trash-outline", 20)}</button>`;
}

function sideLoaderVersionStrip() {
  const core = S.sideloop_build || {};
  const state = altserverUpdateInfo?.status || "not_checked";
  const flag = state === "update_available" ? "update" :
    state === "up_to_date" ? "current" : state === "not_checked" ? "unchecked" : "unknown";
  const status = state === "update_available" ? "AltServer update available" :
    state === "up_to_date" ? "AltServer up to date" : state === "not_checked" ? "" : "Update check unavailable";
  return `<details class="sl-system" id="sl-system" ${slSystemOpen ? "open" : ""}>
    <summary><b>System</b><span>SideLoader ${esc(core.side_loader_version || "unknown")}</span><span class="sl-update-status ${flag}">${status}</span></summary>
    <div class="sl-system-cards">${[sideloopCoreCard(), altserverBackendCard()].join("")}</div>
  </details>`;
}

function slRemoteProfile(app) {
  const profiles = S.remote_server?.profiles || [];
  return profiles.some(profile => deviceBundleMatches(profile.bundle, app.bundle_id));
}

function remoteAppsManager() {
  const remote = S.remote_server || {};
  const device = slPreferredDevice();
  const udid = device?.udid || "";
  const ready = remote.reachable && remote.account_ready && remote.paired && udid;
  const online = remote.reachable ? "Paired iPhone reachable through VPN" :
    remote.paired ? "iPhone not reachable — connect to Wi-Fi and NetBird" :
    "Pairing file is required on the remote server";
  const saved = S.apps || [];
  return '<div class="sl-app-manager sl-remote-manager">' +
    '<div class="sl-remote-header"><b>Remote SideLoader · OpenShift / VPN</b>' +
    '<span class="sl-remote-status">' + esc(online) + '</span>' +
    '<p>RemotePairing transport uses AltKeeper on the same Pod. An Apple account must be configured there separately. ' +
    'Profiles do not prove apps are currently installed. Only explicitly selected apps are processed.</p>' +
    '<div class="sl-remote-actions">' +
    '<button type="button" class="cap" id="sideloader-remote-diagnose">Test VPN & pairing</button>' +
    '<button type="button" class="cap" id="sideloader-remote-refresh">Refresh status</button>' +
    '<button type="button" class="cap" disabled title="Requires verified installed-app inventory">Re-sign all (unavailable)</button>' +
    '</div></div>' +
    (!remote.available ? '<p class="foot">' + esc(remote.message || "AltKeeper not yet connected.") + '</p>' : '') +
    (!remote.account_ready ? '<p class="foot">AltKeeper Apple account is not ready. Configure its account before remote signing.</p>' : '') +
    '<div class="sl-installed-title"><b>Saved IPAs</b><span>' + saved.length + '</span></div>' +
    '<p class="foot">These are saved IPAs, not a verified list of installed iPhone apps.</p>' +
    '<div class="list sl-app-list">' + saved.map(app => {
      const catalog = sourceCatalog.filter(source => source.bundleIdentifier === app.bundle_id);
      const source = catalog.length === 1 ? catalog[0] : null;
      const hasProfile = slRemoteProfile(app);
      return '<div class="sl-app-entry" data-bundle="' + esc(app.bundle_id) + '">' +
        '<span class="sl-app-detail"><b>' + esc(app.name) + '</b><small>' +
        esc(slVersionRelease(app.version, source?.date)) + '</small><small>' +
        (hasProfile ? "Remote provisioning profile found; installation not independently confirmed" :
          "No matching remote provisioning profile confirmed") +
        '</small></span><span class="sl-app-actions">' +
        '<button type="button" class="cap" data-remote-resign="' + esc(app.id) + '" ' +
        (!ready || !hasProfile ? "disabled" : "") + '>Re-sign</button>' +
        (catalog.length ? '<button type="button" class="cap sl-update-action" data-remote-latest="' +
          esc(app.id) + '" data-remote-source="' + esc(source?.source_id || "") + '" ' +
          (!ready || S.job?.running ? "disabled" : "") + '>Reinstall latest</button>' : '') +
        '<button type="button" class="cap" data-remote-reinstall="' + esc(app.id) + '" ' +
          (!ready || S.job?.running ? "disabled" : "") + '>Install saved IPA</button>' +
        '</span></div>';
    }).join("") + '</div>' +
    '<div class="sl-remote-footer"><button type="button" class="cap" id="sideloader-add-app">' +
    (appAddOpen ? "Close" : "Add app") + '</button>' +
    (appAddOpen ? '<p class="foot">Use Sources to add a new IPA or import one into the saved list. ' +
      '<a href="/sources">Manage sources</a></p>' : '') + '</div></div>';
}

function slPhoneRows(udid) {
  const result = new Map();
  for (const row of slPhones[udid]?.rows || []) {
    const managed = (S.apps || []).find(app => deviceBundleMatches(row.bundle_id, app.bundle_id));
    const relatedManaged = managed ? null : relatedSavedApp(row, S.apps || []);
    const sourceMatch = sourceCatalog.find(app => deviceBundleMatches(row.bundle_id, app.bundleIdentifier));
    const target = managed?.targets?.find(t => t.udid === udid);
    // A user-app inventory entry alone does not establish that a SideLoader
    // signing/install completed. The device/profile check must agree too.
    const confirmed = Boolean(managed && target?.installation?.state === "installed");
    result.set(row.bundle_id, {...row, managed, relatedManaged, sourceMatch, installed: managed ? confirmed : Boolean(row.installed),
      scanReported: Boolean(row.installed), confirmed});
  }
  return [...result.values()].filter(deviceAppIsSideloaded).sort((a,b)=>a.name.localeCompare(b.name));
}

function slPhoneSection(device, busy) {
  const udid = device.udid, scan = slPhones[udid], rows = slPhoneRows(udid);
  const [cls, label] = devState(device);
  const updates = sourceCatalogLoaded ? rows.filter(row => slAvailableUpdate(row)).length : 0;
  const resignable = rows.some(row => row.managed && row.installed);
  return `<section class="sl-phone-section" data-phone="${esc(udid)}">
    <div class="sl-installed-title"><b>${esc(device.name)}</b><small class="sl-phone ${cls}">${label}</small>${scan ? `<span>${rows.length} app${rows.length===1?"":"s"}</span>` : ""}${updates ? `<span class="sl-update-badge">${updates} update${updates===1?"":"s"}</span>` : ""}
      <button type="button" class="cap sl-resign-all" data-resign-all ${busy||!resignable?"disabled":""}>Re-sign all</button></div>
    ${slDeviceProblemCard(device, scan?.error)}
    ${!scan ? '<div class="sl-empty-installed">Reading installed apps…</div>' : !rows.length && !scan.error ? '<div class="sl-empty-installed">No sideloaded apps on this iPhone.</div>' : ""}
    <div class="list sl-app-list">${rows.map(row=>{
      const canResign = Boolean(row.managed || row.sourceMatch);
      const button = canResign ? "Re-sign" : "Remove";
      const disabled = busy;
      const target = row.managed?.targets?.find(t => t.udid === udid);
      const update = slAvailableUpdate(row);
      const latestSource = slLatestSource(row);
      // Apps another tool installed (AltStore, Xcode) have no SideLoader signature.
      const foreign = !row.managed && !row.signing_expiry;
      const deviceSigning = foreign ? "Not managed here" : signingDaysLeft(target, row.signing_expiry);
      const expiryText = foreign ? "" : signingExpiryText(target, row.signing_expiry);
      const release = slVersionRelease(row.version, latestSource?.version === row.version ? latestSource.date : row.sourceMatch?.date);
      return `<div class="sl-app-entry" data-bundle="${esc(row.bundle_id)}">
        <span class="sl-app-detail"><span class="sl-installed-main"><b>${esc(row.name)}</b><strong class="sl-signing-days ${foreign?"foreign":""}">${esc(deviceSigning)}</strong></span><small>${esc([expiryText, release].filter(Boolean).join(" · "))}</small>
          ${update ? `<small class="sl-app-update-hint">Update: ${esc(slVersionRelease(update.version, update.date))}</small>` :
            latestSource ? `<small class="sl-app-source-hint">Latest: ${esc(slVersionRelease(latestSource.version, latestSource.date) || "Version unspecified")}</small>` : ""}
        </span>
        ${row.managed ? `<div class="sl-app-progress" data-progress="${esc(row.managed.bundle_id)}" hidden></div>` : ""}
        <span class="sl-app-actions">
          <button type="button" class="cap ${!canResign?"sl-uninstall":row.installed?"":"solid"}" ${row.sourceMatch&&!row.managed?`data-device-source-action="${esc(row.sourceMatch.bundleIdentifier)}"`:`data-device-app-action="${esc(row.managed?.bundle_id || row.bundle_id)}"`} ${disabled?"disabled":""}>${button}</button>
          ${latestSource ? `<button type="button" class="cap ${update?"solid":"sl-update-action"}" data-device-app-reinstall="${esc(row.bundle_id)}" ${busy||sourceCatalogBusy?"disabled":""}>${slAppProgress(row.managed.bundle_id, udid)?"Updating…":update?`Update to ${esc(update.version)}`:"Reinstall latest"}</button>` : ""}
          ${canResign?`<button type="button" class="cap sl-uninstall" data-device-app-remove="${esc(row.bundle_id)}" ${busy?"disabled":""}>Uninstall</button>`:""}
        </span>
      </div>`;
    }).join("")}</div>
    ${rows.length ? sideLoaderAppIdPanel(rows, udid) : ""}
  </section>`;
}

// Away phones take one line; troubleshooting steps open on click.
function slAwayPhone(device) {
  const expiries = (S.apps || []).flatMap(app => (app.targets || []).filter(t => t.udid === device.udid))
    .map(t => t.signature?.expiry).filter(Boolean);
  const [cls, label] = devState(device);
  const line = `<b>${esc(device.name)}</b><small class="sl-phone ${cls}">${label}</small>
    <small>${expiries.length ? `First app: ${esc(signingDaysLeft(null, Math.min(...expiries)))}` : "No signed apps"}</small>${device.problem?.level === "error" ? '<small class="sl-away-error">Needs attention</small>' : ""}`;
  return device.problem ? `<details class="sl-phone-away" data-phone="${esc(device.udid)}" ${slAwayOpen.has(device.udid) ? "open" : ""}>
    <summary>${line}</summary>${slDeviceProblemCard(device, "")}</details>` : `<div class="sl-phone-away"><div>${line}</div></div>`;
}

function deviceAppsManager() {
  if (S.remote_server?.enabled) return remoteAppsManager();
  const devs = S.registered || [];
  if (!devs.length) return `<div class="foot">Connect an iPhone in Step 1 before managing apps.</div>`;
  queueMicrotask(() => slMaybeAutoUpdate());
  const connected = slConnected(), away = devs.filter(device => !connected.includes(device));
  const busy = Boolean(deviceAppBusy || S.job?.running || S.watcher?.running);
  const addTo = slAddTarget(), rows = slPhoneRows(addTo.udid);
  const savedBundles = new Map((S.apps || []).map(app => [app.bundle_id, app]));
  const catalogRows = [...new Map(sourceCatalog.map(app => [app.bundleIdentifier, app])).values()]
    .sort((a,b) => a.name.localeCompare(b.name));
  const catalogMarkup = `<section class="sl-add-category">
    <div class="sl-add-heading"><b>From Sources</b><a href="/sources">Manage sources</a></div>
    ${sourceCatalogError?`<div class="foot">${esc(sourceCatalogError)}</div>`:""}
    ${!sourceCatalogLoaded?`<div class="foot">Loading saved sources…</div>`:
      catalogRows.map(app => {
        const saved = savedBundles.get(app.bundleIdentifier);
        const currentVersion = saved?.version || "";
        const identical = saved && currentVersion === app.version;
        const installedRow = rows.find(row => row.installed &&
          row.managed?.bundle_id === app.bundleIdentifier);
        const label = installedRow ? "Reinstall latest" :
          identical ? "Install" : saved ? "Update & add" : "Add";
        const action = installedRow ?
          `data-source-reinstall="${esc(app.bundleIdentifier)}" data-source-id="${esc(app.source_id)}"` :
          identical ? `data-imported-app="${esc(saved.id)}"` :
          `data-source-app="${esc(app.bundleIdentifier)}"`;
        return `<div class="sl-app-entry">
          <span class="sl-app-detail"><b>${esc(app.name)}</b>
            <small>${esc(slVersionRelease(app.version, app.date))}</small>
          </span>
          <button type="button" class="cap" ${action}
            ${sourceCatalogBusy||busy?"disabled":""}>${label}</button>
        </div>`;
      }).join("") || '<div class="foot">No apps available. Add or scan for sources first.</div>'}
  </section>`;
  const importedMarkup = `<section class="sl-add-category">
    <div class="sl-add-heading"><b>Imported IPAs</b><button type="button" class="cap" id="sideloader-import-ipa">Import IPA</button></div>
    ${(S.apps || []).map(app => {
      const installed = rows.some(row => deviceBundleMatches(row.bundle_id, app.bundle_id) || row.relatedManaged?.id === app.id);
      const source = sourceCatalog.find(item => item.bundleIdentifier === app.bundle_id && item.version === app.version);
      return `<div class="sl-app-entry"><span class="sl-app-detail"><b>${esc(app.name)}</b><small>${esc(slVersionRelease(app.version, source?.date))}</small></span>
        <button type="button" class="cap" data-imported-app="${esc(app.id)}" ${busy?"disabled":""}>${installed?"Re-sign":"Install"}</button>
        ${importedIpaRemoveButton(app)}</div>`;
    }).join("") || '<div class="foot">No imported IPA files.</div>'}
  </section>`;
  return `<div class="sl-app-manager">
    <div class="sl-app-toolbar">
      <button type="button" class="cap" id="sideloader-device-app-scan" ${busy||!connected.length?"disabled":""}>${deviceAppBusy?"Scanning…":"Scan iPhones"}</button>
      <button type="button" class="cap" id="sideloader-all-installed-apps" ${!deviceAppRows.length?"disabled":""}>Show all installed apps</button>
      <button type="button" class="cap" id="sideloader-check-app-updates" ${busy||sourceCatalogBusy?"disabled":""}>${sourceCatalogBusy?"Checking…":"Check updates"}</button>
      <button type="button" class="cap solid" id="sideloader-add-app" ${busy?"disabled":""}>${appAddOpen?"Close":"Add app"}</button>
      <span class="sl-toolbar-end"><small id="sl-checked"></small>
        <label class="sl-every" title="How often new versions are checked and installed. Signing is checked at least hourly.">Updates every <select id="sl-update-every" ${S.config.auto_check?"":"disabled"}>${SL_UPDATE_MINUTES.map(m => `<option value="${m}" ${m===(S.config.update_minutes||360)?"selected":""}>${m<60?`${m} min`:m===60?"1 hour":`${m/60} hours`}</option>`).join("")}</select></label>
        <label class="sl-auto-renew" title="Signs apps with under 6 days left and installs updates on every connected iPhone">Auto sign &amp; update <span class="switch"><input type="checkbox" role="switch" id="auto" ${S.config.auto_check?"checked":""}><span></span></span></label></span>
    </div>
    ${sourceCatalogError?`<div class="foot" style="color:var(--red)">Update check: ${esc(sourceCatalogError)}</div>`:""}
    ${appAddOpen?`<div class="sl-add-apps" data-phone="${esc(addTo.udid)}">
      ${connected.length > 1 ? `<div class="sl-add-target">Install on ${connected.map(device => `<button type="button" class="chip ${device.udid===addTo.udid?"on":""}" data-add-phone="${esc(device.udid)}">${esc(device.name)}</button>`).join("")}</div>` : ""}
      ${catalogMarkup}${importedMarkup}</div>`:""}
    ${connected.map(device => slPhoneSection(device, busy)).join("")}
    ${away.map(slAwayPhone).join("")}
  </div>`;
}

function slInventoryRows() {
  return (S.registered || []).flatMap(device => (slPhones[device.udid]?.rows || []).map(row => ({
    device:{name:device.name || "iPhone", udid:device.udid},
    scanned_at:slPhones[device.udid]?.at ? new Date(slPhones[device.udid].at).toISOString() : null,
    ...row
  })));
}

function slOpenInstalledApps() {
  const rows = slInventoryRows();
  if (!rows.length) return toast("Scan a connected iPhone first.");
  const popup = window.open("", "_blank");
  if (!popup) return toast("Allow pop-ups to open the installed-app list.");
  const payload = JSON.stringify(rows).replaceAll("<", "\\u003c");
  popup.document.open();
  popup.document.write(`<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Installed iPhone Apps</title><style>
  :root{font-family:system-ui,-apple-system,sans-serif;color:#151a3a;background:#f4f6ff}body{margin:0;padding:24px}h1{margin:0 0 5px;font-size:25px}.sub{color:#59617d;margin:0 0 18px}.bar{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px}button,input{font:inherit}button{border:1px solid #b9c4ed;border-radius:9px;background:white;padding:8px 12px;color:#224fc5;font-weight:700;cursor:pointer}.bar input{min-width:260px;flex:1;border:1px solid #b9c4ed;border-radius:9px;padding:8px 11px}section{overflow:auto;background:white;border:1px solid #ccd4f1;border-radius:12px}table{border-collapse:collapse;width:100%;font-size:13px}th,td{text-align:left;vertical-align:top;padding:9px 11px;border-bottom:1px solid #e2e6f5;white-space:nowrap}th{position:sticky;top:0;background:#edf1ff;z-index:2}.filters th{top:35px;padding:5px 7px;z-index:1}.filters input{box-sizing:border-box;width:100%;min-width:90px;border:1px solid #c7cfeb;border-radius:6px;padding:5px 7px;background:white;font-size:11px;font-weight:400;color:#151a3a}.filters input::placeholder{color:#858ca5}td.wrap{white-space:normal;min-width:220px}.na{color:#8b91a8}.count{font-weight:700}code{font-size:12px}details{max-width:360px}pre{white-space:pre-wrap;margin:7px 0 0;font-size:11px}.note{font-size:12px;color:#59617d;margin:10px 1px} @media(max-width:700px){body{padding:14px}th,td{padding:8px}.filters th{top:33px}}
  </style></head><body><h1>Installed iPhone Apps</h1><p class="sub"><span class="count" id="count"></span> user-installed apps reported by the connected phone inventory.</p>
  <div class="bar"><input id="filter" type="search" placeholder="Filter name, bundle ID, version, device…"><button id="json">Export JSON</button><button id="csv">Export CSV</button><button id="agent">Copy for Claude / Codex</button></div>
  <section><table><thead><tr><th>App</th><th>Bundle ID</th><th>Version</th><th>Build</th><th>Origin</th><th>Install date / observed</th><th>Last used</th><th>App size</th><th>Data stored</th><th>Total storage</th><th>Minimum iOS</th><th>Signer</th><th>Device</th><th>All reported details</th></tr><tr class="filters">${["App","Bundle ID","Version","Build","Origin","Install date or observed","Last used","App size","Data stored","Total storage","Minimum iOS","Signer","Device","Reported details"].map((label,index)=>`<th><input data-column-filter="${index}" aria-label="Filter ${label}" placeholder="Filter…"></th>`).join("")}</tr></thead><tbody id="rows"></tbody></table></section>
  <p class="note">App size is StaticDiskUsage; data stored is DynamicDiskUsage. “Observed” is the inventory scan time, not an inferred install date. “Not reported” means iOS InstallationProxy did not provide that value.</p>
  <script>const DATA=${payload};
  const esc=v=>String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const val=v=>v===undefined||v===null||v===""?'<span class="na">Not reported</span>':esc(v);
  const bytes=v=>Number.isFinite(Number(v))?new Intl.NumberFormat(undefined,{style:"unit",unit:"megabyte",maximumFractionDigits:1}).format(Number(v)/1048576):'<span class="na">Not reported</span>';
  function columnValues(x){const d=x.details||{};const total=Number.isFinite(Number(d.app_size_bytes))&&Number.isFinite(Number(d.data_size_bytes))?Number(d.app_size_bytes)+Number(d.data_size_bytes):null;return [x.name,x.bundle_id,x.version,x.build,x.origin,d.install_date||x.scanned_at,'Not reported',d.app_size_bytes===undefined?'Not reported':d.app_size_bytes+' '+bytes(d.app_size_bytes).replace(/<[^>]+>/g,''),d.data_size_bytes===undefined?'Not reported':d.data_size_bytes+' '+bytes(d.data_size_bytes).replace(/<[^>]+>/g,''),total===null?'Not reported':total+' '+bytes(total),d.minimum_os_version,d.signer_identity||d.signer_identity_name,x.device.name,JSON.stringify(d)].map(v=>String(v??'').toLowerCase())}
  function draw(){const q=document.querySelector('#filter').value.toLowerCase();const filters=[...document.querySelectorAll('[data-column-filter]')].map(input=>input.value.trim().toLowerCase());const shown=DATA.filter(x=>{if(!JSON.stringify(x).toLowerCase().includes(q))return false;const cells=columnValues(x);return filters.every((filter,index)=>!filter||cells[index].includes(filter))});document.querySelector('#count').textContent=shown.length;document.querySelector('#rows').innerHTML=shown.map(x=>{const d=x.details||{};const total=Number.isFinite(Number(d.app_size_bytes))&&Number.isFinite(Number(d.data_size_bytes))?Number(d.app_size_bytes)+Number(d.data_size_bytes):null;const observed=d.install_date?val(d.install_date):'<span class="na">Observed '+esc(x.scanned_at)+'</span>';return '<tr><td class="wrap"><b>'+esc(x.name)+'</b></td><td><code>'+esc(x.bundle_id)+'</code></td><td>'+val(x.version)+'</td><td>'+val(x.build)+'</td><td>'+val(x.origin)+'</td><td>'+observed+'</td><td class="na">Not reported</td><td>'+bytes(d.app_size_bytes)+'</td><td>'+bytes(d.data_size_bytes)+'</td><td>'+bytes(total)+'</td><td>'+val(d.minimum_os_version)+'</td><td class="wrap">'+val(d.signer_identity||d.signer_identity_name)+'</td><td>'+esc(x.device.name)+'</td><td><details><summary>View details</summary><pre>'+esc(JSON.stringify(d,null,2))+'</pre></details></td></tr>'}).join('')}<\/script>
  <script>document.querySelector('#filter').oninput=draw;document.querySelectorAll('[data-column-filter]').forEach(input=>input.oninput=draw);draw();
  function save(name,type,text){const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([text],{type}));a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)}
  document.querySelector('#json').onclick=()=>save('installed-iphone-apps.json','application/json',JSON.stringify({exported_at:new Date().toISOString(),apps:DATA},null,2));
  document.querySelector('#csv').onclick=()=>{const cols=['device','name','bundle_id','version','build','origin','install_date','inventory_observed_at','last_used','app_size_bytes','data_size_bytes','total_storage_bytes','minimum_os_version','signer'];const quote=v=>'"'+String(v??'').replaceAll('"','""')+'"';const lines=[cols.map(quote).join(',')].concat(DATA.map(x=>{const d=x.details||{};const total=Number.isFinite(Number(d.app_size_bytes))&&Number.isFinite(Number(d.data_size_bytes))?Number(d.app_size_bytes)+Number(d.data_size_bytes):'';return [x.device.name,x.name,x.bundle_id,x.version,x.build,x.origin,d.install_date,x.scanned_at,'',d.app_size_bytes,d.data_size_bytes,total,d.minimum_os_version,d.signer_identity||d.signer_identity_name].map(quote).join(',')}));save('installed-iphone-apps.csv','text/csv',lines.join('\\n'))};
  document.querySelector('#agent').onclick=async e=>{const text='# Installed iPhone app inventory\\n\\nGenerated: '+new Date().toISOString()+'\\n\\n'+DATA.map((x,i)=>{const d=x.details||{};return (i+1)+'. **'+x.name+'**\\n   - Bundle ID: '+x.bundle_id+'\\n   - Version/build: '+(x.version||'not reported')+' / '+(x.build||'not reported')+'\\n   - Device: '+x.device.name+'\\n   - Origin: '+x.origin+'\\n   - Installed: '+(d.install_date||'date not reported; scanned '+x.scanned_at)+'\\n   - Last used: not reported by iOS\\n   - App/data bytes: '+(d.app_size_bytes??'not reported')+' / '+(d.data_size_bytes??'not reported')+'\\n   - Details: '+JSON.stringify(d)}).join('\\n\\n');try{await navigator.clipboard.writeText(text);e.target.textContent='Copied';setTimeout(()=>e.target.textContent='Copy for Claude / Codex',2000)}catch{prompt('Copy this inventory:',text)}};
  <\/script></body></html>`);
  popup.document.close();
}

async function scanDeviceApps(udid) {
  if (!udid) return;
  if (deviceAppBusy) {
    if (slPhones[udid]) slPhones[udid].stale = true;   // slScanNext() picks it up
    return;
  }
  deviceAppBusy = udid;
  const signatures = slSignatures(udid);
  render();
  try {
    const logged = Date.now() < slScanLogUntil;
    const r = await api("/api/device/apps?device=" + encodeURIComponent(udid) + (logged ? "&log=1" : ""));
    slPhones[udid] = {rows:r.apps || [], ids:r.app_ids || [], at:Date.now(), error:"", stale:false, signatures};
    deviceAppScannedFor = udid;
  } catch (e) {
    slPhones[udid] = {rows:[], ids:[], ...slPhones[udid], at:Date.now(), signatures, error:e.message || "Cannot scan installed apps"};
  } finally {
    deviceAppRows = Object.values(slPhones).flatMap(scan => scan.rows);
    deviceAppBusy = "";
    render();
    if (Date.now() < slScanLogUntil) loadLogs();
    if (!sourceCatalogLoaded && !sourceCatalogBusy) await loadSourceCatalog();
    else queueMicrotask(() => slMaybeAutoUpdate());
  }
}

async function uninstallDeviceApps(udid, bundles) {
  if (!bundles?.length) return false;
  slRemoveApps(udid, bundles);
  return false; // Removal happens only on the separate confirmation screen.
}

function singleAppSigning(app, udid, installed) {
  slInstall(app, udid, installed);
}

/* Offline iPhone: server-diagnosed ERROR/WARNING, cause and numbered fix
   steps (patch-device-hints.py). The raw tool error becomes a detail line. */
function slDeviceProblemCard(device, rawError) {
  const problem = device && device.problem;
  if (!problem) return rawError ? `<div class="foot" style="color:var(--red)">${esc(rawError)}</div>` : "";
  const error = problem.level === "error";
  const commands = problem.commands || (problem.command ? [{label:"Restart the service", command:problem.command}] : []);
  return `<div class="sl-device-problem ${error ? "error" : "warning"}" role="alert">
    <div class="sl-device-problem-heading"><span>${error ? "Device offline" : "Check iPhone"}</span><b>${esc(problem.title)}</b></div>
    <div class="sl-device-recovery"><strong>Try these first</strong>
      <ol>${(problem.steps || []).map(step => `<li>${esc(step)}</li>`).join("")}</ol>
    </div>
    ${commands.length ? `<div class="sl-device-command">
      <div class="sl-device-command-intro"><strong>Still offline? Restart the Mac device service</strong><span>Open Terminal on the Mac and run each command separately. The restart command asks for your Mac password; Terminal does not show it while you type.</span></div>
      <div class="sl-device-command-list">${commands.map((item, index) => `<div class="sl-device-command-row">
        <span class="sl-device-command-number">${index + 1}</span>
        <div class="sl-device-command-body"><strong>${esc(item.label || "Terminal command")}</strong><div><code>${esc(item.command)}</code><button type="button" class="cap" data-copy-device-command="${esc(item.command)}">Copy</button></div>${item.hint ? `<small>${esc(item.hint)}</small>` : ""}</div>
      </div>`).join("")}</div>
    </div>` : ""}
    ${rawError ? `<small>Details: ${esc(rawError)}</small>` : ""}
  </div>`;
}
