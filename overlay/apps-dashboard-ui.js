/* SideLoader unified iPhone Apps step v1 */
let deviceAppTarget = null;
let deviceAppRows = [], deviceAppIds = [], deviceAppSelected = new Set(), deviceAppScannedFor = null;
let deviceAppBusy = false, deviceAppError = "";
let appAddOpen = location.hash === "#apps-add";
let sourceCatalog = [], sourceCatalogError = "", sourceCatalogBusy = false;
let sourceCatalogLoaded = false;
let slAutoUpdateBusy = false, slAutoUpdatingBundle = "";
const slAutoUpdateAttempts = new Set();

function slPreferredDevice(devices=S.registered || []) {
  return devices.find(device => String(device.name || "").trim() === "S") || devices[0];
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
  render();
  try {
    // Re-read the saved source on the server to fetch the freshest IPA.
    // Reinstall latest is itself the explicit action, so after the guarded
    // import succeeds it starts the single signing/install job directly.
    const payload = {
      source:item.source_id, bundleIdentifier:item.bundleIdentifier, install_now:false
    };
    if (reinstallLatest) {
      if (!device || deviceAppScannedFor!==device ||
          !deviceAppRows.some(row => deviceBundleMatches(row.bundle_id,item.bundleIdentifier))) {
        throw new Error("Scan the iPhone and confirm this app is installed before reinstalling.");
      }
      payload.device = device;
      payload.reinstall_latest = true;
    }
    const r = await api("/api/sources/install", {json:payload});
    if (!r.app_id) throw new Error("No IPA was imported");
    await refresh();
    const imported = (S.apps || []).find(app => app.id === r.app_id);
    const chosen = (S.registered || []).find(d => d.udid === (device || deviceAppTarget)) || slPreferredDevice();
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

async function slMaybeAutoUpdate() {
  if (slAutoUpdateBusy || sourceCatalogBusy || !sourceCatalogLoaded ||
      deviceAppBusy || !deviceAppScannedFor || S.job?.running || S.watcher?.running) return;
  const device = (S.registered || []).find(d => d.udid === deviceAppScannedFor);
  if (!device || String(device.name || "").trim() !== "S" || !device.live?.reachable) return;
  if (slAutoUpdatingBundle) slAutoUpdatingBundle = "";
  for (const row of deviceAppRows) {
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
    slAutoUpdatingBundle = managed.bundle_id;
    render();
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

function sideLoaderObservedAppIds(rows) {
  const apps = rows.map(row => row.managed || row.relatedManaged).filter(Boolean);
  return deviceAppIds.filter(profile => {
    return apps.some(app => profile.bundle_id === app.bundle_id ||
      deviceBundleMatches(profile.bundle_id, app.bundle_id) ||
      profile.bundle_id.startsWith(app.bundle_id + "."));
  }).map(profile => ({...profile, app:apps.find(app => profile.bundle_id === app.bundle_id ||
    deviceBundleMatches(profile.bundle_id, app.bundle_id) ||
    profile.bundle_id.startsWith(app.bundle_id + "."))}));
}

function sideLoaderAppIdPanel(rows) {
  const profiles = sideLoaderObservedAppIds(rows);
  const renewalWindow = 6 * 86400;
  const expiring = profiles.filter(profile => profile.expiry - S.now <= renewalWindow);
  const next = profiles.reduce((value, profile) => !value || profile.expiry < value ? profile.expiry : value, 0);
  const nextText = next ? new Date(next * 1000).toLocaleString([], {
    month:"short", day:"numeric", hour:"numeric", minute:"2-digit"
  }) : "Unavailable";
  return `<section class="sl-app-ids" aria-label="Observed Apple App IDs">
    <div class="sl-app-id-metrics">
      <span><strong>${profiles.length}</strong><small>IDs used</small></span>
      <span><strong>${expiring.length}</strong><small>Expiring within 6 days</small></span>
      <span><strong>${esc(nextText)}</strong><small>Next expiration</small></span>
    </div>
    <div class="sl-app-id-heading"><b>App IDs on this iPhone</b><small>SideLoader-observed · Apple account quota unavailable</small></div>
    <div class="sl-app-id-list">${profiles.map(profile => {
      const remaining = signingDaysLeft(null, profile.expiry);
      const expiry = signingExpiryText(null, profile.expiry);
      return `<div class="sl-app-id-row"><code>${esc(profile.app_id)}</code><span>${esc(profile.app?.name || profile.bundle_id)}</span><strong>${esc(remaining)}</strong><small>${esc(expiry)}</small></div>`;
    }).join("") || '<div class="sl-app-id-empty">No matching provisioning App IDs were reported by this iPhone.</div>'}</div>
  </section>`;
}

function importedIpaRemoveButton(app) {
  const key = "app:" + app.id;
  const armed = confirmRemove === key;
  return `<button class="iconbtn ${armed ? "armed" : ""}" data-remove="${esc(key)}" aria-label="Remove ${esc(app.name)}">${armed ? "Remove" : ic("trash-outline", 20)}</button>`;
}

function sideLoaderVersionStrip() {
  const core = S.sideloop_build || {};
  const backend = S.altserver_build || {};
  const state = altserverUpdateInfo?.status || "not_checked";
  const flag = state === "update_available" ? "update" :
    state === "up_to_date" ? "current" : state === "not_checked" ? "unchecked" : "unknown";
  const status = state === "update_available" ? "UPDATE AVAILABLE" :
    state === "up_to_date" ? "Up to date" : state === "not_checked" ? "Not checked" : "Check unavailable";
  const coreCommit = core.revision ? core.revision.slice(0, 10) : "unknown";
  const backendCommit = backend.revision ? backend.revision.slice(0, 10) : "unknown";
  return `<div class="sl-compact-versions" aria-label="Installed components and update status">
    <div class="sl-compact-left" title="Sideloop upstream ${esc(coreCommit)} with SideLoader overlay">
      <a href="https://github.com/ssnanda/sideloader" target="_blank" rel="noopener noreferrer">SideLoader ${esc(core.side_loader_version || "unknown")}</a>
      <span>· Sideloop ${esc(coreCommit)}</span>
    </div>
    <div class="sl-compact-right" title="Pinned AltServer-Linux NG revision ${esc(backendCommit)}">
      <a href="https://github.com/jaakkopalvaila/AltServer-Linux/tree/ng" target="_blank" rel="noopener noreferrer">AltServer NG ${esc(backendCommit)}</a>
      <span class="sl-update-status ${flag}">${status}</span>
      <button type="button" class="cap" id="sideloader-compact-altserver-check" ${altserverChecking ? "disabled" : ""}>${altserverChecking ? "Checking…" : "Check updates"}</button>
    </div>
    ${altserverUpdateInfo?.message ? `<div class="sl-compact-message">${esc(altserverUpdateInfo.message)} <span>Checking does not install updates.</span></div>` : ""}
  </div>`;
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

function deviceAppsManager() {
  if (S.remote_server?.enabled) return remoteAppsManager();
  const devs = S.registered || [];
  const chosen = devs.find(d => d.udid === deviceAppTarget) || slPreferredDevice(devs);
  if (!chosen) return `<div class="foot">Connect an iPhone in Step 1 before managing apps.</div>`;
  const udid = chosen.udid;
  if (String(chosen.name || "").trim() === "S" && chosen.live?.reachable &&
      !deviceAppScannedFor && !deviceAppBusy) queueMicrotask(() => scanDeviceApps(udid));
  queueMicrotask(() => slMaybeAutoUpdate());
  const scanned = deviceAppScannedFor === udid;
  const result = new Map();
  if (scanned) for (const row of deviceAppRows) {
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
  const rows = [...result.values()].filter(deviceAppIsSideloaded).sort((a,b)=>a.name.localeCompare(b.name));
  const availableUpdates = rows.filter(row => slAvailableUpdate(row));
  const resignable = rows.filter(row => row.managed && row.installed);
  const busy = deviceAppBusy || Boolean(S.job?.running || S.watcher?.running);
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
      <label for="sideloader-app-device">iPhone</label>
      <select class="fi" id="sideloader-app-device">${devs.map(d=>`<option value="${esc(d.udid)}" ${d.udid===udid?"selected":""}>${esc(d.name||d.udid.slice(0,8))}</option>`).join("")}</select>
      <button type="button" class="cap" id="sideloader-device-app-scan" ${busy?"disabled":""}>${deviceAppBusy?"Scanning…":"Scan iPhone"}</button>
      <button type="button" class="cap" id="sideloader-check-app-updates" ${busy||sourceCatalogBusy?"disabled":""}>${sourceCatalogBusy?"Checking…":"Check updates"}</button>
      <button type="button" class="cap" id="sideloader-resign-all" ${busy||!resignable.length?"disabled":""}>Re-sign all</button>
      <button type="button" class="cap solid" id="sideloader-add-app" ${busy?"disabled":""}>${appAddOpen?"Close":"Add app"}</button>
    </div>
    ${slDeviceProblemCard(devs.find(d => d.udid === udid), deviceAppError)}
    ${sourceCatalogError?`<div class="foot" style="color:var(--red)">Update check: ${esc(sourceCatalogError)}</div>`:""}
    ${scanned && sourceCatalogLoaded && availableUpdates.length ? `<div class="sl-update-summary">${availableUpdates.length} update${availableUpdates.length===1?"":"s"} available from saved sources</div>` : ""}
    <div class="sl-installed-title"><b>Installed apps</b>${scanned?`<span>${rows.length}</span>`:""}</div>
    ${!scanned?'<div class="sl-empty-installed">Scan this iPhone to show installed apps and signing time remaining.</div>':""}
    <div class="list sl-app-list">${rows.map(row=>{
      const canResign = Boolean(row.managed || row.sourceMatch);
      const button = canResign ? "Re-sign" : "Remove";
      const disabled = busy || (!row.managed && !row.relatedManaged && !scanned);
      const target = row.managed?.targets?.find(t => t.udid === udid);
      const update = slAvailableUpdate(row);
      const latestSource = slLatestSource(row);
      const deviceSigning = signingDaysLeft(target, row.signing_expiry);
      const expiryText = signingExpiryText(target, row.signing_expiry);
      const release = slVersionRelease(row.version, latestSource?.version === row.version ? latestSource.date : row.sourceMatch?.date);
      return `<div class="sl-app-entry" data-bundle="${esc(row.bundle_id)}">
        <span class="sl-app-detail"><span class="sl-installed-main"><b>${esc(row.name)}</b><strong class="sl-signing-days">${esc(deviceSigning)}</strong></span><small>${esc(expiryText)}${release?" · "+esc(release):""}</small>
          ${update ? `<small class="sl-app-update-hint">Update: ${esc(slVersionRelease(update.version, update.date))}</small>` :
            latestSource ? `<small class="sl-app-source-hint">Latest: ${esc(slVersionRelease(latestSource.version, latestSource.date) || "Version unspecified")}</small>` : ""}
        </span>
        <span class="sl-app-actions">
          <button type="button" class="cap ${row.installed?"":"solid"}" ${row.sourceMatch&&!row.managed?`data-device-source-action="${esc(row.sourceMatch.bundleIdentifier)}"`:`data-device-app-action="${esc(row.managed?.bundle_id || row.bundle_id)}"`} ${disabled?"disabled":""}>${button}</button>
          ${latestSource ? `<button type="button" class="cap sl-update-action" data-device-app-reinstall="${esc(row.bundle_id)}" ${busy||sourceCatalogBusy?"disabled":""}>${slAutoUpdatingBundle===row.managed?.bundle_id?"Updating…":"Reinstall latest"}</button>` : ""}
          ${canResign?`<button type="button" class="cap sl-uninstall" data-device-app-remove="${esc(row.bundle_id)}" ${busy?"disabled":""}>Uninstall</button>`:""}
        </span>
      </div>`;
    }).join("")}</div>
    ${scanned ? sideLoaderAppIdPanel(rows) : ""}
    ${appAddOpen?`<div class="sl-add-apps">${catalogMarkup}${importedMarkup}</div>`:""}
  </div>`;
}

async function scanDeviceApps(udid) {
  if (!udid || deviceAppBusy) return;
  deviceAppBusy = true;
  deviceAppError = "";
  render();
  try {
    const r = await api("/api/device/apps?device=" + encodeURIComponent(udid));
    deviceAppRows = r.apps || [];
    deviceAppIds = r.app_ids || [];
    deviceAppScannedFor = udid;
    deviceAppTarget = udid;
    deviceAppSelected = new Set(deviceAppRows.map(row => row.bundle_id));
  } catch (e) {
    deviceAppRows = [];
    deviceAppIds = [];
    deviceAppScannedFor = null;
    deviceAppError = e.message || "Cannot scan installed apps";
  } finally {
    deviceAppBusy = false;
    render();
    if (deviceAppScannedFor === udid) {
      if (!sourceCatalogLoaded && !sourceCatalogBusy) await loadSourceCatalog();
      else queueMicrotask(() => slMaybeAutoUpdate());
    }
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
