# Sideloop roadmap

Detailed phase history: [docs/roadmap/remote-access-resigning-auto-update.md](docs/roadmap/remote-access-resigning-auto-update.md).

Ground rules for everything below:
- USB and same-network Wi-Fi keep working exactly as today. New paths are fallbacks only.
- No new third-party code or services. Ideas may be borrowed and reimplemented.
- Same-network and USB installs use iOS lockdown (port 62078). iOS refuses lockdown over a VPN
  (tested on S over NetBird, 2026-12-03), so installing away from home needs iOS 17+ remote pairing.
- [x] Diagnostics include per-device route attempts and NetBird peer state; clearing old logs is a
  single explicit action with no confirmation screen while active-job and path safety checks remain.

## 1. Remote installs over NetBird (iOS 17+ remote pairing) — parked, test later

Goal: renew (and later install) apps while the iPhone is on another network, over NetBird.

How it works (the protocol Xcode and AltKeeper use):
1. Pair once over USB; keep the pairing key (like `rp-pairing.plist`).
2. Connect to the phone's remote-pairing port (usually TCP 49152) by its NetBird IP.
3. Verify with the key and open an encrypted session.
4. Open Apple's tunnel; inside it the phone offers its services (profiles, app install) as if on USB.

Findings so far:
- [x] Wake idle NetBird peers from the macOS relay with one rate-limited ICMP ping, then refresh
  their displayed connection state (2026-12-03).
- [x] macOS's own CoreDevice (`xcrun devicectl`) pairs with S and tunnels on the local network,
  but **not over NetBird**: it finds phones by Bonjour, which NetBird doesn't carry. No shortcut.
- [x] Neither the Mac's Python nor the container has a crypto library, so the crypto is written in
  plain Python (SRP, Ed25519, X25519, ChaCha20-Poly1305, HKDF) or uses OpenSSL already in the image.
- [x] On the local network, recent macOS reaches S only through CoreDevice and stops listing it in
  usbmuxd, yet lockdown still answers on S's LAN address (2026-12-03). The relay now finds each
  iPhone by its Wi-Fi MAC in the ARP/NDP tables and serves it directly. Order: USB, then macOS
  Wi-Fi, then the LAN address. Limit: iOS uses a private MAC per Wi-Fi network, learned the first
  time macOS lists the phone on that network.

Stages (one at a time, each tested on the phone):

| # | Stage | Test |
|---|---|---|
| A | [ ] One-time pairing over USB, and the encrypted handshake | At home |
| B | [ ] Open Apple's tunnel to the phone by IP (NetBird included); carry its traffic in Python, no TUN device | Home, then away |
| C | [ ] Push a renewed profile through it (profile-only renewal), only when the phone is away | Home, then away |
| D | [ ] Full app install through it (AFC + installation_proxy) | Later |
| E | [ ] UI: "Remote (NetBird)" route, status, and pairing-key status | With C |

Risks: stage B is the hardest (the tunnel carries raw packets, so the connection logic lives in
Python). iOS may pause NetBird in the background, so unattended renewals away from home won't
always connect. Many sessions of work.

## 1b. TapTether as the on-device helper (AltStore model) — active, started 2026-12-03

