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

function slRemoteRoute(d) {
  if (d.via_fixed && d.reachable) return ["ok", "Via fixed IP " + d.reachable_host];
  if (d.via_fixed) return ["warn", "Fixed IP answers; phone locked?"];
  if (d.reachable) return ["ok", "Mac reaches it (Wi-Fi/USB)"];
  if (d.listed) return ["warn", "Listed by Mac, not reachable"];
  if (d.reachable_host) return ["ok", "Fixed IP answers " + d.reachable_host];
  if ((d.hosts || []).length) return ["warn", "No address answers"];
  return ["", "Not set"];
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
      <b>${esc(d.name || d.udid)}</b><span class="sl-ra-badge ${rl}">${esc(rt)}</span>
      <input class="fi" id="${esc(id)}" list="sl-nb-peers" autocomplete="off" spellcheck="false"
        placeholder="iPhone NetBird IP, home Wi-Fi IP" value="${esc((d.hosts || []).join(", "))}">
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
    <h4>iPhones: fixed addresses</h4>${phones}
    <h4>NetBird peers</h4>${peerRows}
    <details class="sl-ra-help"><summary>How it works</summary><ol>
      <li>NetBird on the Mac and the iPhone, same NetBird network.</li>
      <li>The iPhone was trusted on this Mac over USB once, with "Show this iPhone when on Wi-Fi" on.</li>
      <li>Enter the iPhone's NetBird IP (from the peers list), optionally its home Wi-Fi IP. The first address that answers on port 62078 is used.</li>
      <li>On the same Wi-Fi the Mac reaches the iPhone directly; fixed addresses are only used when the Mac doesn't list it.</li>
      <li>Away from home, keep NetBird connected and the iPhone unlocked. iOS can pause NetBird in the background, so automatic renewals may wait.</li>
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
