import importlib.util
import json
import plistlib
import socket
import socketserver
import tempfile
import threading
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RELAY_PATH = ROOT / "bin" / "lib" / "usbmux-relay.py"
SPEC = importlib.util.spec_from_file_location("usbmux_relay", RELAY_PATH)
RELAY = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(RELAY)


class UnixEchoHandler(socketserver.BaseRequestHandler):
    def handle(self):
        while data := self.request.recv(65536):
            self.request.sendall(data)


class ThreadingUnixServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


class RelayTests(unittest.TestCase):
    def test_relays_bidirectional_data(self):
        with tempfile.TemporaryDirectory() as directory:
            socket_path = str(Path(directory) / "usbmuxd.sock")
            with ThreadingUnixServer(socket_path, UnixEchoHandler) as upstream:
                upstream_thread = threading.Thread(
                    target=upstream.serve_forever, daemon=True
                )
                upstream_thread.start()
                with RELAY.RelayServer(("127.0.0.1", 0), socket_path) as relay:
                    relay_thread = threading.Thread(
                        target=relay.serve_forever, daemon=True
                    )
                    relay_thread.start()
                    with socket.create_connection(relay.server_address) as client:
                        client.sendall(b"usbmux relay test")
                        client.shutdown(socket.SHUT_WR)
                        received = b""
                        while chunk := client.recv(65536):  # TCP may split it
                            received += chunk
                        self.assertEqual(received, b"usbmux relay test")
                    relay.shutdown()
                upstream.shutdown()


def mux(obj, tag=1):
    body = plistlib.dumps(obj)
    return RELAY.HEADER.pack(16 + len(body), 1, 8, tag) + body


def read_mux(sock):
    head = RELAY._recv_exact(sock, 16)
    length = RELAY.HEADER.unpack(head)[0]
    return plistlib.loads(RELAY._recv_exact(sock, length - 16))


WIFI = {"ConnectionType": "Network", "DeviceID": 409, "SerialNumber": "00008160-AAA",
        "NetworkAddress": b"\x1c\x1e" + b"\0" * 126, "InterfaceIndex": 6,
        "EscapedFullServiceName": "x@fe80::1._apple-mobdev2._tcp.local."}


class FakeMuxd(socketserver.BaseRequestHandler):
    """ListDevices -> one Wi-Fi device; Connect -> Result 0 then echo tunnel."""

    def handle(self):
        while True:
            try:
                msg = read_mux(self.request)
            except Exception:
                return
            if msg["MessageType"] == "ListDevices":
                self.request.sendall(mux({"DeviceList": [
                    {"DeviceID": 409, "MessageType": "Attached", "Properties": dict(WIFI)}]}))
            elif msg["MessageType"] == "Connect":
                self.request.sendall(mux({"MessageType": "Result", "Number": 0}))
                while data := self.request.recv(65536):
                    self.request.sendall(data)
                return


