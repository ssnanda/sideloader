#!/usr/bin/env python3
"""Relay loopback TCP connections to the macOS usbmuxd Unix socket.

Wi-Fi iPhones: macOS usbmuxd lists them as ConnectionType "Network" with a
BSD sockaddr (sa_len, AF_INET6=30) that Linux libusbmuxd 2.1.0 does not
recognize, and libimobiledevice would connect to that link-local address
directly, which the Docker Desktop VM cannot reach. macOS usbmuxd will tunnel
a Connect to a Wi-Fi device just like a USB one, so the relay presents Wi-Fi
devices as tunnelled ("USB") devices. After a successful Connect the socket
carries device traffic and the relay becomes a plain byte pipe again.

Fixed-IP iPhones (--static-devices): a JSON file names paired iPhones by UDID
and one or more addresses (a LAN IP, a Tailscale IP or name). When macOS
usbmuxd does not list such an iPhone but one of its addresses answers on the
lockdown port (62078), the relay lists it as a tunnelled device and serves its
Connect itself with a plain TCP connection to that address. Pairing records
still come from macOS usbmuxd (ReadPairRecord is passed through), so the iPhone
must have been trusted on this Mac over USB once, with Wi-Fi sync turned on.
A phone that macOS usbmuxd lists is always reached the normal way.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import plistlib
import re
import struct
import socket
import socketserver
import stat
import subprocess
import sys
import threading
import time


HEADER = struct.Struct("<IIII")  # length, version, message, tag
MAX_MESSAGE = 4 * 1024 * 1024
PLIST_VERSION, PLIST_MESSAGE = 1, 8
BINARY_RESULT, BINARY_CONNECT = 1, 2
NETWORK_ONLY_KEYS = ("NetworkAddress", "EscapedFullServiceName", "InterfaceIndex")


def tunnelled(props: dict) -> dict:
    """Present a macOS Wi-Fi device as one reached through usbmuxd Connect."""
    if props.get("ConnectionType") != "Network":
        return props
    out = {k: v for k, v in props.items() if k not in NETWORK_ONLY_KEYS}
    out["ConnectionType"] = "USB"
    out.setdefault("LocationID", 0)
    out.setdefault("ProductID", 0)
    out.setdefault("ConnectionSpeed", 480000000)
    return out


def rewrite(message: dict) -> dict:
    """Rewrite ListDevices replies and Listen 'Attached' events."""
    if isinstance(message.get("DeviceList"), list):
        devices = [d for d in message["DeviceList"] if isinstance(d, dict)]
        usb = {d.get("Properties", {}).get("SerialNumber") for d in devices
               if d.get("Properties", {}).get("ConnectionType") == "USB"}
        kept = []
        for d in devices:
            props = d.get("Properties", {})
            if props.get("ConnectionType") == "Network":
                if props.get("SerialNumber") in usb:
                    continue  # the cable is faster; list the device once
                d = {**d, "Properties": tunnelled(props)}
            kept.append(d)
        return {**message, "DeviceList": kept}
    if message.get("MessageType") == "Attached" and isinstance(message.get("Properties"), dict):
        return {**message, "Properties": tunnelled(message["Properties"])}
    return message


# --- Host device status ----------------------------------------------------
# The container sees iPhones only through usbmuxd. macOS's usbmuxd sometimes
# stops listing a Wi-Fi iPhone that is still on the network (Finder and
# CoreDevice still see it). Compare usbmuxd's list with iPhones announcing
# Wi-Fi sync over Bonjour and write the result where SideLoader can read it.
SERVICE = "_apple-mobdev2._tcp"
MAC = re.compile(r"^(?:[0-9a-f]{2}:){5}[0-9a-f]{2}$")


def usbmux_list(unix_socket_path: str) -> list[dict]:
    """Ask macOS usbmuxd for its current device list."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(5)
        sock.connect(unix_socket_path)
        body = plistlib.dumps({"MessageType": "ListDevices", "ProgName": "sideloader-status",
                               "ClientVersionString": "sideloader"})
        sock.sendall(HEADER.pack(HEADER.size + len(body), PLIST_VERSION, PLIST_MESSAGE, 1) + body)
        length = HEADER.unpack(_recv_exact(sock, HEADER.size))[0]
        reply = plistlib.loads(_recv_exact(sock, length - HEADER.size))
    return [d.get("Properties", {}) for d in reply.get("DeviceList", []) if isinstance(d, dict)]


