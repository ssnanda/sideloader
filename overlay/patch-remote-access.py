#!/usr/bin/env python3
"""Remote access panel (NetBird) on the Apps page.

- /api/state gains `remote_access`: this Mac's NetBird details and peers, as reported by the
  Mac relay in /data/host-devices.json (the container cannot see the Mac's NetBird daemon),
  and each registered iPhone's fixed addresses with the one that answered.
- POST /api/remote-access/device {udid, hosts} saves one iPhone's fixed addresses to
  /data/static-devices.json, which the Mac relay re-reads every 10 s.

Run AFTER patch-android.py (it wraps the Apple page via slPlatformInner) and
patch-device-hints.py. Repeatable: marker blocks are refreshed on every build.
Never touches Apple credentials, pairing records or signing state.
"""
from pathlib import Path
import sys

if len(sys.argv) != 3:
    sys.exit("Usage: patch-remote-access.py <sideloop-checkout> <overlay-dir>")
checkout, overlays = Path(sys.argv[1]), Path(sys.argv[2])
server_path = checkout / "sideloop" / "server.py"
index_path = checkout / "sideloop" / "index.html"
s, h = server_path.read_text(), index_path.read_text()


def fail(label, detail):
    sys.exit(f"Remote access patch {label}: {detail}; nothing was written")


def block(source, start, end, content, anchor, label, offset=0, at_end=False):
    """Replace a marker-delimited block, or insert it once (at anchor, or at the end)."""
    if source.count(start) > 1 or source.count(end) > 1:
        fail(label, "duplicate markers")
    a = source.find(start)
    if a >= 0:
        b = source.find(end, a)
        if b < 0:
            fail(label, "unterminated block")
        return source[:a] + content + source[b + len(end):]
    if at_end:
        return source.rstrip("\n") + "\n\n\n" + content
    if source.count(anchor) != 1:
        fail(label, f"expected one insertion point, got {source.count(anchor)}")
    i = source.index(anchor) + offset
    return source[:i] + content + source[i:]


