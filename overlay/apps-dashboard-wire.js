  /* SideLoader Apps events v1 */
  on("sl-system", "ontoggle", e => { slSystemOpen = e.target.open; });
  for (const [selector, open] of [[".sl-app-ids", slAppIdsOpen], [".sl-phone-away[data-phone]", slAwayOpen]])
    root.querySelectorAll(selector).forEach(box => box.ontoggle = e => {
      if (e.target === box) open[box.open ? "add" : "delete"](slPhoneOf(box));
    });
  slLive();
  if (!slLiveTimer) slLiveTimer = setInterval(slLive, 1000);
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
    const udid = slPreferredDevice()?.udid;
    if (app && udid) slInstall(app, udid, true);
  });
  root.querySelectorAll("[data-remote-latest]").forEach(button => button.onclick = () => {
    const app = (S.apps || []).find(item => item.id === button.dataset.remoteLatest);
    const udid = slPreferredDevice()?.udid;
    if (app && udid) slScreen("confirm", {
      appId: app.id, name: app.name, udid, installed:true,
      remoteAction:"latest", sourceId:button.dataset.remoteSource || ""
    });
  });
  root.querySelectorAll("[data-remote-reinstall]").forEach(button => button.onclick = () => {
    const app = (S.apps || []).find(item => item.id === button.dataset.remoteReinstall);
    const udid = slPreferredDevice()?.udid;
    if (app && udid) slScreen("confirm", {
      appId: app.id, name: app.name, udid, installed:true,
      remoteAction:"install"
    });
  });
  root.querySelectorAll("[data-add-phone]").forEach(button => button.onclick = () => {
    slAddPhone = button.dataset.addPhone;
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
      setTimeout(() => { if (button.isConnected) button.textContent = "Copy"; }, 2000);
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
    if (selected) importSourceApp(selected, true, false, slPhoneOf(button));
  });
  root.querySelectorAll("[data-imported-app]").forEach(button => button.onclick = () => {
    const app = (S.apps || []).find(item => item.id === button.dataset.importedApp);
    const udid = slPhoneOf(button);
    if (!app || !udid) return;
    const installed = (slPhones[udid]?.rows || []).some(row =>
      deviceBundleMatches(row.bundle_id, app.bundle_id) || normalizedAppName(row.name) === normalizedAppName(app.name));
    singleAppSigning(app, udid, installed);
  });
  on("sideloader-device-app-scan", "onclick", () => {
    slScanLogUntil = Date.now() + 120000;
    slShowActivity();
    slRescanPhones();
    slScanNext();
  });
  on("sideloader-all-installed-apps", "onclick", slOpenInstalledApps);
  on("sideloader-check-app-updates", "onclick", () => loadSourceCatalog());
  on("sl-update-every", "onchange", e =>
    act(() => api("/api/settings", {json:{update_minutes:Number(e.target.value)}})));
  root.querySelectorAll("[data-source-reinstall]").forEach(button => button.onclick = () => {
    const selected = sourceCatalog.find(app =>
      app.bundleIdentifier === button.dataset.sourceReinstall &&
      app.source_id === button.dataset.sourceId);
    if (selected) importSourceApp(selected, true, true, slPhoneOf(button));
  });
  root.querySelectorAll("[data-device-app-reinstall]").forEach(button => button.onclick = () => {
    const udid = slPhoneOf(button);
    const row = slPhoneRows(udid).find(item => item.bundle_id === button.dataset.deviceAppReinstall);
    if (!row?.managed || !row.installed)
      return toast("Reinstall only applies to confirmed installed apps.");
    const latest = slLatestSource(row);
    if (!latest) return toast("No matching saved GitHub/AltStore source. Add a source first.");
    importSourceApp(latest, true, true, udid);
  });
  root.querySelectorAll("[data-resign-all]").forEach(button =>
    button.onclick = () => slStartBackgroundResignAll(slPhoneOf(button)));
  root.querySelectorAll("[data-device-app-action]").forEach(button => button.onclick = () => {
    const bundle = button.dataset.deviceAppAction, udid = slPhoneOf(button);
    const app = (S.apps || []).find(item => item.bundle_id === bundle);
    const rows = slPhoneRows(udid);
    if (app) singleAppSigning(app, udid, rows.some(row => row.installed && deviceBundleMatches(row.bundle_id, bundle)));
    else if (rows.some(row => row.bundle_id === bundle)) uninstallDeviceApps(udid, [bundle]);
  });
  root.querySelectorAll("[data-device-app-remove]").forEach(button => button.onclick = () =>
    slRemoveApps(slPhoneOf(button), [button.dataset.deviceAppRemove]));