def network_address(props: dict) -> str:
    """The IP in a macOS usbmuxd NetworkAddress (BSD sockaddr: len, family, ...)."""
    raw = props.get("NetworkAddress")
    if not isinstance(raw, (bytes, bytearray)):
        return ""
    import ipaddress
    try:
        if len(raw) >= 8 and raw[1] == 2:
            return str(ipaddress.IPv4Address(bytes(raw[4:8])))
        if len(raw) >= 24 and raw[1] == 30:
            return str(ipaddress.IPv6Address(bytes(raw[8:24])))
    except ValueError:
        pass
    return ""


def connections(props_list: list[dict]) -> dict:
    """udid (lower) -> {"type": "USB" | "Wi-Fi", "address"}; a cable wins over Wi-Fi."""
    out: dict[str, dict] = {}
    for props in props_list:
        udid = str(props.get("SerialNumber") or "").lower()
        if not udid:
            continue
        if props.get("ConnectionType") == "USB":
            out[udid] = {"type": "USB", "address": ""}
        elif props.get("ConnectionType") == "Network" and out.get(udid, {}).get("type") != "USB":
            out[udid] = {"type": "Wi-Fi", "address": network_address(props)}
    return out


def wifi_mac(props: dict) -> str:
    mac = str(props.get("EscapedFullServiceName") or "").split("@", 1)[0].lower()
    return mac if MAC.match(mac) else ""