class WifiRewriteTests(unittest.TestCase):
    def test_rewrite_presents_wifi_as_tunnelled_and_dedups(self):
        usb = {"ConnectionType": "USB", "DeviceID": 3, "SerialNumber": "00008160-AAA"}
        other = dict(WIFI, SerialNumber="00008030-BBB", DeviceID=410)
        out = RELAY.rewrite({"DeviceList": [
            {"DeviceID": 3, "Properties": usb}, {"DeviceID": 409, "Properties": dict(WIFI)},
            {"DeviceID": 410, "Properties": other}]})
        props = [d["Properties"] for d in out["DeviceList"]]
        self.assertEqual([p["DeviceID"] for p in props], [3, 410])
        self.assertEqual(props[1]["ConnectionType"], "USB")
        self.assertNotIn("NetworkAddress", props[1])
        attached = RELAY.rewrite({"MessageType": "Attached", "DeviceID": 409, "Properties": dict(WIFI)})
        self.assertEqual(attached["Properties"]["ConnectionType"], "USB")

    def run_relay(self, wifi):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = str(Path(directory.name) / "usbmuxd.sock")
        upstream = ThreadingUnixServer(path, FakeMuxd)
        threading.Thread(target=upstream.serve_forever, daemon=True).start()
        self.addCleanup(upstream.server_close)
        self.addCleanup(upstream.shutdown)
        relay = RELAY.RelayServer(("127.0.0.1", 0), path, wifi=wifi)
        threading.Thread(target=relay.serve_forever, daemon=True).start()
        self.addCleanup(relay.server_close)
        self.addCleanup(relay.shutdown)
        return relay.server_address

    def test_list_rewritten_and_connect_becomes_raw_tunnel(self):
        address = self.run_relay(True)
        with socket.create_connection(address) as c:
            c.sendall(mux({"MessageType": "ListDevices"}))
            props = read_mux(c)["DeviceList"][0]["Properties"]
            self.assertEqual(props["ConnectionType"], "USB")
        with socket.create_connection(address) as c:
            c.sendall(mux({"MessageType": "Connect", "DeviceID": 409, "PortNumber": 32498}))
            self.assertEqual(read_mux(c)["Number"], 0)
            # Tunnel bytes that look nothing like usbmuxd framing pass untouched.
            payload = b"\x00\x00\x00\x10lockdown-bytes!!" * 3
            c.sendall(payload)
            c.shutdown(socket.SHUT_WR)
            received = b""
            while chunk := c.recv(65536):
                received += chunk
            self.assertEqual(received, payload)

    def test_usb_only_leaves_wifi_records_alone(self):
        address = self.run_relay(False)
        with socket.create_connection(address) as c:
            c.sendall(mux({"MessageType": "ListDevices"}))
            self.assertEqual(read_mux(c)["DeviceList"][0]["Properties"]["ConnectionType"], "Network")


if __name__ == "__main__":
    unittest.main()


class EchoTCP(socketserver.BaseRequestHandler):
    """Stands in for an iPhone's lockdown port."""

    def handle(self):
        while data := self.request.recv(65536):
            self.request.sendall(data)


