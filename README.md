# SideLoader (self-hosted)

A self-hosted manager that signs, installs and renews sideloaded iPhone apps with a **free Apple ID**, over USB or Wi-Fi, from a Docker container on **macOS or Ubuntu**. It also installs Android APKs over ADB. It uses the MIT-licensed [Sideloop](https://github.com/filippofinke/sideloop) backend with a patched [AltServer-Linux NG](https://github.com/jaakkopalvaila/AltServer-Linux/tree/ng), and adds an AltStore JSON source browser. You don't need AltStore or SideStore on the iPhone.

**Project:** https://github.com/ssnanda/sideloop  •  **Dashboard:** `http://SERVER-IP:38080`  •  **Sources:** `http://SERVER-IP:38080/sources`

## Three no-argument scripts

| Script | Default behavior |
|---|---|
| `./bin/pull-latest.sh` | **stash → pull --rebase → restore**, untracked edits included. `-f` explicitly replaces local work but leaves the ignored `build/` folder untouched. |
| `./bin/bump-version.sh` | **patch/minor/major/build/custom/no-bump** menu. Versions are `X.Y.Z+B` in `VERSION`, and the highest published Git tag is the version floor. **Enter = patch**, **Enter = commit and push** with `[skip ci]`. After pushing a new version it creates the matching **GitHub release** (tag `vX.Y.Z`, notes from commits since the previous tag) with the GitHub CLI (`gh`). Supports `--no-push`, `--yes`, `--no-bump`. |
| `./bin/build-docker.sh` | Checks prerequisites, downloads Sideloop to the ignored `build/sideloop/` if absent, applies and validates the overlays, then builds and starts Docker. On macOS it also (re)installs the USB relay. `--no-start` builds only; `--open` opens the dashboard; `--logs` follows logs. |

Run the build script again after source updates. Runtime state lives in the **ignored** `build/sideloop/data/` and is never committed: Apple password, pairing data, IPA files.

## Workflow and local build isolation

- **Pull:** by default, staged, unstaged and untracked edits are preserved with an autostash, the current branch is rebased, and the edits are restored. On conflicts it stops rather than overwrite. `-f` intentionally discards local changes and unpushed commits; ignored Docker build data remains.
- **Bump:** fetches and rebases against the remote branch before pushing, then tags and publishes the GitHub release. If `gh` is missing or the release step fails, the push still stands and the script prints the exact `gh release create` command to retry.
- **Build:** fetches no SideLoader GitHub changes and publishes no Docker image. Upstream Sideloop code, container data, phone pairing, settings and the IPA cache stay in `build/sideloop/`, never on GitHub.

## First install on Ubuntu

1. Install Docker Engine with the Docker Compose v2 plugin, `git` and `python3`. Make sure your user can run Docker.
2. Clone the repository and run `./bin/build-docker.sh`.
3. Open `http://localhost:38080` and set a strong dashboard password **before** entering any Apple ID credentials.
4. Connect the iPhone by USB, tap **Trust**, follow the pairing steps in the dashboard, and use a dedicated Apple ID with 2FA.
5. Add apps from **Sources** (an AltStore source JSON URL), or import an IPA.
6. After the first install, unplug the phone and check Wi-Fi discovery and renewal.

## First install on macOS

1. Install Docker Desktop **4.34+**, `git` and `python3`. The built-in Python USB relay needs no `socat` or Homebrew.
2. In Docker Desktop, open **Settings → Resources → Network → Enable host networking** and restart Docker Desktop. Enable launch at login and keep the Mac awake when renewals are due.
3. Clone the repository and run `./bin/build-docker.sh`. It installs a LaunchAgent relay that forwards macOS `usbmuxd` on `127.0.0.1:27015` into the container.
4. Connect the iPhone over USB, trust the Mac, and in Finder turn on **Show this iPhone when on Wi-Fi**. Then follow the dashboard steps.

## Dashboard

- **Top tabs:** **Apps** and **Sources**, an **Apple / Android** switch, and **Settings**.
- **Apps steps:**
  1. **Connect your iPhone:** each phone shows its real path, **USB cable** or **Wi-Fi \<address\>**.
  2. **Apple Account**
  3. **Apps:** per-device inventory, install, re-sign, automatic renewal.
- **Below the steps:** **System** (versions, diagnostics) and **Remote access** (NetBird details, peers, connection per iPhone).
- **Activity** is a bar along the bottom. Click it to open; click it again or press **Esc** to close. It opens by itself while a job runs.
- **Renewal:** an unchanged, already-installed app is renewed **profile-only**, with fresh provisioning profiles and no re-sign or reinstall (about 8 s). A manual single-app **Re-sign** always reinstalls.

## What “AltStore JSON source” means here

- **Reuse an existing JSON source URL**; no change to its `.ipa` hosting or `downloadURL` is needed.
- Standard AltStore `apps[]` entries are supported, with `bundleIdentifier` and either a top-level `downloadURL` or a `versions[]` list. Android entries use an `android` object (see below).
- **Install** imports the IPA to the local server, checks its bundle ID and starts signing and installation.
- Renewals use the **locally cached IPA**. Automatic app updates from sources can be enabled per app.
- HTTPS public URLs are allowed by default. For LAN-hosted JSON or IPAs, set `ALLOW_HTTP_SOURCES=1` and/or `ALLOW_PRIVATE_SOURCE_URLS=1` in `build/sideloop/.env` and rebuild. **Private URLs increase SSRF exposure.**

## Networking

- **Ports:**
  - The dashboard listens on TCP **38080**.
  - The macOS relay listens only on loopback TCP 27015.
  - Linux uses host networking; macOS uses Docker Desktop host networking plus the relay.
- **Anisette:** data comes from `ANISETTE_SERVER`, which defaults to `https://new.ani.sidestore.io`.
- **Access:** protect the dashboard with its password and **never port-forward 38080**. For remote dashboard access use a private VPN such as NetBird (see below).

Compose commands (from the project folder):

- Ubuntu: `docker compose -f build/sideloop/docker-compose.yml -f deploy/ubuntu-host.yml ...`
- macOS: `docker compose -f build/sideloop/docker-compose.yml -f deploy/mac-host.yml ...`

Append `ps`, `logs -f`, `down` or `up -d --build`. On macOS the relay is managed by `bin/lib/macos-relay.sh install|uninstall`.

## Constraints and transparency

- **No bypass** of Apple signing requirements. A free Apple ID has **7-day** provisioning profiles and **up to three active apps per device**; extensions use additional App IDs. Automatic renewal is best-effort, **not permanent signing**.
- **Renewal timing:** a renewal needs the iPhone reachable on the **Mac's local network or USB**, and normally unlocked. iOS refuses the install protocol over a VPN such as NetBird (tested December 2026).
- **iOS changes:** Apple can change its device interfaces. If the signing identity or bundle ID changes, a reinstall may not keep app data. Keep backups.
- **Credentials:** Sideloop and AltServer-Linux receive your Apple ID credentials. Use a separate Apple ID.
- **Upstream checkout:** `bin/build-docker.sh` **never silently updates** the upstream Sideloop checkout; review it before updating.

## Licensing

SideLoader's own files are MIT licensed (see `LICENSE`). The Sideloop backend is MIT; other upstream dependencies keep their own licenses.

# Feature notes

## iPhone over Wi-Fi on macOS

The iPhone no longer needs the cable once the Mac can see it on Wi-Fi.

- **Why it was USB-only:** macOS's device service lists Wi-Fi iPhones with a macOS-format IPv6 address (address family 30). The container's libusbmuxd 2.1.0 drops that record. libimobiledevice would also try to reach the phone's link-local address directly, which the Docker Desktop VM can't do.
- **What changed:** `bin/lib/usbmux-relay.py` now presents Wi-Fi iPhones to the container as devices reached through the Mac's own tunnel. That's the same `Connect` path a cable uses. After a successful connection the relay passes bytes through untouched. When a phone is on both cable and Wi-Fi, the cable is listed.
- **Requirements:** the phone has been trusted over USB once, **Show this iPhone when on Wi-Fi** is on in Finder, and the phone is unlocked or awake on the same network. `./bin/build-docker.sh` reinstalls the relay LaunchAgent, so the change applies on the next build.
- **Turning it off:** pass `--usb-only` to the relay.
- **Display:** the container sees every relayed phone as USB, so the relay reports the real type and address to SideLoader, which shows **USB cable** or **Wi-Fi \<address\>**.

## Remote access over NetBird (macOS)

**Finding (tested 2026-12-03, iPhone S):** iOS answers lockdown (port 62078, used for installs and renewals) only on its local network. Over NetBird it accepts the TCP connection, then resets every request. **Installs and renewals therefore need the iPhone on the Mac's Wi-Fi or a USB cable.** Doing them remotely would need iOS 17's RemotePairing protocol, which is not built.

What does work:
- **Dashboard over NetBird:** Apps → **Remote access** shows this Mac's NetBird IP and name, the dashboard URL (`http://<mac-netbird-ip>:38080`) and the NetBird peers. The relay reads these with `netbird status --json` (read-only) and passes on only IPs, names and connection state.
- **Lazy peer wake-up:** when that status poll finds an idle NetBird peer, the Mac relay sends one ICMP ping to its NetBird IP and refreshes the status. Failed wake-ups are limited to one attempt per peer every five minutes.
- **True connection type:** Step 1 and the panel show each iPhone as **USB cable**, **Wi-Fi \<address\>** or **Fixed IP \<address\>**, read from macOS usbmuxd. The container itself sees every phone as "USB" because the relay tunnels Wi-Fi phones.
- **Local fixed addresses:** if macOS stops listing an iPhone that is still on the Wi-Fi, the relay reaches it at an address saved in the panel, stored in `build/sideloop/data/static-devices.json`. An address counts as answering only if lockdown replies.

Code: `bin/lib/usbmux-relay.py`, `overlay/patch-remote-access.py`, `remote-ui.js`, `remote.css`; tests in `tests/test_usbmux_relay.py` and `tests/test_remote_access.py`.

## Android APK install (Apple/Android switch on Apps)

The top of **Apps** (`/#apps`) has an **Apple / Android** switch, remembered per browser. Apple keeps the existing flow unchanged.

**Android** installs signed `.apk` files with ADB, over a USB cable or Wi-Fi. It needs no Apple ID, re-signing or 7-day refresh.

1. **USB cable.** Turn on Developer options → **USB debugging**, plug in with a data cable, then accept **Allow USB debugging?** on the phone.
   - On macOS, Docker Desktop can't see USB devices. The container therefore uses the **Mac's adb server** (`SIDELOADER_ADB_SERVER=127.0.0.1:5037` in `deploy/mac-host.yml`), which `build-docker.sh` starts when Android platform-tools is installed.
   - If the Mac server isn't running, SideLoader falls back to an adb server inside the container (Wi-Fi only) and shows a hint.
   - On Linux, the container's own adb server sees USB through `/dev/bus/usb`.
2. **Wi-Fi (Android 11+, same network).** Open Developer options → **Wireless debugging** → **Pair device with pairing code**. Enter the pairing IP:port and the 6-digit code, then click **Pair**. Then enter the **IP address & port** from the main Wireless debugging screen and click **Connect**.
   - SideLoader remembers the phone and reconnects on later visits.
   - The connect port changes when Wireless debugging restarts; use **Reconnect** or enter the new port.
The Android side mirrors Apple's steps:

- **Step 1 · Connect your Android** lists phones (USB or Wi-Fi) with the two connection options above.
- **Step 2 · Apps** has a phone picker, **Scan Android** and **Add app**.
  - **Installed apps** lists sideloaded apps (not installed by a store). **Show store apps** lists everything.
  - Each installed app has **Uninstall** (after confirmation; this deletes its data). An **Update** button appears when a newer version is known.
- **Add app** opens two panels, like Apple:
  - **From Sources** lists Android entries from your saved `altstore.json` sources, plus `.apk` assets of each source repository's newest GitHub release (one row per download URL).
  - **Imported APKs** holds uploaded `.apk` files (**Import APK**).
- Installs run `adb install -r`, which keeps app data. Install refuses:
  - an APK whose package differs from its source listing;
  - an APK signed with a different key than the installed copy (uninstall that copy first).

Android entries in `altstore.json` go in a top-level `android` object (or list), or in an `android` object inside an iOS app entry:

```json
"android": {"name": "AJ Ops", "packageName": "com.itspector.ajops", "version": "1.3.15",
            "buildVersion": "118", "type": "apk",
            "downloadURL": "https://github.com/ssnanda/ajopsios/releases/download/android-latest/ajopsios.apk"}
```

`buildVersion` is the Android versionCode. It lets SideLoader show **Install**, **Update** or **Installed** without downloading the APK.

Implementation notes:

- The image gains Debian's `adb` package.
- The container's fallback adb server uses port 5038, so it never clashes with a host adb on 5037.
- The adb key, saved phones, imported APKs (`apks/`), extra repositories and APK metadata live in `build/sideloop/data/android/`. Rebuilds don't require re-pairing.
- GitHub release listings are cached for 5 minutes. **Refresh** forces a reload.
- The saved read-only GitHub token, if any, is used for private repositories.
- The overlay is `overlay/patch-android.py`, `android.py`, `android-ui.js` and `android.css`. Tests are in `tests/test_android.py`.

## AltServer upstream links and local uninstaller (v0.2.0+15)

SideLoader uses the **maintained [jaakkopalvaila/AltServer-Linux NG branch](https://github.com/jaakkopalvaila/AltServer-Linux/tree/ng)**, not the older NyaMisty fork. The Apps dashboard displays the backend's actual Docker-built commit with **GitHub source** and **Recent commits** links immediately beside the revision, plus the existing **Check for updates** button. The pinned revision remains `5c32531fe0eb6ff87ed8f7b137da803c91945a02` until an upstream upgrade is reviewed and tested. GitHub source updates never change an installed Docker image on their own.

To **uninstall** the local SideLoader service on Mac or Ubuntu/Linux, run `./bin/uninstall.sh`. It stops and removes the dedicated `sideloop` Docker Compose containers (including its anisette container), and on Mac removes only SideLoader's own USB relay LaunchAgent. It **preserves** IPA files, device pairing, signing data, source lists and GitHub token, Compose volumes, and the Docker image, so reinstalling is possible without reconfiguring. It does **not** remove any app from your iPhone.

For a permanent local data wipe, run `./bin/uninstall.sh --purge-data` and type `DELETE` at the prompt. Alternatively, `./bin/uninstall.sh --purge-data --yes` explicitly confirms deletion without prompting. This permanently removes `build/sideloop/data/`, the upstream checkout's `.env` file, and the Compose project's anisette Docker volume. Use `--remove-image` to additionally delete the local `sideloop` Docker image (requires confirmation, or `--yes`). `./bin/uninstall.sh --purge-data --remove-image --yes` performs both cleanup options. The scripts do **not** remove your SideLoader Git checkout, the ignored upstream source checkout, unrelated images, or your iPhone's installed apps. Run the default uninstall before any data purge if you want to preserve a recoverable configuration.


## Build and version visibility (v0.2.0+16)

`./bin/pull-latest.sh` displays the **local and GitHub SideLoader versions and commit IDs before updating**, the changed-file summary, and both versions afterward. It preserves local commits, uncommitted changes, and ignored `build/` data; a successful pull never pushes. `./bin/pull-latest.sh --force` remains destructive and should only be used when you deliberately want to discard local work.

`./bin/build-docker.sh` applies the patches to the persistent upstream checkout and **then builds/restarts** the Docker container. A source-overlay migration failure before the Docker command does *not* rebuild the image. `./bin/build-docker.sh --no-cache` forces all image layers to rebuild from scratch; normal builds reuse unchanged Docker layers. The build prints a clear start message, the upstream Sideloop revision, and running container status. If the checkout has uncommitted changes, it first runs `./bin/bump-version.sh` (interactive; commits and pushes after confirmation). Use `--skip-bump` to build without it, or `--no-push` to commit locally only.

The Apps page displays **Sideloop core** separately from AltServer-Linux: the Sideloop upstream Git commit (`filippofinke/sideloop`), the **SideLoader overlay version**, and a UTC preparation timestamp. This is an identifiable Git-based source revision, not an invented Sideloop semantic release version. It comes from a build manifest embedded in the Docker image so an old running container cannot report a newer checkout just because local files changed. Both original Sideloop source files and SideLoader overlay code contribute to the running app. The Step 1 navigation migration now safely detects already-upgraded four-step dashboards and no longer aborts on their newer labels.

## Pull script version report (v0.2.0+17)

`./bin/pull-latest.sh` always prints the local SideLoader version before contacting GitHub, then shows local/GitHub versions and commit IDs before and after synchronizing. It also reports changed files, preserves local commits/edits and ignored build data, and does not rebuild Docker or push to GitHub. If the updater script itself changes, it invokes the new version in read-only report mode to show the updated version immediately without another Git fetch or pull. `--force` remains explicitly destructive and never deletes ignored `build/` data.


## Existing-checkout installation workflow migration (v0.2.0+18)

`./bin/build-docker.sh` can be run repeatedly against the existing ignored `build/sideloop/` checkout. The Step 4 Install migration recognizes both the old dashboard's immediate closing template tag and the newer navigation overlay's separate closing line. It also recognizes the navigation overlay's `data-step-open="3"` control instead of expecting only `data-go="settings"`. Both layouts are validated before removing the duplicate install controls. If an unknown dashboard layout is encountered, the patch stops without writing a partially migrated index page. This fixes `Cannot safely locate duplicate install controls` without deleting IPAs, account information, pairing, or other runtime data. Four targeted regression tests cover both markup variants, repeat builds, JavaScript syntax, and safety checks.


## Responsive layout and Apple authentication status (v0.2.0+19)

The Apps screen uses a wider desktop layout and wraps AltServer-Linux version, GitHub source, recent commits, and update controls without overlapping at different browser zoom levels. The original mobile layout remains. The responsive patch runs on every build and is repeat-safe for existing `build/sideloop` checkouts.

AltServer error `-36607` is now classified explicitly as an **Apple authentication response** (possibly involving the configured anisette service), **not** proof that the Apple Account is locked or the password is wrong. After the first unsuccessful signing attempt, SideLoader's persistent guard continues blocking unattended and manual retries until explicitly resumed. The Activity log includes the actual Apple Account passed to AltServer. Avoid repeated attempts; verify the account in a browser and inspect the anisette configuration before intentionally resuming.


## Single authorized AltServer invocation (v0.2.0+20)

SideLoader now **atomically reserves one signing attempt on disk immediately before invoking AltServer-Linux**, rather than waiting to record a failure after the process exits. This protects against duplicate Install clicks, scheduler races, cancellation, `SIGTERM`, Docker restarts, timeouts, and lost output. A reserved attempt **remains blocked until either the app is signed and its device provisioning profile has been verified, or the user explicitly selects "Issue resolved — allow one new attempt"**. On a recognized failure, Activity displays the Apple error; on an interrupted job, SideLoader explains that the outcome is unknown. Switching Apple Accounts does not implicitly clear the global lock or authorize another Apple request. Automatic renewal for an unverified account stays disabled. **Exception:** an AltServer timeout (`timeout`, exit 124) releases the reservation instead of pausing, because it is a connection hang rather than an Apple rejection; Apple error codes found in the same output still pause. A nonzero job exit after a verified install (post-install housekeeping) never creates a pause.

The guard uses an attempt-specific random token so a stale signing process cannot falsely clear a newer attempt. The state stores only hashed account identity, timestamp, error code and actionable text; it does not store the password, email address, raw AltServer output, or 2FA code. A read-only device check does not spend the attempt allowance. Local `build/sideloop/data` remains intact across rebuilds.

**One attempt means one AltServer process launch per explicit installation action**, not necessarily one HTTP request. Apple's two-factor authentication may involve several network exchanges inside that single invocation. AltServer-Linux NG currently does not provide a supported native Apple web-login/session handoff. A successful login at `account.apple.com` proves access to Apple's website but does not authenticate the AltServer developer-signing protocol. Apple app-specific passwords are intended for authorized third-party services and are not verified here for AltServer's developer signing. Never treat a saved password as verified until a successful signed installation.

After upgrading, if the previous Apple Account failed, save the new account first, review its status, and explicitly permit one new manual installation. Do not enable scheduled renewals until the first successful manual install. There is no fixed Apple cooldown that guarantees avoiding account security locks.


## Repeat-build repair for AltServer links (v0.2.0+21)

When an existing `build/sideloop/sideloop/index.html` has already received the AltServer source links and responsive desktop layout, `patch-backend-info.py` now recognizes the fully installed **GitHub source**, **Recent commits**, and **Check for updates** controls without expecting the old `<span>${version}</span>` HTML structure. Rebuilding does not duplicate links or discard the responsive wrapper. Partial or ambiguous UI state fails safely. The issue appeared as `Cannot safely patch AltServer backend prominent upstream repository and commit links: expected 1 anchor, got 0`; it was a source-migration error before Docker started, not an Apple sign-in problem. `./bin/build-docker.sh` remains safe for preserved IPAs, pairing data and signing settings. Regression tests cover first builds, repeat builds after the responsive overlay, and partial links.


## Prominent pull status and app-specific-password diagnostics (v0.2.0+22)

`./bin/pull-latest.sh` now shows bold terminal banners with wide separators: **CHECKING GITHUB**, **UPDATE AVAILABLE**, **UPDATING SIDELOADER**, and **UPDATE COMPLETE** when it actually downloads and applies changes. When the local commit is exactly the GitHub commit it instead displays **ALREADY ON LATEST VERSION** and does **not** run an unnecessary rebase or touch the local worktree. When local commits already include the latest GitHub commit, it displays **LATEST GITHUB VERSION ALREADY INCLUDED — LOCAL COMMITS RETAINED**. The script continues to report local/GitHub versions, commit IDs, and changes and to preserve user edits and ignored Docker data. Interactive macOS/Linux terminals render banners in bold (plain uppercase text in redirected logs). A `--force` operation is explicitly labeled **FORCE RESET**, not a normal update. The updater does not rebuild or restart Docker.

AltServer error **`-22406`** now receives a distinct signing-failure message: the provided password was rejected. The user's observed app-specific password was rejected by the AltServer developer-signing flow, even though Apple website login can succeed with the regular password. Do not retry app-specific passwords for this backend; use the ordinary account password only after checking account access and signing configuration, and make one explicitly authorized attempt. The existing persistent single-attempt reservation remains active after a failure. A failed password is not by itself evidence of an Apple Account security lock.


## Clear old Activity logs (v0.2.0+23)

Open **Activity → Clear old logs** to erase the saved `refresh.log` and in-memory output of completed jobs, after a destructive-action confirmation. This authenticated, same-origin POST refuses to run during a manual or automatic job. It does not delete Apple Account settings, the one-attempt signing guard, IPAs, device pairing, app profiles, other state or Docker engine logs. The sanitized Diagnostics report still shows the signing guard's blocked status, code, and reason after old messages are cleared. Removing logs does not fix Apple authentication `-36607`; do not repeatedly retry the same account.


## Unified Apps step, iPhone inventory, and compact versions (v0.2.0+24)

The dashboard now has three setup steps: **1 Connect iPhone**, **2 Apple Account**, **3 Apps**. Steps 1–2 are slim, and their connection/verification status appears to the right when closed; the **Apps** step stays expanded by default. Step 3 combines an imported IPA list, **Scan apps** for the selected registered iPhone, checkboxes for currently installed user apps and stored IPAs, **Sync selection**, and individual **Install/Re-sign/Remove** controls. Device scanning uses `ideviceinstaller list --user --xml` (read-only, no Apple sign-in); it can show Xcode-installed apps, but **also App Store apps**, because iOS doesn't consistently expose which apps were sideloaded. Unrecognized app origins are marked as unverified rather than falsely declaring them sideloaded.

Checking an imported IPA missing from the iPhone and choosing **Sync selection** permits **one** explicit AltServer signing action. Selecting two or more missing IPAs is blocked to prevent repeated Apple requests. Unchecking currently installed apps and choosing Sync requests **uninstallation from the iPhone**, with an explicit confirmation listing names and warning that app data may be erased. The backend refuses removal during active jobs, validates bundle IDs and registered devices, rechecks current inventory, and does not touch saved IPAs, Apple credentials, signing locks, or pairing data. Installing and re-signing individually still require explicit confirmation and remain disabled while the one-attempt guard is blocked. The server never silently reinstalls an app whose original IPA is missing.

Each managed installed-app card also has **Uninstall**. It opens the same explicit device-removal confirmation, removes the app and its on-device data from the selected iPhone, and preserves the saved IPA in SideLoader for a later installation.

**Re-sign all** immediately starts one background server job for every installed managed app assigned to the selected iPhone, without a confirmation screen. Apps are processed sequentially and the job continues if the browser is closed. Each refresh still signs and reinstalls the app bundle because iOS cannot replace an installed app's signature in place. Activity reports AltServer time separately from local post-install verification time, making backend signing/install latency distinguishable from SideLoader checks.

**Reinstall latest** is also the confirmation: after SideLoader verifies that the app is still installed and replaces the saved IPA from its source, it starts the single signing/install job in the background. It does not require a second **Confirm re-sign** click or open Activity during normal progress. Activity opens automatically only when a verification code or failure needs attention. A paused signing safety lock still prevents a new Apple request until the prior failure is reviewed.

The large Sideloop/AltServer version cards are replaced with a short footer-style status strip: SideLoader overlay version and Sideloop source revision on the left, pinned AltServer NG revision, a manual **Check updates** button, and a status indicator on the right. The indicator turns red only when GitHub comparison confirms a newer backend revision. Checking is read-only; it neither downloads signing binaries nor authenticates with Apple. The previous provenance functions are retained unused internally to keep overlay migrations repeat-safe.


## Apple two-factor prompt safeguards (v0.2.0+25)

SideLoader's pinned AltServer-Linux NG source already contains the October 2026 trusted-device 2FA support (GrandSlam `hsc 409` without `au`, including refreshed anisette between sign-in steps). This release does **not** patch or upgrade the signing backend, trigger Apple login, or alter credentials/provisioning/pairing data.

The existing **Verification Code** prompt now validates a six-digit numeric code in the browser **and** again in the server's PTY input handler, permits submission only when an interactive manual refresh job is actively requesting a code, and blocks repeated submissions to the same prompt. The submitted code is cleared from the browser input and redacted if the terminal echoes it, including if output arrives in pieces. Logs and the API output mask standalone six-digit code tokens. After a failed signing attempt, the existing persistent one-invocation guard continues blocking retries until explicitly resumed.

No Apple Account or real device sign-in is performed by the unit tests. This is prompt safety, **not** a fix for `-36607`, `-80046`, SMS delivery, or Apple's server-side restrictions. Rebuild locally to activate the patch.


## Persistent-checkout Apps migration hotfix (v0.2.0+26)

Fixes `Apps dashboard patch inventory import: expected one anchor, got 3` after a local repeat build. The Apps overlay now inserts its inventory import beside the unique original Sideloop module import instead of relying on the number of earlier log-maintenance imports. It also recognizes an inventory import already present in another position. Added regression fixtures for repeated log imports, already imported inventory, repeat migrations and an unknown original import. This migration only rewrites application source in the ignored upstream checkout; saved `build/sideloop/data` IPAs, devices, credentials, and signing safety state remain untouched. Rebuild with `./bin/pull-latest.sh && ./bin/build-docker.sh`.


## Repeat-build overlay hardening (v0.2.0+28)

Fixed a persistent-checkout `Apps dashboard patch uninstall POST route: expected one anchor, got 4/5` failure and the analogous GET-route failure by finding the actual POST route dictionary and authenticated GET handler, rather than counting duplicated old log-route lines. Added a single inventory route even where older overlays left 3–10 duplicate logging entries. The Apple-verification, AltServer-backend, log-maintenance and Sideloop-version patchers now check for their own feature symbols before reinserting imports, methods or routes, preventing those overlays from repeatedly duplicating one another on every rebuild. Regression fixtures cover repeated logs and fail-closed handling of unrecognized server layout. No runtime IPA, pairing, Apple credential, or signing guard data is changed; no Apple sign-in is initiated.