def announced_macs(seconds: float = 3.0) -> set[str]:
    """Wi-Fi MAC addresses of iPhones announcing Wi-Fi sync (dns-sd is built in)."""
    try:
        proc = subprocess.Popen(["/usr/bin/dns-sd", "-B", SERVICE, "local."],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    except OSError:
        return set()
    time.sleep(seconds)
    proc.terminate()
    try:
        output = proc.communicate(timeout=3)[0]
    except subprocess.TimeoutExpired:
        proc.kill()
        output = proc.communicate()[0]
    macs: set[str] = set()
    for line in output.splitlines():
        parts = line.split()
        if len(parts) < 7 or parts[1] not in ("Add", "Rmv") or SERVICE not in line:
            continue
        mac = parts[-1].split("@", 1)[0].lower()
        if MAC.match(mac):
            (macs.add if parts[1] == "Add" else macs.discard)(mac)
    return macs


def _norm_mac(value: str) -> str:
    """macOS `arp` drops leading zeros (0:e0:4c:...); pad each part back to two digits."""
    parts = str(value).lower().split(":")
    mac = ":".join(p.zfill(2) for p in parts) if len(parts) == 6 else ""
    return mac if MAC.match(mac) else ""


def neighbor_table(runner=subprocess.run) -> dict[str, list[str]]:
    """Wi-Fi MAC -> IP addresses, from the Mac's ARP (IPv4) and NDP (IPv6) tables (both built in).
    Entries can be stale; callers confirm each address with a lockdown request."""
    table: dict[str, list[str]] = {}

    def add(mac: str, ip: str) -> None:
        mac = _norm_mac(mac)
        if mac and ip and ip not in table.setdefault(mac, []):
            table[mac].append(ip)

    for command in (["/usr/sbin/arp", "-an"], ["/usr/sbin/ndp", "-an"]):
        try:
            output = runner(command, capture_output=True, text=True, timeout=5).stdout or ""
        except (OSError, subprocess.SubprocessError):
            continue
        for line in output.splitlines():
            parts = line.split()
            if command[0].endswith("arp"):
                # ? (192.168.20.80) at 74:d5:e8:5c:66:f0 on en0 ifscope [ethernet]
                if len(parts) >= 4 and parts[2] == "at" and parts[1].startswith("("):
                    add(parts[3], parts[1].strip("()"))
            elif len(parts) >= 3 and ":" in parts[0] and parts[0] != "Neighbor":
                # fe80::10a3:91da:446a:2167%en0  74:d5:e8:5c:66:f0  en0  23h59m56s S
                add(parts[1], parts[0])
    return table


def _lan_order(ip: str) -> tuple[int, str]:
    """IPv4 first, then global IPv6, then link-local IPv6."""
    if ":" not in ip:
        return (0, ip)
    return (2, ip) if ip.lower().startswith("fe80:") else (1, ip)


class LanDiscovery:
    """Finds an iPhone on the Mac's own network when macOS does not list it.

    Recent macOS reaches iPhones on Wi-Fi through CoreDevice and often stops listing them in
    usbmuxd, although lockdown still answers on the phone's LAN address (seen 2026-12-03).
    Each iPhone's Wi-Fi MAC is learned whenever usbmuxd lists it (HostStatus.known); here that
    MAC is looked up in the ARP/NDP tables, and StaticDevices tries the addresses on 62078."""

    def __init__(self, macs=lambda: {}, table=neighbor_table, limit: int = 4) -> None:
        self.macs, self.table, self.limit = macs, table, limit

    def found(self) -> dict[str, tuple[str, list[str]]]:
        """udid (lower) -> (udid, candidate LAN addresses, best first)."""
        known = self.macs() or {}
        out: dict[str, tuple[str, list[str]]] = {}
        for mac, ips in self.table().items():
            udid = known.get(mac)
            if not udid:
                continue
            # HostStatus stores udids lowercased; pairing records use Apple's case: modern
            # 00008xxx-... UDIDs are uppercase, 40-hex ones lowercase.
            udid = udid.upper() if "-" in udid else udid.lower()
            row = out.setdefault(udid.lower(), (udid, []))[1]
            row.extend(ip for ip in ips if ip not in row)
        return {k: (u, sorted(ips, key=_lan_order)[:self.limit]) for k, (u, ips) in out.items()}


# --- NetBird (read-only) -----------------------------------------------------
# The container cannot see the Mac's NetBird daemon, so the relay reports a
# summary: this Mac's NetBird IP/name and its peers (e.g. the iPhone's IP).
NETBIRD_PATHS = ("/usr/local/bin/netbird", "/opt/homebrew/bin/netbird",
                 "/Applications/NetBird.app/Contents/MacOS/netbird")
PING_PATHS = ("/sbin/ping", "/usr/sbin/ping", "/bin/ping", "/usr/bin/ping")
NETBIRD_NETWORK = ipaddress.ip_network("100.64.0.0/10")
NETBIRD_WAKE_COOLDOWN = 300


def _clean_ip(value) -> str:
    return str(value or "").split("/", 1)[0].strip()[:64]


def summarize_netbird(data: dict) -> dict:
    """Only what the dashboard shows; never keys, tokens or management secrets."""
    peers = []
    for peer in ((data.get("peers") or {}).get("details") or []):
        if isinstance(peer, dict) and _clean_ip(peer.get("netbirdIp")):
            peers.append({"name": str(peer.get("fqdn") or "")[:120],
                          "ip": _clean_ip(peer.get("netbirdIp")),
                          "connected": str(peer.get("status") or "").lower() == "connected",
                          "status": str(peer.get("status") or "")[:24],
                          "connection": str(peer.get("connectionType") or "")[:16]})
    management = data.get("management") or {}
    return {"installed": True,
            "state": str(data.get("daemonStatus") or "")[:32],
            "management_connected": bool(management.get("connected")),
            "ip": _clean_ip(data.get("netbirdIp")),
            "fqdn": str(data.get("fqdn") or "")[:120],
            "peers": sorted(peers, key=lambda x: (not x["connected"], x["name"]))[:50]}


def netbird_status(paths=NETBIRD_PATHS, runner=subprocess.run):
    """None when NetBird is not installed on this Mac."""
    exe = next((path for path in paths if os.access(path, os.X_OK)), None)
    if exe is None:
        return None
    try:
        output = runner([exe, "status", "--json"], capture_output=True, text=True, timeout=10).stdout
        data = json.loads(output)
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"installed": True, "state": "unreadable", "management_connected": False,
                "ip": "", "fqdn": "", "peers": []}
    return summarize_netbird(data) if isinstance(data, dict) else None


def wake_netbird_peers(status: dict | None, attempts: dict[str, float] | None = None,
                       now: float | None = None, cooldown: int = NETBIRD_WAKE_COOLDOWN,
                       paths=PING_PATHS, runner=subprocess.run) -> int:
    """Ping idle NetBird peers once so lazy connections establish on demand.

    Only literal addresses in NetBird's CGNAT range are accepted. ``attempts`` prevents an
    unreachable or sleeping phone from being pinged on every status refresh.
    """
    if not status or status.get("state") != "Connected":
        return 0
    exe = next((path for path in paths if os.access(path, os.X_OK)), None)
    if exe is None:
        return 0
    attempts = attempts if attempts is not None else {}
    now = time.time() if now is None else now
    count = 0
    current = set()
    for peer in status.get("peers") or []:
        ip = _clean_ip(peer.get("ip")) if isinstance(peer, dict) else ""
        try:
            address = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if address not in NETBIRD_NETWORK:
            continue
        current.add(ip)
        if peer.get("connected") or now - attempts.get(ip, 0) < cooldown:
            continue
        attempts[ip] = now
        try:
            runner([exe, "-c", "1", "-W", "1000", ip], stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, timeout=5, check=False)
            count += 1
        except (OSError, subprocess.SubprocessError):
            pass
    for ip in set(attempts) - current:
        attempts.pop(ip, None)
    return count