class StaticDeviceTests(unittest.TestCase):
    UDID = "00008160-00052C6E1821400A"

    def write_config(self, rows):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "static-devices.json"
        path.write_text(__import__("json").dumps({"devices": rows}))
        return str(path)

    def test_config_validation(self):
        path = self.write_config([
            {"udid": self.UDID, "hosts": ["192.168.1.50", "bad host", 7]},
            {"udid": "not-a-udid", "host": "10.0.0.1"},
            {"udid": self.UDID.lower(), "host": "10.0.0.2"},  # duplicate
            {"udid": "00008030-001A2B3C4D5E6F70", "host": "phone.tail1234.ts.net"},
        ])
        self.assertEqual(RELAY.load_static_devices(path), [
            {"udid": self.UDID, "hosts": ["192.168.1.50"]},
            {"udid": "00008030-001A2B3C4D5E6F70", "hosts": ["phone.tail1234.ts.net"]},
        ])
        self.assertEqual(RELAY.load_static_devices(path + ".missing"), [])

    def test_first_reachable_host_wins_and_listed_devices_are_skipped(self):
        path = self.write_config([{"udid": self.UDID, "hosts": ["10.9.9.9", "100.64.0.5"]}])
        static = RELAY.StaticDevices(path, probe=lambda host: host == "100.64.0.5")
        static.refresh()
        records = static.records(set())
        self.assertEqual(len(records), 1)
        device_id = records[0]["DeviceID"]
        self.assertGreaterEqual(device_id, RELAY.STATIC_BASE)
        self.assertEqual(records[0]["Properties"]["SerialNumber"], self.UDID)
        self.assertEqual(static.host_for(device_id), "100.64.0.5")
        # Same Wi-Fi, Tailscale off: macOS lists it, so the normal path is used.
        self.assertEqual(static.records({self.UDID.lower()}), [])
        static.probe = lambda host: False
        static.refresh()
        self.assertEqual(static.records(set()), [])

    def test_port_numbers_are_network_order(self):
        body = plistlib.dumps({"MessageType": "Connect", "DeviceID": RELAY.STATIC_BASE,
                               "PortNumber": 32498})
        self.assertEqual(RELAY.parse_connect(1, 8, body), (RELAY.STATIC_BASE, 62078))
        binary = RELAY.struct.pack("<I", 7) + RELAY.struct.pack(">H", 62078) + b"\0\0"
        self.assertEqual(RELAY.parse_connect(0, 2, binary), (7, 62078))

    def test_list_and_connect_through_fixed_ip(self):
        phone = socketserver.ThreadingTCPServer(("127.0.0.1", 0), EchoTCP)
        phone.daemon_threads = True
        threading.Thread(target=phone.serve_forever, daemon=True).start()
        self.addCleanup(phone.server_close)
        self.addCleanup(phone.shutdown)
        phone_port = phone.server_address[1]

        path = self.write_config([{"udid": self.UDID, "host": "127.0.0.1"}])
        static = RELAY.StaticDevices(path, probe=lambda host: True)
        static.refresh()

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        mux_path = str(Path(directory.name) / "usbmuxd.sock")
        upstream = ThreadingUnixServer(mux_path, FakeMuxd)
        threading.Thread(target=upstream.serve_forever, daemon=True).start()
        self.addCleanup(upstream.server_close)
        self.addCleanup(upstream.shutdown)
        relay = RELAY.RelayServer(("127.0.0.1", 0), mux_path, wifi=True, static=static)
        threading.Thread(target=relay.serve_forever, daemon=True).start()
        self.addCleanup(relay.server_close)
        self.addCleanup(relay.shutdown)

        with socket.create_connection(relay.server_address) as c:
            c.sendall(mux({"MessageType": "ListDevices"}))
            devices = read_mux(c)["DeviceList"]
        serials = [d["Properties"]["SerialNumber"] for d in devices]
        self.assertEqual(serials, ["00008160-AAA", self.UDID])
        static_id = devices[1]["DeviceID"]

        port_field = int.from_bytes(phone_port.to_bytes(2, "big"), "little")  # htons
        with socket.create_connection(relay.server_address) as c:
            c.sendall(mux({"MessageType": "Connect", "DeviceID": static_id, "PortNumber": port_field}))
            self.assertEqual(read_mux(c)["Number"], 0)
            payload = b"lockdown over a fixed IP" * 4
            c.sendall(payload)
            c.shutdown(socket.SHUT_WR)
            received = b""
            while chunk := c.recv(65536):
                received += chunk
            self.assertEqual(received, payload)

        # A device the relay does not know is refused, not forwarded.
        with socket.create_connection(relay.server_address) as c:
            c.sendall(mux({"MessageType": "Connect", "DeviceID": static_id + 99, "PortNumber": 32498}))
            self.assertEqual(read_mux(c)["Number"], 3)

        # Ordinary usbmuxd devices still tunnel through macOS usbmuxd.
        with socket.create_connection(relay.server_address) as c:
            c.sendall(mux({"MessageType": "Connect", "DeviceID": 409, "PortNumber": 32498}))
            self.assertEqual(read_mux(c)["Number"], 0)


