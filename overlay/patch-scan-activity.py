#!/usr/bin/env python3
"""Write Scan Again and Scan iPhones results to Activity (state/refresh.log).

- POST /api/devices/scan (Scan Again) waits for any running scan, scans, then logs one line
  per registered iPhone (connected / locked / not seen, with the route) and a hint when the
  Mac relay lists no iPhones at all.
- GET /api/device/apps?log=1 (Scan iPhones; the button adds log=1 for two minutes) logs the
  start, the app count or the error. Automatic background scans stay out of Activity.
- The Scan Again button opens the Activity dock and reloads it while the scan runs.

Run AFTER patch-remote-access.py (it reuses the connection label from that block when present).
Repeatable: the server block is refreshed on every build. Logs only device names, routes and
counts; never credentials, pairing records or signing state.
"""
from pathlib import Path
import sys

if len(sys.argv) != 2:
    sys.exit("Usage: patch-scan-activity.py <sideloop-checkout>")
checkout = Path(sys.argv[1])
server_path = checkout / "sideloop" / "server.py"
index_path = checkout / "sideloop" / "index.html"
s, h = server_path.read_text(), index_path.read_text()


def fail(label, detail):
    sys.exit(f"Scan activity patch {label}: {detail}; nothing was written")


START, END = "# SideLoader scan activity v1 start\n", "# SideLoader scan activity v1 end\n"
SERVER = START + '''_SL_SA_LOG = config.STATE / "refresh.log"


def _sl_sa_note(text):
    """Append one Activity line in refresh.sh's format; never follow a symlink."""
    line = time.strftime("%Y-%m-%d %H:%M:%S") + " [Scan] " + " ".join(str(text).split())[:400] + "\\n"
    try:
        _SL_SA_LOG.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(_SL_SA_LOG, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            os.write(fd, line.encode("utf-8", "replace"))
        finally:
            os.close(fd)
    except OSError:
        pass


def _sl_sa_route(d):
    c = d.get("connection") or {}
    if not c.get("type"):
        return ""
    name = "USB cable" if c["type"] == "USB" else c["type"]
    return " via " + name + (" " + c["address"] if c.get("address") else "")


def _sl_sa_line(d):
    name = d.get("name") or d.get("udid")
    live = d.get("live")
    if not live:
        return f"{name}: not seen (Away)"
    if live.get("reachable"):
        return f"{name}: connected{_sl_sa_route(d)}"
    return f"{name}: listed but not answering (locked, or Trust needed){_sl_sa_route(d)}"


def _sl_sa_scan(app, data):
    _sl_sa_note("Scan Again: looking for iPhones")
    started = time.time()
    # A background scan may be running; wait for it so this one really runs.
    while app.health.snapshot().get("scanning") and time.time() - started < 90:
        time.sleep(0.5)
    app.health.scan()
    status = _sl_ra_status() if "_sl_ra_status" in globals() else None
    netbird = (status or {}).get("netbird") or {}
    peers = netbird.get("peers") or []
    _sl_sa_note("NetBird: state=" + str(netbird.get("state") or "unavailable") +
                " management=" + ("connected" if netbird.get("management_connected") else "disconnected") +
                " local_ip=" + str(netbird.get("ip") or "none") +
                " peers=" + str(len(peers)))
    for peer in peers:
        _sl_sa_note("NetBird peer: name=" + str(peer.get("name") or "unnamed") +
                    " ip=" + str(peer.get("ip") or "none") +
                    " status=" + str(peer.get("status") or "unknown") +
                    " connected=" + str(bool(peer.get("connected"))) +
                    " path=" + str(peer.get("connection") or "none"))
    relay = {str(r.get("udid") or "").lower(): r for r in (status or {}).get("static") or []
             if isinstance(r, dict)}
    state = app.state()
    pending = [d for d in state.get("registered") or []
               if not d.get("live") and (relay.get(d["udid"].lower()) or {}).get("auto_host")
               and not (relay.get(d["udid"].lower()) or {}).get("error")]
    if pending:
        # The relay found these on the LAN and checks them every 10 s; give it one round.
        for d in pending:
            _sl_sa_note(f"{d.get('name')}: found a LAN address at {relay[d['udid'].lower()]['auto_host']}; "
                        "waiting for the Mac relay to confirm")
        time.sleep(12)
        app.health.scan()
        state = app.state()
    snapshot = app.health.snapshot()
    if not snapshot.get("muxer"):
        _sl_sa_note("Device service not reachable: is the Mac relay running? (bin/lib/macos-relay.sh install)")
    registered = state.get("registered") or []
    for d in registered:
        _sl_sa_note(_sl_sa_line(d))
        row = relay.get(d["udid"].lower()) or {}
        _sl_sa_note(f"{d.get('name')}: route details: mac_listed={bool(d.get('live'))} "
                    f"apple_service_reachable={bool((d.get('live') or {}).get('reachable'))} "
                    f"configured_hosts={len(row.get('hosts') or [])} "
                    f"discovered_host={row.get('auto_host') or 'none'} "
                    f"answering_host={row.get('reachable_host') or 'none'} "
                    f"fixed_route_in_use={bool(row.get('in_use'))}")
        if not d.get("live"):
            errors = row.get("errors")
            if not isinstance(errors, dict):  # older relay: one error, first address tried
                tried = (row.get("hosts") or []) + ([row["auto_host"]] if row.get("auto_host") else [])
                errors = {tried[0]: row["error"]} if tried and row.get("error") else {}
            fixed = set(row.get("hosts") or [])
            for host, error in errors.items():
                kind = "fixed IP" if host in fixed else "discovered/cached LAN address"
                _sl_sa_note(f"{d.get('name')}: {kind} {host} did not answer: {error}")
    known = {str(d.get("udid") or "").lower() for d in registered}
    for d in snapshot.get("devices") or []:
        if str(d.get("udid") or "").lower() not in known:
            _sl_sa_note(f"{d.get('name') or d.get('udid')}: found, not added")
    if status is not None and not status.get("listed") and not any(d.get("live") for d in registered):
        _sl_sa_note("The Mac lists no iPhones. On Wi-Fi, unlock the iPhone and scan again; "
                    "a sleeping iPhone is not listed. Or plug it in.")
    _sl_sa_note(f"Scan done in {time.time() - started:.0f} s")
    return {"ok": True}


def _sl_sa_inventory(udid, noted):
    if not noted:
        return device_app_inventory.inventory(udid, include_app_ids=True)
    name = store.device_name(udid)
    _sl_sa_note(f"Scan iPhones: reading apps on {name}")
    try:
        result = device_app_inventory.inventory(udid, include_app_ids=True)
    except Exception as e:
        _sl_sa_note(f"{name}: could not read apps: {e}")
        raise
    _sl_sa_note(f"{name}: {len(result.get('apps') or [])} apps read")
    return result


_sl_sa_routes = App.routes


def _sl_sa_routes_with_log(self):
    routes = _sl_sa_routes(self)
    routes["/api/devices/scan"] = lambda data: _sl_sa_scan(self, data)
    return routes


App.routes = _sl_sa_routes_with_log
''' + END

