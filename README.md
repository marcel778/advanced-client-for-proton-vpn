<div align="center">

# Advanced Client for Proton VPN

**An unofficial desktop client for Proton VPN on Linux, built with Qt 6 and QML for KDE Plasma.**

[![License: GPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later-blue.svg)](LICENSE)
![Platform: Linux](https://img.shields.io/badge/platform-Linux-informational.svg)
![Desktop: KDE Plasma 6](https://img.shields.io/badge/desktop-KDE%20Plasma%206-1d99f3.svg)
![Python 3 · PySide6](https://img.shields.io/badge/Python%203-PySide6%206.12-3776ab.svg)
![Status: unofficial](https://img.shields.io/badge/status-unofficial-lightgrey.svg)

English · [Deutsch](README.de.md)

<img src="screenshots/route.gif" alt="The map shows the encrypted tunnel through the Secure Core server in Sweden to the exit in Germany, then the open last leg to the website" width="860">

</div>

> [!IMPORTANT]
> This is an independent community project. It is **not** made, endorsed or supported by
> Proton AG. "Proton" and "Proton VPN" are trademarks of Proton AG. You need your own Proton
> VPN account and the official Proton VPN app for Linux, whose libraries this client uses.

## Why another client?

The official Linux app does the job. This one adds what a desktop power user tends to miss:
a map that shows **where your traffic actually goes**, a built-in **leak test with WebRTC**,
**pause**, **automation**, **rules per network**, **custom server lists**, a **speed test**,
a **terminal command** and a **D-Bus API**. It sits next to Proton's own app and uses the
same account, settings and connection.

## Contents

- [Features](#features)
- [Installation](#installation)
- [Usage](#usage)
- [Terminal, scripts and D-Bus](#terminal-scripts-and-d-bus)
- [Privacy](#privacy)
- [Development](#development)
- [License and credits](#license-and-credits)

## Features

### See your route

<img src="screenshots/main-window.png" alt="Main window connected through Secure Core" width="860">

- The map draws every connection up to the website: the **encrypted tunnel** as a tube with
  locks, the **unencrypted last leg** from the exit server to the website as a dashed line.
- **Secure Core** runs through the entry server (Switzerland, Iceland or Sweden) to the exit
  country. Requests travel out, responses come back the same way.
- Zoom with the mouse wheel or touchpad, the buttons in the corner, or Ctrl + / Ctrl − / Ctrl 0.
  Animations can be switched off in Settings → App.

### Find the right server

| Countries and servers | Profiles and server lists |
|---|---|
| <img src="screenshots/country-servers.png" alt="Server list of a country with load and features" width="420"> | <img src="screenshots/profiles.png" alt="Profiles and custom server lists" width="420"> |

- **Filters** for P2P, Streaming, Tor and Secure Core. With a filter on, "Fastest" only picks
  matching servers.
- **Ping ranking**: measures the three least loaded servers per country (only while
  disconnected) and can rank "Fastest" by ping plus load instead of Proton's score.
- **Profiles**: target, server type, Secure Core and optionally protocol, NetShield and port
  forwarding in one click.
- **Server lists**: your own mix of countries and single servers, e.g. "Close and fast" =
  DE, NL, CH, AT. Connecting picks the best server of the list.
- **Favorites** and **Recent** tabs, and a tray menu with all of it.

### Check that nothing leaks

| Leak test with WebRTC | Connection details |
|---|---|
| <img src="screenshots/leak-test.png" alt="Leak test: IP, DNS, IPv6, kill switch and WebRTC" width="420"> | <img src="screenshots/connection-details.png" alt="Live throughput graph, entry and exit IP" width="420"> |

- **Leak test**: public IP, DNS queries, which DNS server the tunnel uses, IPv6, whether the
  kill switch really blocks, and **WebRTC**. For WebRTC the app asks a STUN server, like a
  browser does, which address it sees, and warns about browsers that split tunneling sends
  past the VPN. One click opens an independent check in your own browser.
- **Connection details**: live throughput graph, protocol, server port, entry and exit IP,
  load and duration.
- **Speed test** with and without VPN, kept in a history.

| Speed test | History |
|---|---|
| <img src="screenshots/speed-test.png" alt="Speed test with previous measurements" width="420"> | <img src="screenshots/history.png" alt="Connected time per day and recent connections" width="420"> |

### Let it run by itself

| Automation | Networks |
|---|---|
| <img src="screenshots/automation.png" alt="IP rotation and commands on events" width="420"> | <img src="screenshots/networks.png" alt="Wi-Fi protection and rules per network" width="420"> |

- **Pause** for 5, 15 or 60 minutes, then reconnect to the same server.
- **Reconnect automatically** after a drop, with growing intervals, and at once when the
  network returns. If the connection keeps dropping right after it comes up, the app stops
  trying, disconnects and tells you to choose another protocol.
- **Change IP regularly**: every 15 minutes to 3 hours, another server in the same country.
- **Commands on events** (connected, disconnected, dropped, port changed) with environment
  variables such as `$APVC_SERVER`, `$APVC_IP` and `$APVC_PORT`. Templates update qBittorrent
  or Transmission when Proton assigns a new forwarded port.
- **Rules per network**: for a Wi-Fi, wired network or phone tethering connect, pick a profile
  or list, disconnect or do nothing.
- **Wi-Fi protection**: warns in open (or all unknown) Wi-Fi networks, or connects by itself.

### Protocols, DNS and split tunneling

| Protocols | Split tunneling |
|---|---|
| <img src="screenshots/protocols.png" alt="Protocol list with WireGuard, OpenVPN and the beta protocols" width="420"> | <img src="screenshots/split-tunneling.png" alt="Apps and networks that bypass the VPN" width="420"> |

- **WireGuard (UDP)**, **OpenVPN (UDP/TCP)** and, with Proton's beta package
  `proton-vpn-linux`, **Stealth**, **Proton WireGuard (UDP/TCP)** and **Smart**. Without the
  package these never show up.

  > **Known issue:** with NetworkManager 1.54, OpenVPN and the beta protocols drop a few
  > seconds after connecting. The cause lies between Proton's library and NetworkManager,
  > not in this app. Use WireGuard there.
- **Custom DNS servers** (IPv4 and IPv6). NetShield filters through Proton's DNS, so the two
  exclude each other, and the app says so.
- **Split tunneling** for apps and IP ranges, excluded or exclusive. Uses Proton's own
  service, needs a paid plan and does not apply while the kill switch is on.
- **NetShield**, **kill switch**, **VPN Accelerator**, **port forwarding** and **moderate NAT**,
  shared with Proton's app.

### Fits into the desktop

<img src="screenshots/tray-icons.png" alt="Tray icon: green shield with check when connected, amber when connecting, red with cross when disconnected" width="540">

- **Tray icon** with a clear state at a glance, on dark and light panels.
- **Autostart**, an **application menu** entry, a **global shortcut** (Meta+Alt+V, off by
  default) and **KRunner**: type "vpn", "vpn switzerland", "vpn pause 30" or "vpn ip".
- **Languages**: English, German, French and Spanish, switchable while the app runs.
- **Diagnostics**: recent log lines and a problem report without account, email, public IP
  addresses, MAC addresses, Wi-Fi names or the content of your commands.

## Installation

Tested on Ubuntu 26.04 with KDE Plasma 6. The install script also knows Debian, Linux Mint
and other Ubuntu relatives, Fedora and Arch Linux; it has not been tried there yet. Feedback
is welcome.

1. **Install the official Proton VPN app** and sign in there once. It brings the libraries
   this client uses. Proton's guides:
   [Debian and Ubuntu](https://protonvpn.com/support/linux-vpn-debian-ubuntu) ·
   [Linux Mint](https://protonvpn.com/support/linux-vpn-mint) ·
   [Fedora](https://protonvpn.com/support/official-linux-vpn-fedora) ·
   [Arch Linux](https://protonvpn.com/support/linux-vpn-arch)
2. **Get this client and set it up:**

   ```sh
   git clone https://github.com/marcel778/advanced-client-for-proton-vpn.git
   cd advanced-client-for-proton-vpn
   ./install.sh
   ```

   Without `git`, take the archive of the [latest release](https://github.com/marcel778/advanced-client-for-proton-vpn/releases/latest):
   unpack it and run `./install.sh` in its folder.

   The script checks that Proton's app is there, installs missing system packages (asking
   for your password once), downloads Qt for Python (PySide6, about 300 MB) into the folder
   `.venv` and adds an application menu entry. `./install.sh --dry-run` shows first what it
   would do, `--no-menu` skips the menu entry. Running it again does no harm.
3. **Start it** from the application menu or with:

   ```sh
   ./run.sh            # real connection, uses the sign-in of the official app
   ./run.sh --demo     # made-up servers, connects nothing: try the interface risk-free
   ./run.sh --hidden   # start in the system tray only (e.g. for autostart)
   ```

   Settings → App can add autostart, an application menu entry, the `apvc` command and
   KRunner. These entries point to `run.sh` in this folder; after moving the folder, switch
   them off and on again.

<details>
<summary>Set it up by hand (without the script)</summary>

```sh
sudo apt install python3-venv     # Debian, Ubuntu, Mint only: venv comes separately there
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -r requirements.txt
```

`--system-site-packages` matters: the virtual environment has to see Proton's system
libraries. On X11, Qt also needs `libxcb-cursor0` (Fedora and Arch: `xcb-util-cursor`).

</details>

## Usage

- **Quit the official app first.** Both control the same connection and kill switch.
- Settings such as kill switch, protocol and NetShield are shared with the official app.
- Quitting this app leaves the VPN connection as it is.
- The app runs only once. Starting it again brings the running window to the front.
- In demo mode, the chip "Demo mode · Simulate drop" in the bottom bar simulates a dropped
  connection.

## Terminal, scripts and D-Bus

`apvc` controls the running app (Settings → App links it to `~/.local/bin/apvc`, otherwise
use `./apvc` in this folder):

```sh
apvc status              # state; --short for one line (e.g. a Plasma widget), --json
apvc connect de          # also: switzerland, CH#4, profile:Torrent, list:"Close and fast"
apvc connect             # fastest server
apvc pause 30 | resume | rotate | disconnect | toggle
apvc profiles | lists | countries
apvc watch               # follow state changes
apvc start               # start the app in the background
```

If the app is not running, `apvc` exits with code 3. Underneath is the D-Bus interface
`io.github.apvc.Client` at `/Client` with the methods `Status`, `Connect`, `Disconnect`,
`Toggle`, `Pause`, `Resume`, `Rotate`, `Profiles`, `Lists`, `Countries`, `ShowWindow` and
`Activate` (ShowWindow with an XDG activation token), and
the signal `StatusChanged` (JSON). Demo mode registers as `io.github.apvc.Demo`:
`APVC_DBUS_NAME=io.github.apvc.Demo apvc status`.

## Privacy

The app has no telemetry and no server of its own. It talks to:

| Service | When | Why |
|---|---|---|
| Proton's API (through Proton's library) | always | sign-in, server list, connection, public IP check |
| Proton VPN servers | ping ranking, on demand, only while disconnected | latency (ICMP ping) |
| The connected Proton server | NetShield counter, only if you switch it on | blocked request counts |
| `stun.cloudflare.com`, then `stun.l.google.com` | leak test | the address WebRTC would reveal |
| `speed.cloudflare.com` | speed test, on demand | download and upload measurement |
| `browserleaks.com` | only when you click "Check in browser" | opens in your own browser |

Proton's library identifies itself to Proton's API as Proton's Linux client. This project
has no agreement with Proton, and Proton may change its API at any time.

Settings, history and speed tests stay on your computer in
`~/.config/advanced-client-for-proton-vpn/` and `~/.local/share/advanced-client-for-proton-vpn/`.
Your Proton password and session are handled by Proton's library and your system keyring,
not by this app.

## Development

```sh
./run.sh --demo --debug     # interface with test data, verbose log
SHOT_LANG=en QT_QPA_PLATFORM=offscreen .venv/bin/python tools/screenshot.py /tmp/shots readme
```

The second line renders the pictures in this README.

```sh
.venv/bin/python -m unittest              # all tests, about a minute
.venv/bin/python -m unittest tests.test_reconnector
```

The tests in `tests/` need no VPN, no Proton account and no network: they use the demo
service and fakes, and they leave your settings alone.

- **Layout**: `tunnel/` holds the app (Python backend; `tunnel/qml/` the interface),
  `tools/` the helper scripts, `tests/` the tests.
- **Translations**: source texts are German in the code (`qsTr("…")`, `tr("…")`), and
  `tunnel/i18n/<lang>.json` maps them. After changing texts run `tools/i18n_extract.py`,
  fill the empty entries and check with `tools/i18n_extract.py --check`.
- **Screenshots**: `tools/screenshot.py <folder> [readme|features|map|new|proto|webrtc|lang|reconnect]`
  renders the interface in demo mode without a screen. `APVC_DEMO_NO_PROTUN=1` shows it as
  it looks without Proton's beta package.
- **Map**: `tools/build_map.py` builds `tunnel/assets/world.json` from world-atlas.

Contributions are welcome, see [CONTRIBUTING.md](CONTRIBUTING.md). For security issues see
[SECURITY.md](SECURITY.md). What changed in each version is in [CHANGELOG.md](CHANGELOG.md).

## License and credits

Copyright © 2026 marcel778 and contributors.

This program is free software: you can redistribute it and/or modify it under the terms of
the **GNU General Public License as published by the Free Software Foundation, either
version 3 of the License, or (at your option) any later version**. It is distributed in the
hope that it will be useful, but **without any warranty**; without even the implied warranty
of merchantability or fitness for a particular purpose. See [LICENSE](LICENSE) for the full
text.

The client uses Proton's Linux libraries, which are licensed under the GPL 3.0 or later.
Map data: [Natural Earth](https://www.naturalearthdata.com/) (public domain), converted by
[world-atlas](https://github.com/topojson/world-atlas) (ISC license). Icons come from the
system's icon theme at runtime and are not part of this repository. Details:
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Proton, Proton VPN, NetShield, Secure Core and Stealth are names or trademarks of Proton AG.
They are used here only to say which service this client works with. This project is not
affiliated with, endorsed by or sponsored by Proton AG.