Why: iOS refuses lockdown that arrives over NetBird, even through a LAN-looking forwarder
(192.168.68.250 → S's NetBird IP, 2026-12-03: `connection closed without a lockdown reply`).
So the install step moves onto the phone, and only signing stays remote.

Split:

| Part | Runs on | Path |
|---|---|---|
| Apple ID, signing, anisette, renewed provisioning profiles | Sideloop (Mac) | TapTether → Sideloop over NetBird, HTTPS `:38080` (already works) |
| Install profiles (later IPAs) | TapTether helper → the phone's own lockdown | On the phone; nothing crosses NetBird |
| Pairing record | Made once by the Mac over USB, stored in TapTether's keychain | One-time |

Decisions: TapTether is already installed, so the helper costs no extra app slot (this replaces
the "no companion app" rule for TapTether only). Protocol code is native: no SideStore/minimuxer code.

Blockers to clear first (spike):
- iOS may not let an app reach its own lockdown directly. SideStore needs a loopback VPN for it,
  and a free Apple ID can't add a VPN (Network Extension) to TapTether.
- iOS runs one VPN at a time and NetBird is it. A fallback is fetching profiles over NetBird first,
  then installing with NetBird off.

Checklist:
1. [x] Plan recorded here.
2. [ ] Spike: TapTether debug screen probes the phone's own lockdown (`QueryType`) at 127.0.0.1,
   its NetBird IP and its own LAN/cellular IP.
3. [x] Run the spike on S (2026-12-03, NetBird on):
   - TapTether → any of the phone's own addresses on 62078 (loopback, Wi-Fi, cellular, NetBird):
     `Operation not permitted` in 0 ms. The iOS sandbox blocks the connect; no packet is sent.
   - TapTether → a non-local address on 62078 is allowed. Via the Mac (100.106.150.135:62078
     forwarded back to S's NetBird IP): TCP connects, then lockdown resets the request (0 B reply).
   - So lockdown answers only on the local network or through an on-phone loopback VPN (SideStore's
     method). NetBird can't be that VPN, and iOS runs one VPN at a time.
4. [ ] Go/no-go (user decision). Spike says no-go for the helper over NetBird. Only variant left:
   fetch profiles over NetBird, then switch to a loopback VPN app to install (manual VPN switch,
   and the VPN app is third-party). Otherwise renewals queue until the phone is home (Phase 4).
5. [ ] Sideloop: export the device pairing record to TapTether (over USB/LAN only, authenticated).
6. [ ] TapTether: lockdown session with the pairing record (TLS, StartService).
7. [ ] Sideloop: API that issues renewed profiles for a device without installing them.
8. [ ] TapTether: install those profiles through misagent (profile-only renewal).
9. [ ] Renewal order: TapTether's own profile first, so the helper never expires.
10. [ ] Full IPA install (AFC + installation_proxy), later.
11. [ ] README and docs/roadmap updated with results.

## 2. Long term: run Sideloop on OpenShift or a Linux box

Goal: the Mac stops being required.

| Host | Phone path | What's needed |
|---|---|---|
| Linux box at home | USB passthrough + same-network Wi-Fi | Run the relay (`bin/lib/usbmux-relay.py`) on Linux; it's Python and its fixed-IP lockdown path already works on a LAN. Replace the macOS-only parts (LaunchAgent, macOS usbmuxd discovery) with a systemd unit and Linux usbmuxd. |
| Linux box away | NetBird | Section 1 (remote pairing). |
| OpenShift | NetBird only (no USB, never on the phone's LAN) | Section 1 is **required**. Pair once over USB on a Mac or Linux box, then store the pairing key as a Secret. |

Tasks:
1. [ ] Make section 1 run inside the container, not only on the Mac (pure Python, so it can).
2. [ ] Replace the AltKeeper sidecar in [deploy/openshift/remote-server.yaml](deploy/openshift/remote-server.yaml)
   (and [overlay/remote_altkeeper.py](overlay/remote_altkeeper.py)) with the native engine; keep the NetBird sidecar.
3. [ ] Run without extra privileges on OpenShift: no `/dev/net/tun`, no NET_ADMIN (hence the user-space tunnel in stage B).
4. [ ] Store pairing keys, Apple session and certificate cache on a PVC/Secret; never in the image.
5. [ ] Linux-box install path: systemd relay, USB passthrough (`/dev/bus/usb`), update `deploy/ubuntu-host.yml`.
6. [ ] Anisette: currently the `dadoum/anisette-v3-server` container; decide whether to self-host it in the pod.
7. [ ] Update the README and the in-app roadmap page ([overlay/roadmap.html](overlay/roadmap.html), still says Tailscale).
