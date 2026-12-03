/* SideLoader remote access v1 start */
/* Remote access over NetBird: this Mac's NetBird details (read by the Mac relay with
   `netbird status --json`), its peers, and each iPhone's fixed addresses, which the relay
   uses when macOS does not list the iPhone (another network over NetBird, or a dropped Wi-Fi). */
let slRemoteOpen = false;

function slRemoteBadge(ra) {
  const nb = ra.netbird;
  if (!ra.updated) return ["warn", "Mac relay not reporting"];
  if (!nb) return ["warn", "NetBird not installed on the Mac"];
  if (nb.state === "Connected" && nb.ip) return ["ok", "NetBird " + nb.ip];
  if (nb.state === "NeedsLogin") return ["warn", "NetBird: Mac not signed in"];
  return ["warn", "NetBird: " + (nb.state || "unknown")];
}

// "USB cable", "Wi-Fi 2600:…", "NetBird 100.…", "Fixed IP …" — how the iPhone is reached now.
// "USB cable", "Same Wi-Fi 2600:…", "NetBird 100.…", "Fixed IP …": the route in use now.
function slConnText(c) {
  if (!c || !c.type) return "";
  const name = c.type === "USB" ? "USB cable" : c.type;
  return c.address ? name + " " + c.address : name;
}
function slConnSuffix(d) {
  const text = slConnText(d && d.connection);
  return text ? " · " + text : "";
}
function slRemoteRoute(d) {
  const c = d.connection;
  if (c && d.reachable) return ["ok", slConnText(c)];
  if (c) return ["warn", "Locked · " + slConnText(c)];
  if (d.listed) return ["warn", "Listed by Mac, not reachable"];
  if ((d.hosts || []).length) return ["warn", "Away · no address answers"];
  return ["", "Away"];
}

function slRemoteView() {
  const ra = S.remote_access;
  if (!ra) return "";
  const nb = ra.netbird || null, port = ra.ui_port;
  const [level, label] = slRemoteBadge(ra);
  const peers = (nb && nb.peers) || [];
  const urls = nb && nb.state === "Connected"
    ? [nb.ip, nb.fqdn].filter(Boolean).map(h => `http://${h}:${port}`) : [];
  const mac = `<div class="sl-ra-grid">
      <span>Mac NetBird IP</span><b>${esc(nb && nb.ip || "—")}</b>
      <span>Mac NetBird name</span><b>${esc(nb && nb.fqdn || "—")}</b>
      <span>Dashboard via NetBird</span><b>${urls.length ? urls.map(u => `<code>${esc(u)}</code>`).join(" ") : "—"}</b>
    </div>${nb && nb.state !== "Connected" ? `<p class="sl-ra-hint">On the Mac run <code>netbird up</code> (or sign in from the NetBird menu).</p>` : ""}`;
  const phones = (ra.devices || []).map(d => {
    const [rl, rt] = slRemoteRoute(d);
    const id = "sl-fixed-" + d.udid;
    return `<div class="sl-ra-phone">
      <b>${esc(d.name || d.udid)}</b><span class="sl-ra-badge ${rl}" title="${esc(rt)}">${esc(rt)}</span>
      <input class="fi" id="${esc(id)}" list="sl-nb-peers" autocomplete="off" spellcheck="false"
        placeholder="Optional: local IPs to try (e.g. home Wi-Fi IP)" value="${esc((d.hosts || []).join(", "))}">
      <button type="button" class="cap" data-remote-save="${esc(d.udid)}">Save</button>
    </div>`;
  }).join("") || `<p class="sl-ra-hint">Add an iPhone first.</p>`;
  const peerRows = peers.length ? `<table class="sl-ra-peers"><thead><tr><th>Peer</th><th>NetBird IP</th><th>Status</th></tr></thead><tbody>${
    peers.map(p => `<tr><td>${esc(p.name || "—")}</td><td><code>${esc(p.ip)}</code></td><td>${p.connected ? "Connected" + (p.connection ? " · " + esc(p.connection) : "") : esc(p.status || "Offline")}</td></tr>`).join("")
  }</tbody></table>` : `<p class="sl-ra-hint">${nb && nb.state === "Connected" ? "No peers reported." : "Peers appear once the Mac is connected to NetBird."}</p>`;
  return `<details class="sect sl-remote" id="sl-remote" ${slRemoteOpen ? "open" : ""}>
    <summary><b>Remote access</b><span class="sl-ra-badge ${level}">${esc(label)}</span></summary>
    <datalist id="sl-nb-peers">${peers.map(p => `<option value="${esc(p.ip)}">${esc(p.name)}</option>`).join("")}</datalist>
    ${mac}
    <h4>iPhones: connection now</h4>${phones}
    <h4>NetBird peers</h4>${peerRows}
    <details class="sl-ra-help"><summary>How it works</summary><ol>
      <li>NetBird on the Mac and the iPhone, same NetBird network.</li>
      <li>The iPhone was trusted on this Mac over USB once, with "Show this iPhone when on Wi-Fi" on.</li>
      <li><b>Installs and renewals need the iPhone on the Mac's local network</b> (Wi-Fi or USB). iOS refuses the install protocol (lockdown, port 62078) over NetBird; tested 2026-12-03.</li>
      <li>Over NetBird you can open this dashboard from anywhere (address above).</li>
      <li>Optional local addresses help when macOS stops listing an iPhone that is still on the Wi-Fi.</li>
      <li>On the same Wi-Fi the Mac reaches the iPhone directly; fixed addresses are only used when the Mac doesn't list it.</li>
    </ol></details>
  </details>`;
}

const slRemoteBaseAppsView = appsView;
// The Apple page is built by an inner appsView() call (see slPlatformView); add the panel once, there.
appsView = function () {
  const html = slRemoteBaseAppsView();
  return slPlatformInner ? html + slRemoteView() : html;
};

document.addEventListener("toggle", e => { if (e.target && e.target.id === "sl-remote") slRemoteOpen = e.target.open; }, true);
document.addEventListener("click", async e => {
  const button = e.target.closest && e.target.closest("[data-remote-save]");
  if (!button) return;
  const udid = button.dataset.remoteSave;
  const input = document.getElementById("sl-fixed-" + udid);
  const hosts = (input ? input.value : "").split(/[\s,]+/).map(h => h.trim()).filter(Boolean);
  button.disabled = true;
  try {
    await api("/api/remote-access/device", {json: {udid, hosts}});
    button.textContent = "Saved";
    await refresh();
    lastPage = null; render();
  } catch (err) {
    slMessage("Could not save addresses", err.message);
  } finally {
    button.disabled = false;
  }
});
/* SideLoader remote access v1 end */
