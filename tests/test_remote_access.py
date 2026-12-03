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
                                              "reachable_host": "100.92.1.9", "via_fixed": True,
                                              "listed": True, "reachable": True}])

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

    def test_static_view_reports_answering_address(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "static.json"
            path.write_text(json.dumps({"devices": [{"udid": UDID, "hosts": ["10.0.0.1", "100.92.1.9"]}]}))
            static = RELAY.StaticDevices(str(path), probe=lambda h: h == "100.92.1.9")
            static.refresh()
            self.assertEqual(static.view(), [{"udid": UDID, "hosts": ["10.0.0.1", "100.92.1.9"],
                                              "reachable_host": "100.92.1.9", "in_use": True}])
            # macOS lists it itself (same Wi-Fi): the fixed address answers but is not in use.
            self.assertFalse(static.view({UDID.lower()})[0]["in_use"])


if __name__ == "__main__":
    unittest.main()
