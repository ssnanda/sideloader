  on("sideloader-remote-refresh", "onclick", () => refresh());
  on("sideloader-remote-diagnose", "onclick", () => {
    act(async () => {
      const status = await api("/api/remote/status");
      const port = status.transport?.tcp_reachable ? "VPN TCP reachable" : "VPN TCP unavailable";
      const pairing = status.paired && status.reachable ? "RemotePairing connected" : "RemotePairing unavailable";
      slMessage("Remote iPhone diagnostics", port + " · " + pairing + ". " +
        (status.transport?.message || status.message || "Check VPN connectivity and pairing."));
    });
  });
  root.querySelectorAll("[data-remote-resign]").forEach(button => button.onclick = () => {
    const app = (S.apps || []).find(item => item.id === button.dataset.remoteResign);
    const udid = (S.registered || [])[0]?.udid;
    if (app && udid) slInstall(app, udid, true);
  });
  root.querySelectorAll("[data-remote-latest]").forEach(button => button.onclick = () => {
    const app = (S.apps || []).find(item => item.id === button.dataset.remoteLatest);
    const udid = (S.registered || [])[0]?.udid;
    if (app && udid) slScreen("confirm", {
      appId: app.id, name: app.name, udid, installed:true,
      remoteAction:"latest", sourceId:button.dataset.remoteSource || ""
    });
  });
  root.querySelectorAll("[data-remote-reinstall]").forEach(button => button.onclick = () => {
    const app = (S.apps || []).find(item => item.id === button.dataset.remoteReinstall);
    const udid = (S.registered || [])[0]?.udid;
    if (app && udid) slScreen("confirm", {
      appId: app.id, name: app.name, udid, installed:true,
      remoteAction:"install"
    });
  });
  on("sideloader-compact-altserver-check", "onclick", () => {
    if (altserverChecking) return;
    altserverChecking = true;
    render();
    act(async () => {
      try {
        altserverUpdateInfo = await api("/api/altserver/check-updates", {json:{}});
      } finally { altserverChecking = false; }
    });
  });
  on("sideloader-app-device", "onchange", e => {
    deviceAppTarget = e.target.value;
    deviceAppRows = [];
    deviceAppIds = [];
    deviceAppScannedFor = null;
    deviceAppSelected = new Set();
    deviceAppError = "";
    render();
  });
  on("sideloader-add-app", "onclick", () => {
    appAddOpen = !appAddOpen;
    if (appAddOpen && !sourceCatalogLoaded && !sourceCatalogBusy) loadSourceCatalog();
    render();
  });
  on("sideloader-import-ipa", "onclick", () => root.querySelector("#file")?.click());
  root.querySelectorAll("[data-copy-device-command]").forEach(button => button.onclick = async () => {
    const command = button.dataset.copyDeviceCommand;
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(command);
      } else {
        const input = document.createElement("textarea");
        input.value = command;
        input.setAttribute("readonly", "");
        input.style.position = "fixed";
        input.style.opacity = "0";
        document.body.appendChild(input);
        input.select();
        if (!document.execCommand("copy")) throw new Error("copy unavailable");
        input.remove();
      }
      button.textContent = "Copied";
      setTimeout(() => { if (button.isConnected) button.textContent = "Copy command"; }, 2000);
    } catch (_) {
      toast("Could not copy automatically. Select the command and copy it.");
    }
  });
  root.querySelectorAll("[data-source-app]").forEach(button => button.onclick = () => {
    const selected = sourceCatalog.find(app => app.bundleIdentifier === button.dataset.sourceApp);
    if (selected) importSourceApp(selected);
  });
  root.querySelectorAll("[data-device-source-action]").forEach(button => button.onclick = () => {
    const selected = sourceCatalog.find(app => app.bundleIdentifier === button.dataset.deviceSourceAction);
    if (selected) importSourceApp(selected, true);
  });
  root.querySelectorAll("[data-imported-app]").forEach(button => button.onclick = () => {
    const app = (S.apps || []).find(item => item.id === button.dataset.importedApp);
    const d = root.querySelector("#sideloader-app-device");
    if (!app || !d) return;
    const installed = deviceAppScannedFor === d.value && deviceAppRows.some(row =>
      deviceBundleMatches(row.bundle_id, app.bundle_id) || normalizedAppName(row.name) === normalizedAppName(app.name));
    singleAppSigning(app, d.value, installed);
  });
  on("sideloader-device-app-scan", "onclick", () => {
    const d = root.querySelector("#sideloader-app-device");
    if (d) scanDeviceApps(d.value);
  });
  on("sideloader-check-app-updates", "onclick", () => loadSourceCatalog());
  root.querySelectorAll("[data-source-reinstall]").forEach(button => button.onclick = () => {
    const selected = sourceCatalog.find(app =>
      app.bundleIdentifier === button.dataset.sourceReinstall &&
      app.source_id === button.dataset.sourceId);
    const d = root.querySelector("#sideloader-app-device");
    if (selected && d && deviceAppScannedFor === d.value)
      importSourceApp(selected, true, true, d.value);
  });
  root.querySelectorAll("[data-device-app-reinstall]").forEach(button => button.onclick = () => {
    const d = root.querySelector("#sideloader-app-device");
    if (!d || deviceAppScannedFor !== d.value) return toast("Scan this iPhone first.");
    const bundle = button.dataset.deviceAppReinstall;
    const installed = deviceAppRows.find(row => row.bundle_id === bundle);
    const saved = (S.apps || []).find(app => installed &&
      deviceBundleMatches(installed.bundle_id, app.bundle_id));
    if (!installed || !saved || saved.targets?.every(t =>
        t.udid !== d.value || t.installation?.state !== "installed"))
      return toast("Reinstall only applies to confirmed installed apps.");
    const latest = slLatestSource({...installed, managed:saved, installed:true, scanReported:true});
    if (!latest) return toast("No matching saved GitHub/AltStore source. Add a source first.");
    importSourceApp(latest, true, true, d.value);
  });
  on("sideloader-resign-all", "onclick", () => {
    const d = root.querySelector("#sideloader-app-device");
    if (d) slStartBackgroundResignAll(d.value);
  });
  root.querySelectorAll("[data-device-app-pick]").forEach(input => input.onchange = e => {
    const bundle = e.target.dataset.deviceAppPick;
    if (e.target.checked) deviceAppSelected.add(bundle);
    else deviceAppSelected.delete(bundle);
    render();
  });
  root.querySelectorAll("[data-device-app-action]").forEach(button => button.onclick = async () => {
    const bundle = button.dataset.deviceAppAction;
    const d = root.querySelector("#sideloader-app-device");
    if (!d) return;
    const app = (S.apps || []).find(x=>x.bundle_id === bundle);
    if (app) {
      singleAppSigning(app, d.value, Boolean(app.targets?.some(t=>t.udid===d.value && t.installation?.state==="installed") && deviceAppScannedFor===d.value && deviceAppRows.some(x=>deviceBundleMatches(x.bundle_id,bundle))));
    } else if (deviceAppScannedFor === d.value && deviceAppRows.some(x=>x.bundle_id===bundle)) {
      try { await uninstallDeviceApps(d.value,[bundle]); } catch(e) { toast(e.message); }
    }
  });
  root.querySelectorAll("[data-device-app-remove]").forEach(button => button.onclick = () => {
    const d = root.querySelector("#sideloader-app-device");
    if (!d || deviceAppScannedFor !== d.value) return toast("Scan this iPhone first.");
    const bundle = button.dataset.deviceAppRemove;
    if (deviceAppRows.some(row => row.bundle_id === bundle)) slRemoveApps(d.value, [bundle]);
  });
  on("sideloader-device-app-sync", "onclick", async () => {
    const d = root.querySelector("#sideloader-app-device");
    if (!d || deviceAppScannedFor !== d.value || deviceAppBusy) return toast("Scan this iPhone first.");
    const removed = deviceAppRows.filter(row=>!deviceAppSelected.has(row.bundle_id)).map(row=>row.bundle_id);
    const missing = (S.apps||[]).filter(app=>!deviceAppRows.some(row=>deviceBundleMatches(row.bundle_id,app.bundle_id)) && deviceAppSelected.has(app.bundle_id));
    if (missing.length>1) return toast("Select only one missing IPA per sync to avoid repeated Apple sign-ins.");
    if (missing.length && S.signing_guard?.blocked) return slScreen("paused",{appId:missing[0].id,name:missing[0].name,udid:d.value,installed:false});
    if (!removed.length && !missing.length) return toast("The selected apps already match the iPhone.");
    if (removed.length) {
      slRemoveApps(d.value, removed, missing.length ? missing[0].id : null);
      return; // Wait for on-screen confirmation; do not uninstall immediately.
    }
    if (missing.length) singleAppSigning(missing[0], d.value, false);
    else slMessage("Already synchronized", "The selected apps already match the iPhone.");
  });