class HostStatus(threading.Thread):
    """Every interval, write which iPhones usbmuxd lists and which it dropped."""

    def __init__(self, unix_socket_path: str, path: str, interval: int = 30, static=None) -> None:
        super().__init__(daemon=True)
        self.unix_socket_path, self.path, self.interval = unix_socket_path, path, interval
        self.static = static
        self.netbird_wake_attempts: dict[str, float] = {}
        # Wi-Fi MAC -> udid (lower); LanDiscovery reads it.
        self.known = {k: v for k, v in (self._load().get("wifi_macs") or {}).items() if MAC.match(k)}

    def _load(self) -> dict:
        try:
            data = json.loads(open(self.path, encoding="utf-8").read())
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def run(self) -> None:
        known = self.known
        while True:
            try:
                listed = set()
                devices = usbmux_list(self.unix_socket_path)
                for props in devices:
                    udid = str(props.get("SerialNumber") or "")
                    if not udid:
                        continue
                    listed.add(udid.lower())
                    if wifi_mac(props):
                        known[wifi_mac(props)] = udid.lower()
                if self.static is not None:
                    self.static.listed = set(listed)
                macs = announced_macs()
                netbird = netbird_status()
                if wake_netbird_peers(netbird, self.netbird_wake_attempts):
                    # The ping establishes a lazy tunnel; publish the resulting peer state.
                    netbird = netbird_status()
                status = {
                    "updated": int(time.time()),
                    "listed": sorted(listed),
                    # Announcing on Wi-Fi with a known identity, yet not listed.
                    "dropped": sorted({known[m] for m in macs if m in known} - listed),
                    # Announcing iPhones never seen through usbmuxd (identity unknown).
                    "unmatched_announced": len([m for m in macs if m not in known]),
                    "mapped": sorted(set(known.values())),
                    "wifi_macs": known,
                    "connections": connections(devices),
                    "netbird": netbird,
                    "static": self.static.view(listed) if self.static is not None else [],
                }
                directory = os.path.dirname(self.path)
                if os.path.isdir(directory):
                    temporary = self.path + ".tmp"
                    with open(temporary, "w", encoding="utf-8") as handle:
                        json.dump(status, handle)
                    os.replace(temporary, self.path)
            except (OSError, ValueError, struct.error, plistlib.InvalidFileException) as exc:
                print(f"Host device status failed: {exc}", file=sys.stderr, flush=True)
            time.sleep(self.interval)