class LanDiscoveryTests(unittest.TestCase):
    UDID = "00008160-00052C6E1821400A"

    def test_neighbor_table_reads_arp_and_ndp(self):
        arp = ("? (192.168.20.80) at 74:d5:e8:5c:66:f0 on en0 ifscope [ethernet]\n"
               "? (192.168.1.151) at 0:e0:4c:68:5a:15 on en6 ifscope permanent [ethernet]\n"
               "? (192.168.1.9) at (incomplete) on en6 ifscope [ethernet]\n")
        ndp = ("Neighbor                        Linklayer Address  Netif Expire    St Flgs Prbs\n"
               "fe80::10a3:91da:446a:2167%en0   74:d5:e8:5c:66:f0  en0   23h59m56s S\n")
        out = lambda cmd, **kw: type("R", (), {"stdout": arp if cmd[0].endswith("arp") else ndp})()
        table = RELAY.neighbor_table(runner=out)
        self.assertEqual(table["74:d5:e8:5c:66:f0"], ["192.168.20.80", "fe80::10a3:91da:446a:2167%en0"])
        self.assertEqual(table["00:e0:4c:68:5a:15"], ["192.168.1.151"])
        self.assertEqual(len(table), 2)

    def test_found_maps_known_macs_ipv4_first(self):
        lan = RELAY.LanDiscovery(macs=lambda: {"74:d5:e8:5c:66:f0": self.UDID.lower()},
                                 table=lambda: {"74:d5:e8:5c:66:f0": ["fe80::1%en0", "2600::40", "192.168.20.80"],
                                                "aa:bb:cc:dd:ee:ff": ["192.168.20.9"]})
        self.assertEqual(lan.found(), {self.UDID.lower(): (self.UDID, ["192.168.20.80", "2600::40", "fe80::1%en0"])})

    def test_static_devices_try_lan_hosts_unless_macos_lists_the_phone(self):
        lan = RELAY.LanDiscovery(macs=lambda: {"74:d5:e8:5c:66:f0": self.UDID},
                                 table=lambda: {"74:d5:e8:5c:66:f0": ["192.168.1.92", "192.168.20.80"]})
        with tempfile.TemporaryDirectory() as tmp:
            static = RELAY.StaticDevices(str(Path(tmp) / "none.json"),
                                         probe=lambda h: h == "192.168.20.80", discovery=lan)
            static.refresh()
            self.assertEqual(static.view(), [{"udid": self.UDID, "hosts": [], "auto_host": "192.168.20.80", "error": None,
                                              "errors": {}, "reachable_host": "192.168.20.80", "in_use": True}])
            static.listed = {self.UDID.lower()}
            static.refresh()
            self.assertIsNone(static.view(static.listed)[0]["reachable_host"])

    def test_unreachable_lan_address_reports_local_network_hint(self):
        RELAY.PROBE_ERRORS.clear()
        RELAY._probe_error("192.168.20.80", OSError(65, "No route to host"))
        RELAY._probe_error("100.106.1.2", OSError(65, "No route to host"))
        self.assertIn("Local Network", RELAY.PROBE_ERRORS["192.168.20.80"])
        self.assertNotIn("Local Network", RELAY.PROBE_ERRORS["100.106.1.2"])
        lan = RELAY.LanDiscovery(macs=lambda: {"74:d5:e8:5c:66:f0": self.UDID},
                                 table=lambda: {"74:d5:e8:5c:66:f0": ["192.168.20.80"]})
        with tempfile.TemporaryDirectory() as tmp:
            static = RELAY.StaticDevices(str(Path(tmp) / "none.json"), probe=lambda h: False, discovery=lan)
            static.refresh()
            self.assertIn("Local Network", static.view()[0]["error"])
        RELAY.PROBE_ERRORS.clear()

    def test_errors_are_reported_per_address(self):
        # A fixed IP is tried before a discovered one; each failure must stay with its own address.
        RELAY.PROBE_ERRORS.clear()
        lan = RELAY.LanDiscovery(macs=lambda: {"74:d5:e8:5c:66:f0": self.UDID},
                                 table=lambda: {"74:d5:e8:5c:66:f0": ["192.168.20.80"]})

        def probe(host):
            RELAY._probe_error(host, OSError(61 if host == "192.168.68.250" else 65, "x"))
            return False

        with tempfile.TemporaryDirectory() as tmp:
            typed = Path(tmp) / "typed.json"
            typed.write_text(json.dumps({"devices": [{"udid": self.UDID, "hosts": ["192.168.68.250"]}]}))
            static = RELAY.StaticDevices(str(typed), probe=probe, discovery=lan)
            static.refresh()
            row = static.view()[0]
            self.assertEqual(row["hosts"], ["192.168.68.250"])
            self.assertEqual(row["auto_host"], "192.168.20.80")
            self.assertEqual(set(row["errors"]), {"192.168.68.250", "192.168.20.80"})
            self.assertIn("61", row["errors"]["192.168.68.250"])
            self.assertIn("65", row["errors"]["192.168.20.80"])
        RELAY.PROBE_ERRORS.clear()
