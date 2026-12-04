"""Remote access (NetBird) panel: patcher, server block and Mac relay reporting."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
OVERLAY = ROOT / "overlay"
PATCHER = OVERLAY / "patch-remote-access.py"
SPEC = importlib.util.spec_from_file_location("usbmux_relay_ra", ROOT / "bin" / "lib" / "usbmux-relay.py")
RELAY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(RELAY)

SERVER = '''from . import config, store
class App:
    def state(self):
        return {}
    def routes(self):
        return {}
x = config.DATA
y = store.resolve_device
'''
INDEX = '''<style>
/* SideLoader Android v1 css start */
/* SideLoader Android v1 css end */
</style><style>
</style><script>
let slPlatformInner = false;
function appsView() {
  return "";
}
const devState = d => !d.live ? ["", "Away"] : d.live.reachable ? ["ok", "Connected"] : ["warn", "Locked"];
function wire() {
}
</script>'''
UDID = "00008160-00052C6E1821400A"


def checkout(folder):
    package = Path(folder) / "sideloop"
    package.mkdir()
    (package / "server.py").write_text(SERVER)
    (package / "index.html").write_text(INDEX)
    return Path(folder)


def run_patcher(root):
    return subprocess.run([sys.executable, str(PATCHER), str(root), str(OVERLAY)],
                          capture_output=True, text=True)


class PatcherTests(unittest.TestCase):
    def test_repeatable(self):
        with tempfile.TemporaryDirectory() as folder:
            root = checkout(folder)
            for _ in range(2):
                result = run_patcher(root)
                self.assertEqual(result.returncode, 0, result.stderr)
            server = (root / "sideloop" / "server.py").read_text()
            index = (root / "sideloop" / "index.html").read_text()
            self.assertEqual(server.count("# SideLoader remote access v1 start"), 1)
            self.assertEqual(index.count("/* SideLoader remote access v1 start */"), 1)
            self.assertEqual(index.count("/* SideLoader remote access v1 css start */"), 1)
            self.assertLess(index.index("remote access v1 css start"), index.index("</style>"))
            self.assertLess(index.index("remote access v1 start */"), index.index("function wire()"))

    def test_missing_android_switch_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            root = checkout(folder)
            index = root / "sideloop" / "index.html"
            index.write_text(INDEX.replace("let slPlatformInner = false;\n", ""))
            result = run_patcher(root)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("remote access", index.read_text())


class ServerBlockTests(unittest.TestCase):
    def load(self, data_dir, registered):
        with tempfile.TemporaryDirectory() as folder:
            root = checkout(folder)
            self.assertEqual(run_patcher(root).returncode, 0)
            source = (root / "sideloop" / "server.py").read_text()
        block = source[source.index("# SideLoader remote access v1 start"):]

        class App:
            def state(self):
                return {"registered": [dict(d) for d in registered]}

            def routes(self):
                return {"/api/refresh": None}

        store = types.SimpleNamespace(resolve_device=lambda u: {d["udid"].lower(): d["udid"]
                                                                for d in registered}.get(u.lower()))
        namespace = {"App": App, "config": types.SimpleNamespace(DATA=data_dir, PORT=38080),
                     "store": store, "time": time}
        exec(block, namespace)
        return App, data_dir

    def test_state_merges_relay_report_and_saved_addresses(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            (data / "host-devices.json").write_text(json.dumps({
                "updated": int(time.time()),
                "netbird": {"installed": True, "state": "Connected", "ip": "100.92.1.2",
                            "fqdn": "mac.netbird.selfhosted", "peers": []},
                "static": [{"udid": UDID, "hosts": ["100.92.1.9"], "reachable_host": "100.92.1.9",
                            "in_use": True}]}))
            (data / "static-devices.json").write_text(json.dumps(
                {"devices": [{"udid": UDID, "hosts": ["100.92.1.9", "bad host"]}]}))
            App, _ = self.load(data, [{"udid": UDID, "name": "S", "live": {"reachable": True}}])
            ra = App().state()["remote_access"]
            self.assertEqual(ra["netbird"]["ip"], "100.92.1.2")
            self.assertEqual(ra["ui_port"], 38080)
            self.assertEqual(ra["devices"], [{"udid": UDID, "name": "S", "hosts": ["100.92.1.9"],
                                              "reachable_host": "100.92.1.9", "auto_host": None,
                                              "via_fixed": True, "listed": True, "reachable": True,
                                              "connection": {"type": "NetBird", "address": "100.92.1.9"}}])

    def test_stale_relay_report_is_ignored(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            (data / "host-devices.json").write_text(json.dumps({"updated": 1, "netbird": {"ip": "x"}}))
            App, _ = self.load(data, [])
            ra = App().state()["remote_access"]
            self.assertIsNone(ra["updated"])
            self.assertIsNone(ra["netbird"])

    def test_save_validates_and_keeps_other_iphones(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            other = {"udid": "00008030-001A2B3C4D5E6F70", "hosts": ["192.168.1.7"]}
            (data / "static-devices.json").write_text(json.dumps({"devices": [other]}))
            App, _ = self.load(data, [{"udid": UDID, "name": "S"}])
            save = App().routes()["/api/remote-access/device"]
            self.assertIn("/api/refresh", App().routes())
            save({"udid": UDID.lower(), "hosts": ["100.92.1.9", "192.168.1.50", "100.92.1.9"]})
            rows = json.loads((data / "static-devices.json").read_text())["devices"]
            self.assertEqual(rows, [other, {"udid": UDID, "hosts": ["100.92.1.9", "192.168.1.50"]}])
            with self.assertRaises(ValueError):
                save({"udid": UDID, "hosts": ["evil host; rm"]})
            with self.assertRaises(ValueError):
                save({"udid": "00008000-0000000000000000", "hosts": ["1.2.3.4"]})
            save({"udid": UDID, "hosts": []})  # clearing removes the row
            rows = json.loads((data / "static-devices.json").read_text())["devices"]
            self.assertEqual(rows, [other])


class RelayNetbirdTests(unittest.TestCase):
    SAMPLE = {"daemonStatus": "Connected", "netbirdIp": "100.92.1.2/16", "fqdn": "mac.nb",
              "publicKey": "SECRET", "management": {"connected": True, "url": "https://mgmt"},
              "peers": {"details": [
                  {"fqdn": "iphone.nb", "netbirdIp": "100.92.1.9", "status": "Connected",
                   "connectionType": "P2P", "publicKey": "PEERSECRET"},
                  {"fqdn": "old.nb", "netbirdIp": "100.92.1.5", "status": "Idle"}]}}

    def test_summary_keeps_only_display_fields(self):
        summary = RELAY.summarize_netbird(self.SAMPLE)
        self.assertEqual(summary["ip"], "100.92.1.2")
        self.assertEqual(summary["peers"][0], {"name": "iphone.nb", "ip": "100.92.1.9",
                                               "connected": True, "connection": "P2P",
                                               "status": "Connected"})
        self.assertNotIn("SECRET", json.dumps(summary))
        self.assertNotIn("mgmt", json.dumps(summary))

    def test_not_installed_and_signed_out(self):
        self.assertIsNone(RELAY.netbird_status(paths=("/nonexistent/netbird",)))
        signed_out = {"daemonStatus": "NeedsLogin", "netbirdIp": "", "fqdn": "",
                      "management": {"connected": False}, "peers": {"details": None}}
        runner = lambda *a, **k: types.SimpleNamespace(stdout=json.dumps(signed_out))
        status = RELAY.netbird_status(paths=(sys.executable,), runner=runner)
        self.assertEqual((status["state"], status["ip"], status["peers"]), ("NeedsLogin", "", []))

    def test_idle_peer_is_pinged_once_per_cooldown(self):
        calls = []
        status = RELAY.summarize_netbird({**self.SAMPLE, "peers": {"details": [
            {"fqdn": "iphone.nb", "netbirdIp": "100.92.1.9", "status": "Idle"},
            {"fqdn": "online.nb", "netbirdIp": "100.92.1.10", "status": "Connected"},
            {"fqdn": "outside.nb", "netbirdIp": "192.168.1.9", "status": "Idle"},
        ]}})
        attempts = {}
        runner = lambda *a, **k: calls.append((a, k))
        self.assertEqual(RELAY.wake_netbird_peers(status, attempts, now=1000,
                                                  paths=(sys.executable,), runner=runner), 1)
        self.assertEqual(calls[0][0][0], [sys.executable, "-c", "1", "-W", "1000", "100.92.1.9"])
        self.assertEqual(RELAY.wake_netbird_peers(status, attempts, now=1100,
                                                  paths=(sys.executable,), runner=runner), 0)
        self.assertEqual(RELAY.wake_netbird_peers(status, attempts, now=1300,
                                                  paths=(sys.executable,), runner=runner), 1)

    def test_wake_requires_connected_netbird_and_safe_ip(self):
        runner = lambda *a, **k: self.fail("ping should not run")
        self.assertEqual(RELAY.wake_netbird_peers({"state": "NeedsLogin", "peers": []},
                                                  paths=(sys.executable,), runner=runner), 0)
        self.assertEqual(RELAY.wake_netbird_peers(
            {"state": "Connected", "peers": [{"ip": "evil host; ping", "connected": False}]},
            paths=(sys.executable,), runner=runner), 0)

    def test_static_view_reports_answering_address(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "static.json"
            path.write_text(json.dumps({"devices": [{"udid": UDID, "hosts": ["10.0.0.1", "100.92.1.9"]}]}))
            static = RELAY.StaticDevices(str(path), probe=lambda h: h == "100.92.1.9")
            static.refresh()
            self.assertEqual(static.view(), [{"udid": UDID, "hosts": ["10.0.0.1", "100.92.1.9"],
                                              "auto_host": None, "error": None, "reachable_host": "100.92.1.9",
                                              "in_use": True}])
            # macOS lists it itself (same Wi-Fi): the fixed address answers but is not in use.
            self.assertFalse(static.view({UDID.lower()})[0]["in_use"])


if __name__ == "__main__":
    unittest.main()


class FakeLockdown(__import__("socketserver").BaseRequestHandler):
    """Answers GetValue UniqueDeviceID like an unpaired lockdownd."""
    udid = UDID

    def handle(self):
        import plistlib, struct
        length = struct.unpack(">I", self.request.recv(4))[0]
        request = plistlib.loads(self.request.recv(length))
        assert request == {"Label": "sideloader", "Request": "GetValue", "Key": "UniqueDeviceID"}
        body = plistlib.dumps({"Key": "UniqueDeviceID", "Request": "GetValue", "Value": self.udid})
        self.request.sendall(struct.pack(">I", len(body)) + body)


class DiscoveryTests(unittest.TestCase):
    def test_lockdown_udid(self):
        import socketserver, threading
        server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), FakeLockdown)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.assertEqual(RELAY.lockdown_udid("127.0.0.1", server.server_address[1]), UDID)
        # Nothing listening: not an iPhone.
        self.assertIsNone(RELAY.lockdown_udid("127.0.0.1", 9, timeout=0.5))

    def test_peers_matched_by_udid_and_cached(self):
        asked = []
        answers = {"100.106.194.227": UDID, "100.106.1.1": None}

        def ask(ip):
            asked.append(ip)
            return answers[ip]

        discovery = RELAY.NetbirdDiscovery(peers=lambda: list(answers), ask=ask, recheck=600)
        discovery.scan(now=1000)
        self.assertEqual(discovery.found(), {UDID.lower(): (UDID, "100.106.194.227")})
        discovery.scan(now=1200)  # within recheck: not asked again
        self.assertEqual(sorted(asked), ["100.106.1.1", "100.106.194.227"])
        discovery.scan(now=1700)
        self.assertEqual(len(asked), 4)
        answers.pop("100.106.194.227")  # peer left NetBird
        discovery.scan(now=1701)
        self.assertEqual(discovery.found(), {})

    def test_auto_address_needs_no_config_and_follows_typed_ones(self):
        with tempfile.TemporaryDirectory() as folder:
            discovery = types.SimpleNamespace(found=lambda: {UDID.lower(): (UDID, "100.106.194.227")})
            empty = Path(folder) / "none.json"
            static = RELAY.StaticDevices(str(empty), probe=lambda h: True, discovery=discovery)
            static.refresh()
            self.assertEqual(static.view(), [{"udid": UDID, "hosts": [], "auto_host": "100.106.194.227", "error": None,
                                              "errors": {}, "reachable_host": "100.106.194.227", "in_use": True}])
            typed = Path(folder) / "typed.json"
            typed.write_text(json.dumps({"devices": [{"udid": UDID, "hosts": ["192.168.1.50"]}]}))
            static = RELAY.StaticDevices(str(typed), probe=lambda h: True, discovery=discovery)
            static.refresh()
            row = static.view()[0]
            self.assertEqual((row["hosts"], row["reachable_host"]), (["192.168.1.50"], "192.168.1.50"))
            self.assertEqual(row["auto_host"], "100.106.194.227")


class ConnectionTypeTests(unittest.TestCase):
    def test_relay_reads_cable_and_wifi_from_macos(self):
        v6 = bytes([28, 30, 0, 0, 0, 0, 0, 0]) + bytes.fromhex("26001700" + "0e2084c0" + "10bbaceb" + "00e7b4c8")
        v4 = bytes([16, 2, 0, 0, 192, 168, 1, 50]) + b"\0" * 8
        props = [{"SerialNumber": "AAA", "ConnectionType": "Network", "NetworkAddress": v6},
                 {"SerialNumber": "BBB", "ConnectionType": "Network", "NetworkAddress": v4},
                 {"SerialNumber": "BBB", "ConnectionType": "USB"}]
        self.assertEqual(RELAY.connections(props), {
            "aaa": {"type": "Wi-Fi", "address": "2600:1700:e20:84c0:10bb:aceb:e7:b4c8"},
            "bbb": {"type": "USB", "address": ""}})

    def test_probe_needs_a_lockdown_answer_not_just_tcp(self):
        import socketserver, threading, plistlib, struct

        class Lockdown(socketserver.BaseRequestHandler):
            def handle(self):
                self.request.recv(4096)
                body = plistlib.dumps({"Request": "QueryType", "Type": "com.apple.mobile.lockdown"})
                self.request.sendall(struct.pack(">I", len(body)) + body)

        class Resets(socketserver.BaseRequestHandler):  # what iOS does over NetBird
            def handle(self):
                self.request.recv(4096)

        for handler, expected in ((Lockdown, True), (Resets, False)):
            server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
            server.daemon_threads = True
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                RELAY.PROBE_ERRORS.clear()
                self.assertEqual(RELAY.lockdown_reachable("127.0.0.1", server.server_address[1], timeout=2),
                                 expected)
                if expected:
                    self.assertNotIn("127.0.0.1", RELAY.PROBE_ERRORS)
                else:  # a silent close must still be reported against the address
                    self.assertIn("without a lockdown reply", RELAY.PROBE_ERRORS["127.0.0.1"])
            finally:
                RELAY.PROBE_ERRORS.clear()
                server.shutdown()
                server.server_close()

    def test_server_labels_each_path(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            other = "00008030-001A2B3C4D5E6F70"
            (data / "host-devices.json").write_text(json.dumps({
                "updated": int(time.time()),
                "connections": {UDID.lower(): {"type": "Wi-Fi", "address": "2600::1"}},
                "static": [{"udid": other, "hosts": ["100.106.1.2"], "reachable_host": "100.106.1.2",
                            "in_use": True}]}))
            App, _ = ServerBlockTests().load(data, [
                {"udid": UDID, "name": "S", "live": {"reachable": True}},
                {"udid": other, "name": "M", "live": {"reachable": True}},
                {"udid": "00008000-0000000000000001", "name": "J", "live": None}])
            state = App().state()
            got = {d["name"]: d["connection"] for d in state["registered"]}
            self.assertEqual(got, {"S": {"type": "Same Wi-Fi", "address": "2600::1"},
                                   "M": {"type": "NetBird", "address": "100.106.1.2"},
                                   "J": None})

    def test_step1_label_patched_once(self):
        with tempfile.TemporaryDirectory() as folder:
            root = checkout(folder)
            index = root / "sideloop" / "index.html"
            index.write_text(index.read_text().replace(
                "function wire() {",
                "function wire() {"))
            for _ in range(2):
                self.assertEqual(run_patcher(root).returncode, 0)
            self.assertEqual(index.read_text().count('"Connected" + slConnSuffix(d)'), 1)


class RouteLabelTests(unittest.TestCase):
    def test_macos_reaching_a_netbird_address_is_netbird(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            (data / "host-devices.json").write_text(json.dumps({
                "updated": int(time.time()),
                "connections": {UDID.lower(): {"type": "Wi-Fi", "address": "100.106.194.227"},
                                "00008030-001a2b3c4d5e6f70": {"type": "USB", "address": ""}}}))
            App, _ = ServerBlockTests().load(data, [
                {"udid": UDID, "name": "S", "live": {"reachable": True}},
                {"udid": "00008030-001A2B3C4D5E6F70", "name": "M", "live": {"reachable": True}}])
            got = {d["name"]: d["connection"] for d in App().state()["registered"]}
            self.assertEqual(got, {"S": {"type": "NetBird", "address": "100.106.194.227"},
                                   "M": {"type": "USB", "address": ""}})

    def test_found_on_lan_is_same_wifi_typed_is_fixed_ip(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            other = "00008030-001A2B3C4D5E6F70"
            (data / "host-devices.json").write_text(json.dumps({
                "updated": int(time.time()), "connections": {},
                "static": [{"udid": UDID, "hosts": [], "auto_host": "192.168.20.80",
                            "reachable_host": "192.168.20.80", "in_use": True},
                           {"udid": other, "hosts": ["192.168.1.50"], "auto_host": None,
                            "reachable_host": "192.168.1.50", "in_use": True}]}))
            App, _ = ServerBlockTests().load(data, [
                {"udid": UDID, "name": "S", "live": {"reachable": True}},
                {"udid": other, "name": "M", "live": {"reachable": True}}])
            got = {d["name"]: d["connection"] for d in App().state()["registered"]}
            self.assertEqual(got, {"S": {"type": "Same Wi-Fi", "address": "192.168.20.80"},
                                   "M": {"type": "Fixed IP", "address": "192.168.1.50"}})