def _recv_exact(sock: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            break
        data += chunk
    return data


# --- Fixed-IP iPhones ------------------------------------------------------
LOCKDOWN_PORT = 62078
STATIC_BASE = 0x51000000  # DeviceIDs the relay hands out; far above usbmuxd's own
UDID = re.compile(r"^[0-9A-Fa-f-]{20,64}$")
HOSTNAME = re.compile(r"^[A-Za-z0-9.:%-]{1,253}$")
PROBE_INTERVAL = 10
PROBE_TIMEOUT = 2.0


def load_static_devices(path: str) -> list[dict]:
    """[{"udid", "hosts": [..]}] from {"devices": [{"udid", "host" | "hosts"}]}; bad rows skipped."""
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return []
    rows = data.get("devices") if isinstance(data, dict) else None
    devices, seen = [], set()
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or not UDID.match(str(row.get("udid") or "")):
            continue
        hosts = row.get("hosts")
        if hosts is None:
            hosts = [row.get("host")]
        hosts = [h.strip() for h in hosts if isinstance(h, str) and HOSTNAME.match(h.strip())]
        udid = row["udid"].strip()
        if hosts and udid.lower() not in seen:
            seen.add(udid.lower())
            devices.append({"udid": udid, "hosts": hosts[:4]})
    return devices


# host -> why the last lockdown probe failed (shown in host-devices.json and the relay log).
PROBE_ERRORS: dict[str, str] = {}
# errno 65 (EHOSTUNREACH) is ambiguous: the cached address may be stale because the phone left
# Wi-Fi, or macOS Local Network privacy may be blocking this LaunchAgent without showing a prompt.
LOCAL_NETWORK_HINT = ("LAN address has no route: the phone may be off Wi-Fi or the address may be stale; "
                      "if it should be local, check System Settings > Privacy & Security > Local Network "
                      "for Python, then run: bin/lib/macos-relay.sh install")


def _probe_error(host: str, exc: BaseException) -> None:
    code = getattr(exc, "errno", None)
    text = f"{type(exc).__name__}: {exc}"[:160]
    if code == 65 and not host.startswith("100."):  # not a NetBird (100.64.0.0/10) address
        text = f"{text} ({LOCAL_NETWORK_HINT})"
    if PROBE_ERRORS.get(host) != text:
        print(f"lockdown probe {host}: {text}", file=sys.stderr, flush=True)
    PROBE_ERRORS[host] = text


def lockdown_reachable(host: str, port: int = LOCKDOWN_PORT, timeout: float = PROBE_TIMEOUT) -> bool:
    """True when lockdownd answers QueryType. A bare TCP accept is not enough: iOS accepts
    port 62078 over NetBird but resets every lockdown request arriving that way."""
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            body = plistlib.dumps({"Label": "sideloader", "Request": "QueryType"})
            sock.sendall(struct.pack(">I", len(body)) + body)
            head = _recv_exact(sock, 4)
            length = struct.unpack(">I", head)[0] if len(head) == 4 else 0
            if not 0 < length <= 65536:
                # Accepted, then closed with no reply (e.g. a forwarder whose far end refused).
                _probe_error(host, ConnectionError("connection closed without a lockdown reply"))
                return False
            reply = plistlib.loads(_recv_exact(sock, length))
    except (OSError, ValueError, struct.error, plistlib.InvalidFileException) as exc:
        _probe_error(host, exc)
        return False
    ok = isinstance(reply, dict) and reply.get("Type") == "com.apple.mobile.lockdown"
    if ok:
        PROBE_ERRORS.pop(host, None)
    else:
        _probe_error(host, ValueError("reply is not from iOS lockdown"))
    return ok


def lockdown_udid(host: str, port: int = LOCKDOWN_PORT, timeout: float = 3.0):
    """The iPhone's UDID from lockdownd, asked without a pairing session; None if not an iPhone."""
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            body = plistlib.dumps({"Label": "sideloader", "Request": "GetValue",
                                   "Key": "UniqueDeviceID"})
            sock.sendall(struct.pack(">I", len(body)) + body)
            head = _recv_exact(sock, 4)
            length = struct.unpack(">I", head)[0] if len(head) == 4 else 0
            if not 0 < length <= 65536:
                return None
            reply = plistlib.loads(_recv_exact(sock, length))
    except (OSError, ValueError, struct.error, plistlib.InvalidFileException):
        return None
    value = reply.get("Value") if isinstance(reply, dict) else None
    return value if isinstance(value, str) and UDID.match(value) else None


class NetbirdDiscovery(threading.Thread):
    """Finds which NetBird peer is which iPhone by asking each peer for its UDID."""

    def __init__(self, peers=None, ask=lockdown_udid, interval: int = 60,
                 recheck: int = 600) -> None:
        super().__init__(daemon=True)
        self.peers = peers or (lambda: [p["ip"] for p in (netbird_status() or {}).get("peers") or []])
        self.ask, self.interval, self.recheck = ask, interval, recheck
        self.lock = threading.Lock()
        self.checked: dict[str, tuple[float, str | None]] = {}  # peer ip -> (when, udid)

    def scan(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        ips = [ip for ip in self.peers() if ip]
        for ip in ips:
            with self.lock:
                last = self.checked.get(ip)
            if last and now - last[0] < self.recheck:
                continue
            udid = self.ask(ip)
            with self.lock:
                self.checked[ip] = (now, udid)
        with self.lock:
            self.checked = {ip: v for ip, v in self.checked.items() if ip in ips}

    def found(self) -> dict[str, tuple[str, str]]:
        """udid (lower) -> (udid, NetBird IP)."""
        with self.lock:
            return {udid.lower(): (udid, ip) for ip, (_, udid) in sorted(self.checked.items()) if udid}

    def run(self) -> None:
        while True:
            try:
                self.scan()
            except Exception as exc:
                print(f"NetBird iPhone discovery failed: {exc}", file=sys.stderr, flush=True)
            time.sleep(self.interval)


class StaticDevices(threading.Thread):
    """Keeps, for each configured iPhone, the first address that answers on 62078.
    Addresses typed by the user come first; one found on NetBird is added after them."""

    def __init__(self, path: str, probe=lockdown_reachable, interval: int = PROBE_INTERVAL,
                 discovery=None) -> None:
        super().__init__(daemon=True)
        self.path, self.probe, self.interval = path, probe, interval
        self.discovery = discovery
        self.lock = threading.Lock()
        self.ids: dict[str, int] = {}       # udid (lower) -> stable DeviceID
        self.reachable: dict[str, tuple[str, str]] = {}  # udid (lower) -> (udid, host)
        self.configured: list[dict] = []
        self.listed: set[str] = set()      # udids macOS lists itself (set by HostStatus)

    def refresh(self) -> None:
        found = {}
        configured = load_static_devices(self.path)
        auto = self.discovery.found() if self.discovery is not None else {}
        for device in configured:
            hit = auto.pop(device["udid"].lower(), None)
            found_hosts = ([hit[1]] if isinstance(hit[1], str) else list(hit[1])) if hit else []
            device["auto_hosts"] = found_hosts
            device["hosts"] = device["hosts"] + [h for h in found_hosts if h not in device["hosts"]]
        for udid, hosts in auto.values():
            hosts = [hosts] if isinstance(hosts, str) else list(hosts)
            if hosts:
                configured.append({"udid": udid, "hosts": hosts, "auto_hosts": hosts})
        listed = set(self.listed)
        for device in configured:
            if device["udid"].lower() in listed:
                continue  # macOS already serves it (USB or Wi-Fi); don't probe the phone
            for host in device["hosts"]:
                if self.probe(host):
                    found[device["udid"].lower()] = (device["udid"], host)
                    break
        with self.lock:
            for key in found:
                self.ids.setdefault(key, STATIC_BASE + len(self.ids))
            self.reachable = found
            self.configured = configured

    def view(self, listed: set[str] = frozenset()) -> list[dict]:
        """Configured iPhones, the address that answered (None: none did), and whether the
        relay is serving it (in_use: macOS does not list the iPhone itself)."""
        with self.lock:
            rows = []
            for d in self.configured:
                host = (self.reachable.get(d["udid"].lower()) or (None, None))[1]
                found_hosts = d.get("auto_hosts") or []
                manual = [h for h in d["hosts"] if h not in found_hosts]
                # The discovered address in use, else the first one found (None: none found).
                auto = host if host in found_hosts else (found_hosts[0] if found_hosts else None)
                tried = [h for h in d["hosts"] if h in PROBE_ERRORS]
                skipped = d["udid"].lower() in listed  # macOS serves it; not probed
                error = None if host or skipped else (PROBE_ERRORS[tried[0]] if tried else None)
                # Per-address errors, so a failure is reported against the address that failed
                # ("error" alone is the first tried, which is a fixed IP before a discovered one).
                errors = {} if host or skipped else {h: PROBE_ERRORS[h] for h in tried}
                rows.append({"udid": d["udid"], "hosts": manual, "auto_host": auto, "error": error,
                             "errors": errors,
                             "reachable_host": host,
                             "in_use": host is not None and d["udid"].lower() not in listed})
            return rows

    def run(self) -> None:
        while True:
            try:
                self.refresh()
            except Exception as exc:  # never let the relay die on a bad config
                print(f"Fixed-IP iPhone check failed: {exc}", file=sys.stderr, flush=True)
            time.sleep(self.interval)

    def records(self, listed: set[str]) -> list[dict]:
        """usbmuxd device records for reachable fixed-IP iPhones that usbmuxd does not list."""
        with self.lock:
            items = [(self.ids[k], udid) for k, (udid, _) in self.reachable.items() if k not in listed]
        return [{"DeviceID": device_id, "MessageType": "Attached", "Properties": {
                    "ConnectionType": "USB", "DeviceID": device_id, "SerialNumber": udid,
                    "LocationID": 0, "ProductID": 0, "ConnectionSpeed": 480000000}}
                for device_id, udid in sorted(items)]

    def host_for(self, device_id: int):
        with self.lock:
            for key, (_, host) in self.reachable.items():
                if self.ids.get(key) == device_id:
                    return host
        return None


def add_static(message: dict, static) -> dict:
    """Append reachable fixed-IP iPhones to a ListDevices reply."""
    if static is None or not isinstance(message.get("DeviceList"), list):
        return message
    listed = {str(d.get("Properties", {}).get("SerialNumber") or "").lower()
              for d in message["DeviceList"] if isinstance(d, dict)}
    extra = static.records(listed)
    return {**message, "DeviceList": message["DeviceList"] + extra} if extra else message


def parse_connect(version: int, message: int, body: bytes):
    """(DeviceID, TCP port) of a usbmuxd Connect request, else None."""
    if version == 0 and message == BINARY_CONNECT and len(body) >= 6:
        device_id, port = struct.unpack("<I", body[:4])[0], struct.unpack(">H", body[4:6])[0]
        return device_id, port
    if version == PLIST_VERSION and message == PLIST_MESSAGE:
        try:
            obj = plistlib.loads(body)
        except Exception:
            return None
        if isinstance(obj, dict) and obj.get("MessageType") == "Connect":
            device_id, raw = obj.get("DeviceID"), obj.get("PortNumber")
            if isinstance(device_id, int) and isinstance(raw, int) and 0 <= raw <= 0xFFFF:
                return device_id, int.from_bytes(raw.to_bytes(2, "little"), "big")  # ntohs
    return None


def result_message(version: int, tag: int, number: int) -> bytes:
    if version == 0:
        body = struct.pack("<I", number)
        return HEADER.pack(HEADER.size + len(body), 0, BINARY_RESULT, tag) + body
    body = plistlib.dumps({"MessageType": "Result", "Number": number})
    return HEADER.pack(HEADER.size + len(body), PLIST_VERSION, PLIST_MESSAGE, tag) + body


class Prefixed:
    """A socket whose first recv calls return bytes already read from it."""

    def __init__(self, sock: socket.socket, prefix: bytes) -> None:
        self.sock, self.prefix = sock, prefix

    def recv(self, size: int) -> bytes:
        if self.prefix:
            data, self.prefix = self.prefix[:size], self.prefix[size:]
            return data
        return self.sock.recv(size)

    def sendall(self, data: bytes) -> None:
        self.sock.sendall(data)

    def shutdown(self, how: int) -> None:
        self.sock.shutdown(how)


class Session:
    """One client connection; parses usbmuxd framing until a Connect succeeds."""

    def __init__(self, wifi: bool, static=None) -> None:
        self.wifi = wifi
        self.static = static
        self.raw = threading.Event()
        self.decided = threading.Event()
        self.connect_pending = False

    @staticmethod
    def _pipe(source: socket.socket, destination: socket.socket) -> None:
        while data := source.recv(65536):
            destination.sendall(data)

    @staticmethod
    def _header(data: bytes):
        if len(data) < HEADER.size:
            return None
        length, version, message, tag = HEADER.unpack(data)
        if not HEADER.size <= length <= MAX_MESSAGE or version not in (0, 1):
            return None
        return length, version, message, tag

    def client_to_upstream(self, source: socket.socket, destination: socket.socket) -> None:
        while not self.raw.is_set():
            head = _recv_exact(source, HEADER.size)
            parsed = self._header(head)
            if parsed is None:
                destination.sendall(head)
                self.raw.set()
                break
            length, version, message, _ = parsed
            body = _recv_exact(source, length - HEADER.size)
            is_connect = version == 0 and message == BINARY_CONNECT
            if version == PLIST_VERSION and message == PLIST_MESSAGE:
                try:
                    is_connect = plistlib.loads(body).get("MessageType") == "Connect"
                except Exception:
                    pass
            if is_connect:
                self.decided.clear()
                self.connect_pending = True
            destination.sendall(head + body)
            if is_connect:
                # The client sends tunnel bytes only after usbmuxd's Result.
                self.decided.wait(60)
        self._pipe(source, destination)

    def upstream_to_client(self, source: socket.socket, destination: socket.socket) -> None:
        while not self.raw.is_set():
            head = _recv_exact(source, HEADER.size)
            parsed = self._header(head)
            if parsed is None:
                destination.sendall(head)
                self.raw.set()
                self.decided.set()
                break
            length, version, message, tag = parsed
            body = _recv_exact(source, length - HEADER.size)
            result = None
            if version == PLIST_VERSION and message == PLIST_MESSAGE:
                try:
                    obj = plistlib.loads(body)
                except Exception:
                    obj = None
                if isinstance(obj, dict):
                    if obj.get("MessageType") == "Result":
                        result = obj.get("Number")
                    else:
                        new = rewrite(obj) if self.wifi else obj
                        new = add_static(new, self.static)
                        if new is not obj:
                            body = plistlib.dumps(new)
                            head = HEADER.pack(HEADER.size + len(body), version, message, tag)
            elif version == 0 and message == BINARY_RESULT and len(body) >= 4:
                result = struct.unpack("<I", body[:4])[0]
            destination.sendall(head + body)
            if result is not None and self.connect_pending:
                self.connect_pending = False
                if result == 0:
                    self.raw.set()
                self.decided.set()
        self._pipe(source, destination)


class RelayHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        static = getattr(self.server, "static", None)
        client = self.request
        if static is not None:
            # libusbmuxd opens a new connection for every Connect, so a Connect to a
            # fixed-IP iPhone is always the first message on its connection.
            head = _recv_exact(self.request, HEADER.size)
            parsed = Session._header(head)
            body = b""
            if parsed is not None:
                length, version, message, tag = parsed
                body = _recv_exact(self.request, length - HEADER.size)
                target = parse_connect(version, message, body)
                if target is not None and target[0] >= STATIC_BASE:
                    self.serve_static(static, target, version, tag)
                    return
            client = Prefixed(self.request, head + body)
        try:
            upstream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            upstream.connect(self.server.unix_socket_path)
        except OSError as exc:
            print(f"USB relay connection failed: {exc}", file=sys.stderr, flush=True)
            return

        session = Session(getattr(self.server, "wifi", True), static)
        with upstream:
            client_to_upstream = threading.Thread(
                target=self._run,
                args=(session.client_to_upstream, client, upstream),
                daemon=True,
            )
            client_to_upstream.start()
            self._run(session.upstream_to_client, upstream, client)
            session.decided.set()
            client_to_upstream.join()

    def serve_static(self, static, target, version: int, tag: int) -> None:
        """Answer a Connect to a fixed-IP iPhone with a direct TCP connection."""
        device_id, port = target
        host = static.host_for(device_id)
        try:
            if host is None:
                raise OSError("iPhone not reachable at any configured address")
            device = socket.create_connection((host, port), timeout=10)
        except OSError as exc:
            print(f"Fixed-IP connect to port {port} failed: {exc}", file=sys.stderr, flush=True)
            self.request.sendall(result_message(version, tag, 3))  # connection refused
            return
        with device:
            device.settimeout(None)
            self.request.sendall(result_message(version, tag, 0))
            back = threading.Thread(target=self._run, args=(Session._pipe, device, self.request),
                                    daemon=True)
            back.start()
            self._run(Session._pipe, self.request, device)
            back.join()

    @staticmethod
    def _run(step, source: socket.socket, destination: socket.socket) -> None:
        try:
            step(source, destination)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            try:
                destination.shutdown(socket.SHUT_WR)
            except OSError:
                pass


class RelayServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address: tuple[str, int], unix_socket_path: str, wifi: bool = True,
                 static=None) -> None:
        self.unix_socket_path = unix_socket_path
        self.wifi = wifi
        self.static = static
        super().__init__(address, RelayHandler)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Relay loopback TCP connections to macOS usbmuxd."
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=27015)
    parser.add_argument("--socket", default="/var/run/usbmuxd")
    parser.add_argument("--usb-only", action="store_true",
                        help="do not expose Wi-Fi iPhones to the container")
    parser.add_argument("--status-file", default="",
                        help="write host iPhone visibility (JSON) for SideLoader")
    parser.add_argument("--static-devices", default="",
                        help="JSON file of iPhones reached by fixed IP (LAN or Tailscale)")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.host not in {"127.0.0.1", "::1", "localhost"}:
        print("USB relay host must be loopback-only.", file=sys.stderr)
        return 2
    try:
        mode = os.stat(args.socket).st_mode
    except OSError as exc:
        print(f"USB mux socket unavailable: {exc}", file=sys.stderr)
        return 1
    if not stat.S_ISSOCK(mode):
        print(f"USB mux path is not a socket: {args.socket}", file=sys.stderr)
        return 1

    # Order the container sees: USB and macOS-listed Wi-Fi first (usbmuxd's own records), then
    # iPhones macOS does not list, reached directly on the LAN (found by Wi-Fi MAC) or at a
    # typed address. NetbirdDiscovery is not started: iOS resets lockdown requests that arrive
    # over NetBird (tested 2026-12-03), so peers can't be identified or served that way.
    static, lan = None, LanDiscovery()
    if args.static_devices:
        static = StaticDevices(args.static_devices, discovery=lan)
    if args.status_file:
        status = HostStatus(args.socket, args.status_file, static=static)
        lan.macs = lambda: dict(status.known)
        status.start()
    if static is not None:
        static.start()
    try:
        with RelayServer((args.host, args.port), args.socket, wifi=not args.usb_only,
                         static=static) as server:
            print(
                f"USB relay listening on {args.host}:{args.port} -> {args.socket}"
                f"{' (USB only)' if args.usb_only else ' (USB + Wi-Fi)'}",
                flush=True,
            )
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    except OSError as exc:
        print(f"USB relay failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