SERVER_START, SERVER_END = "# SideLoader remote access v1 start\n", "# SideLoader remote access v1 end\n"
SERVER = SERVER_START + '''import ipaddress as _sl_ra_ip
import json as _sl_ra_json
import os as _sl_ra_os
import re as _sl_ra_re

_SL_RA_STATUS = config.DATA / "host-devices.json"
_SL_RA_FIXED = config.DATA / "static-devices.json"
_SL_RA_HOST = _sl_ra_re.compile(r"^[A-Za-z0-9.:%-]{1,253}$")


def _sl_ra_status():
    try:
        status = _sl_ra_json.loads(_SL_RA_STATUS.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(status, dict) or time.time() - int(status.get("updated") or 0) > 180:
        return None
    return status


def _sl_ra_fixed_rows():
    try:
        data = _sl_ra_json.loads(_SL_RA_FIXED.read_text())
    except (OSError, ValueError):
        return []
    rows = data.get("devices") if isinstance(data, dict) else None
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _sl_ra_hosts(row):
    hosts = row.get("hosts")
    if hosts is None:
        hosts = [row.get("host")]
    return [h for h in hosts if isinstance(h, str) and _SL_RA_HOST.match(h)][:4]


def _sl_ra_connection(device, status, static_row):
    """How SideLoader reaches the iPhone now: USB cable, Wi-Fi (macOS), or a fixed address
    served by the relay (NetBird when it is in NetBird's 100.64.0.0/10 range)."""
    if not device.get("live"):
        return None
    if static_row.get("in_use") and static_row.get("reachable_host"):
        host = static_row["reachable_host"]
        if _sl_ra_netbird(host):
            return {"type": "NetBird", "address": host}
        # Found on the Mac's own network by its Wi-Fi MAC (macOS didn't list it): same Wi-Fi.
        same = host == static_row.get("auto_host")
        return {"type": "Same Wi-Fi" if same else "Fixed IP", "address": host}
    seen = ((status or {}).get("connections") or {}).get(str(device.get("udid") or "").lower())
    if isinstance(seen, dict) and seen.get("type") == "USB":
        return {"type": "USB", "address": ""}
    if isinstance(seen, dict) and seen.get("type") == "Wi-Fi":
        address = str(seen.get("address") or "")[:64]
        # macOS reaching the phone at a NetBird address is NetBird, not the local Wi-Fi.
        return {"type": "NetBird" if _sl_ra_netbird(address) else "Same Wi-Fi", "address": address}
    return None


def _sl_ra_netbird(host):
    try:
        return _sl_ra_ip.ip_address(host) in _sl_ra_ip.ip_network("100.64.0.0/10")
    except ValueError:
        return False


_sl_ra_state = App.state


def _sl_ra_state_with_remote(self):
    result = _sl_ra_state(self)
    status = _sl_ra_status()
    fixed = {str(r.get("udid") or "").lower(): _sl_ra_hosts(r) for r in _sl_ra_fixed_rows()}
    static = {str(x.get("udid") or "").lower(): x
              for x in (status or {}).get("static") or [] if isinstance(x, dict)}
    netbird = (status or {}).get("netbird")
    for d in result.get("registered") or []:
        d["connection"] = _sl_ra_connection(d, status, static.get(d["udid"].lower()) or {})
    result["remote_access"] = {
        "updated": status.get("updated") if status else None,
        "netbird": netbird if isinstance(netbird, dict) else None,
        "ui_port": config.PORT,
        "devices": [{"udid": d["udid"], "name": d.get("name"),
                     "hosts": fixed.get(d["udid"].lower(), []),
                     "reachable_host": (static.get(d["udid"].lower()) or {}).get("reachable_host"),
                     "auto_host": (static.get(d["udid"].lower()) or {}).get("auto_host"),
                     "via_fixed": bool((static.get(d["udid"].lower()) or {}).get("in_use")),
                     "listed": bool(d.get("live")),
                     "reachable": bool((d.get("live") or {}).get("reachable")),
                     "connection": d.get("connection")}
                    for d in result.get("registered") or []],
    }
    return result


App.state = _sl_ra_state_with_remote


def _sl_ra_save(data):
    udid = store.resolve_device(str(data.get("udid") or "").strip())
    if not udid:
        raise ValueError("unknown iPhone")
    raw = data.get("hosts")
    if not isinstance(raw, list) or len(raw) > 4:
        raise ValueError("give at most 4 addresses")
    hosts = []
    for host in raw:
        host = str(host).strip()
        if not _SL_RA_HOST.match(host):
            raise ValueError(f"not an IP address or host name: {host[:60]}")
        if host not in hosts:
            hosts.append(host)
    rows = [r for r in _sl_ra_fixed_rows() if str(r.get("udid") or "").lower() != udid.lower()]
    if hosts:
        rows.append({"udid": udid, "hosts": hosts})
    temporary = _SL_RA_FIXED.with_name(_SL_RA_FIXED.name + ".tmp")
    temporary.write_text(_sl_ra_json.dumps({"devices": rows}, indent=1) + "\\n")
    _sl_ra_os.replace(temporary, _SL_RA_FIXED)
    return {"ok": True, "udid": udid, "hosts": hosts}


_sl_ra_routes = App.routes


def _sl_ra_routes_with_remote(self):
    routes = _sl_ra_routes(self)
    routes["/api/remote-access/device"] = _sl_ra_save
    return routes


App.routes = _sl_ra_routes_with_remote
''' + SERVER_END

for needed in ("class App", "    def state(self):", "    def routes(self):", "config.DATA", "store."):
    if needed not in s:
        fail("server", f"{needed.strip()!r} not found")
s = block(s, SERVER_START, SERVER_END, SERVER, None, "server", at_end=True)

if "function appsView() {" not in h or "\nfunction wire() {" not in h or "let slPlatformInner" not in h:
    fail("dashboard", "Apps view, wire() or the Apple/Android switch not found")
ui = (overlays / "remote-ui.js").read_text().rstrip("\n") + "\n"
h = block(h, "/* SideLoader remote access v1 start */", "/* SideLoader remote access v1 end */\n", ui,
          "\nfunction wire() {", "UI", offset=1)
css = (overlays / "remote.css").read_text().rstrip("\n") + "\n"
h = block(h, "/* SideLoader remote access v1 css start */", "/* SideLoader remote access v1 css end */\n", css,
          "/* SideLoader Android v1 css end */\n", "CSS",
          offset=len("/* SideLoader Android v1 css end */\n"))

DEV_OLD = 'd.live.reachable ? ["ok", "Connected"] : ["warn", "Locked"];'
DEV_NEW = 'd.live.reachable ? ["ok", "Connected" + slConnSuffix(d)] : ["warn", "Locked" + slConnSuffix(d)]; /* SideLoader connection type */'
if DEV_NEW not in h:
    if h.count(DEV_OLD) != 1:
        fail("dashboard", f"device status label: expected one anchor, got {h.count(DEV_OLD)}")
    h = h.replace(DEV_OLD, DEV_NEW, 1)

server_path.write_text(s)
index_path.write_text(h)
print("Remote access (NetBird) panel applied (repeatable).")