for needed in ("class App", "    def routes(self):", '"/api/devices/scan": self.scan,', "import os\n",
               "import time\n", "import urllib.parse\n", "from . import device_app_inventory", "store.device_name"):
    if needed not in s:
        fail("server", f"{needed.strip()!r} not found")
if s.count(START) > 1 or s.count(END) > 1:
    fail("server", "duplicate markers")
a = s.find(START)
if a >= 0:
    b = s.find(END, a)
    if b < 0:
        fail("server", "unterminated block")
    s = s[:a] + SERVER + s[b + len(END):]
else:
    s = s.rstrip("\n") + "\n\n\n" + SERVER

INV_OLD = "return self.send(200, device_app_inventory.inventory(udid, include_app_ids=True))"
INV_NEW = ('return self.send(200, _sl_sa_inventory(udid, urllib.parse.parse_qs(query).get("log") == ["1"]))'
           "  # SideLoader scan activity")
if INV_NEW not in s:
    if s.count(INV_OLD) != 1:
        fail("server", f"phone apps route: expected one anchor, got {s.count(INV_OLD)}")
    s = s.replace(INV_OLD, INV_NEW, 1)

SCAN_OLD = 'on("scan", "onclick", () => act(() => api("/api/devices/scan", {json:{}})));'
SCAN_NEW = ('on("scan", "onclick", () => act(async () => { /* SideLoader scan activity */\n'
            '    slShowActivity();\n'
            '    const done = api("/api/devices/scan", {json:{}});\n'
            '    setTimeout(loadLogs, 500);\n'
            '    try { await done; } finally { await loadLogs(); }\n'
            '  }));')
if SCAN_NEW not in h:
    if h.count(SCAN_OLD) != 1:
        fail("dashboard", f"Scan Again handler: expected one anchor, got {h.count(SCAN_OLD)}")
    h = h.replace(SCAN_OLD, SCAN_NEW, 1)
if "function slShowActivity()" not in h:
    fail("dashboard", "slShowActivity() missing; run patch-apps-dashboard.py first")

server_path.write_text(s)
index_path.write_text(h)
print("Scan Again / Scan iPhones results go to Activity (repeatable).")
