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
a **terminal command** and a **D-Bus API**. It sits next to the official app and uses the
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
  Animations can be turned off in Settings → App.

### Find the right server

| Countries and servers | Profiles and server lists |
|---|---|
| <img src="screenshots/country-servers.png" alt="Server list of a country with load and features" width="420"> | <img src="screenshots/profiles.png" alt="Profiles and custom server lists" width="420"> |

- **Filters** for P2P, Streaming, Tor and Secure Core. With a filter on, "Fastest server", the
  map and the country list only pick matching servers. The tray menu, the global shortcut,
  KRunner and `apvc` don't know the filter.
- **Ping ranking**: measures the three least loaded servers per country (only while
  disconnected) and can choose "Fastest server" by ping plus load instead of Proton's score. The
  results count for a day and only on the network where you measured. Filters, profiles and
  Secure Core always use Proton's score.
- **Profiles**: target, server type, Secure Core and optionally protocol, NetShield and Port
  Forwarding in one click.
- **Server lists**: your own mix of countries and single servers, e.g. "Close and fast" =
  DE, NL, CH, AT. Connecting picks the best server of the list.
- **Favorites** and **Recent** tabs, and a tray menu with all of it.

### Check that nothing leaks

| Leak test with WebRTC | Connection details |
|---|---|
| <img src="screenshots/leak-test.png" alt="Leak test: IP, DNS, IPv6, Kill Switch and WebRTC" width="420"> | <img src="screenshots/connection-details.png" alt="Live throughput graph, entry and exit IP" width="420"> |

- **Leak test**: public IP, DNS queries, which DNS server the tunnel uses, IPv6, routes that
  lead address ranges past the tunnel, whether the Kill Switch really blocks, also beside a
  second VPN, and **WebRTC**. For WebRTC the app asks a STUN server, like a browser does, which
  address it sees, and warns about browsers that Split Tunneling sends past the VPN. One click
  opens an independent check in your own browser. "No leak" appears only if everything could be
  measured, and the result disappears as soon as the connection, the network, the Kill Switch
  or Split Tunneling changes.
- **Protection against diversions**: an untrusted Wi-Fi can give devices routes of its own for
  parts of the internet (known as "TunnelVision") and so lead that traffic past the VPN. Tunnel
  and Kill Switch therefore get routing tables of their own, which come first. Only devices with
  a private address, such as printers or routers, stay directly reachable. If traffic goes past
  all the same, the window, the tray and `apvc` say "Not fully protected" within seconds and tell
  you what to do. The tables step into Proton's library; if that is built differently than
  expected, the app leaves it alone and only warns.
- **Connection details**: live throughput graph, protocol, server port, entry and exit IP,
  load and duration.
- **Speed test** with and without VPN, kept in a history.

| Speed test | History |
|---|---|
| <img src="screenshots/speed-test.png" alt="Speed test with previous measurements" width="420"> | <img src="screenshots/history.png" alt="Connected time per day and recent connections" width="420"> |

### Let it run by itself

| Automation | Networks |
|---|---|
| <img src="screenshots/automation.png" alt="IP rotation and commands for events" width="420"> | <img src="screenshots/networks.png" alt="Wi-Fi protection and rules per network" width="420"> |

- **Pause** for 5, 15 or 60 minutes, then reconnect to the same server, also after a restart
  of the app. If a Secure Core or Tor server is gone by then, only one of the same kind in the
  same country takes its place; without one the VPN stays off and the app tells you.
- **Reconnect automatically** after a drop, with growing intervals, and at once when the network
  returns. After the third failed attempt, every second one goes to another server of the same
  kind in the same country. If the connection keeps dropping right after it comes up, although
  the network is there, the app stops trying, disconnects and tells you to choose another
  protocol. With the Kill Switch on it does not disconnect, so the internet stays blocked until
  you do. Connections the app starts by itself are retried the same way.
- **Change IP address regularly**: every 15 minutes to 3 hours, another server in the same
  country, if possible not one of the last 20. As with any other change of server, nothing goes
  past the VPN meanwhile, also with the Kill Switch off.
- **Commands for events** (connected, disconnected, dropped, port changed) with environment
  variables such as `$APVC_SERVER`, `$APVC_IP` and `$APVC_PORT`. Templates update qBittorrent
  or Transmission when Proton assigns a new forwarded port. A command ends after two minutes or
  with the app, together with everything it has started. To leave a program running, start it with
  `program >/dev/null 2>&1 &`.
- **Rules per network**: for a Wi-Fi, wired network or phone tethering connect, pick a profile
  or list, disconnect or do nothing. "Disconnect" and "do nothing" for a specific Wi-Fi apply
  on an open network of that name only if you made the rule there. With a cable, the name
  usually stands for your computer's port, not for the network: the rule then applies wherever
  you plug it in, even in a hotel or office. If you join a network with a rule during a pause,
  "disconnect" ends the pause, and a profile or list decides what the VPN connects to
  afterwards.
- **Wi-Fi protection**: warns on open (or all unknown) Wi-Fi networks, or connects by itself.
  "Open" is every network without a password, "Enhanced Open" included. If a sign-in page got
  in the way and you disconnected, the app looks again after about two minutes.

### Protocols, DNS and Split Tunneling

| Protocols | Split Tunneling |
|---|---|
| <img src="screenshots/protocols.png" alt="Protocol list with WireGuard, OpenVPN and the beta protocols" width="420"> | <img src="screenshots/split-tunneling.png" alt="Apps that bypass the VPN" width="420"> |

- **WireGuard (UDP)**, **OpenVPN (UDP/TCP)** and, with Proton's beta package
  `proton-vpn-linux`, **Stealth**, **Proton WireGuard (UDP/TCP)** and **Smart**. Without the
  package these never show up. Newer versions of Proton's library bring them along.

  > **Known issue:** with NetworkManager 1.54, OpenVPN, Proton WireGuard and Smart may drop a
  > few seconds after connecting; they have not been tried again with current versions of
  > Proton's packages. Stealth ran there for more than 27 hours without a drop. If a protocol
  > keeps dropping, use WireGuard. After an outage with OpenVPN, websites may not open any
  > more; the app then says what helps.
- **Custom DNS servers**, at least one of them with an IPv4 address. Servers in your home
  network, such as a Pi-hole, cannot be reached through the VPN, and the app says so. NetShield
  filters through Proton's DNS, so the two exclude each other.
- **Split Tunneling** for apps, excluded or exclusive. Uses Proton's own service, needs a paid
  plan and does not apply while the Kill Switch is on or with OpenVPN; Stealth, Smart and
  Proton WireGuard need a newer version of Proton's library for it. It can only be changed
  while the VPN is disconnected. Restart apps that were already open when the VPN connected.
- **NetShield**, **Kill Switch**, **VPN Accelerator**, **Port Forwarding** and **Moderate NAT**,
  shared with the official app.
- **What NetShield has blocked**: ads, trackers and malware for this connection, today, 7 days and
  in total, with a bar per day. If you like, also the blocked addresses, with kind, how often and
  when. The kind is Proton's: large ad networks are on its malware list too. For this list the app listens to the name lookups of your computer, so Linux asks for the
  administrator password after each start of the app. It needs a recent `systemd-resolved`; names
  that a browser looks up through its own encrypted DNS do not appear. Both are off by default.

| What NetShield has blocked | Blocked addresses |
|---|---|
| <img src="screenshots/netshield.png" alt="Ads, trackers and malware of the last 7 days with a bar per day" width="420"> | <img src="screenshots/blocked-addresses.png" alt="List of the blocked addresses with kind, how often and when" width="420"> |

### Fits into the desktop

<img src="screenshots/tray-icons.png" alt="Tray icon: green shield with check when connected, amber when connecting, red with cross when disconnected" width="540">

- **Tray icon** with a clear state at a glance, on dark and light panels.
- **Autostart**, an **application menu** entry, a **global shortcut** (Meta+Alt+V, off by
  default) and **KRunner**: type "vpn", "vpn switzerland", "vpn pause 30" or "vpn ip".
- **Keyboard**: the whole window works without a mouse (Tab, arrow keys, Enter, Space, Escape),
  and buttons and lists have names for screen readers.
- **Languages**: English, German, French and Spanish, switchable while the app runs.
- **Diagnostics**: recent log lines and a problem report without account, email, public IP
  addresses, MAC addresses, Wi-Fi names or the content and output of your commands. The
  button that copies the log leaves out the same.

## Installation

Tested on Ubuntu 26.04 with KDE Plasma 6. The install script also knows Debian, Linux Mint
and other Ubuntu relatives, Fedora and Arch Linux; it has not been tried there yet. Feedback
is welcome. Python 3.10 or newer is required.

Tested with version 5.1.2 of Proton's library (`proton-vpn-api-core`). Versions 6 and 7 have been
taken into account but not tried yet; the install script points it out if yours is that new.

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

   The script checks that the official app is there, installs missing system packages and the
   Breeze icons (asking for your password once), downloads Qt for Python (PySide6, about
   90 MB) into the folder `.venv` and adds an application menu entry. `./install.sh --dry-run`
   shows first what it would do, `--no-menu` skips the menu entry. Running it again does no harm.
3. **Start it** from the application menu or with:

   ```sh
   ./run.sh            # real connection, uses the sign-in of the official app
   ./run.sh --demo     # made-up servers, connects nothing: try the interface risk-free
   ./run.sh --hidden   # start in the system tray only (e.g. for autostart)
   ```

   Settings → App can add autostart, an application menu entry, the `apvc` command and
   KRunner. After moving or renaming this folder, start the app once from there with
   `./run.sh`: it corrects the entries that led to the old place.

<details>
<summary>Set it up by hand (without the script)</summary>

```sh
sudo apt install python3-venv     # Debian, Ubuntu, Mint only: venv comes separately there
/usr/bin/python3 -m venv --system-site-packages .venv
.venv/bin/pip install -r requirements.txt
```

`--system-site-packages` matters: the virtual environment has to see Proton's system
libraries. On X11, Qt also needs `libxcb-cursor0` (Fedora and Arch: `xcb-util-cursor`). Outside
KDE Plasma, install the Breeze icon theme as well: `breeze-icon-theme` (Arch: `breeze-icons`).
Without it, many buttons have no icon and cannot be seen.

</details>

### Update

1. Quit the app. The VPN stays connected meanwhile.
2. Run `git pull` in the program folder, or unpack the archive of the new release and
   replace the old folder with it.
3. Run `./install.sh` again and start the app with `./run.sh`.
4. After an update from version 1.0.0, connect once more. Only a new connection is protected
   from networks that set routes of their own.

Run `./install.sh` also after a system upgrade that brings a new Python version; until then
the app does not start. Earlier versions installed all of Qt: to free that space, delete the
folder `.venv` before step 3.

### Remove

1. Disconnect, and turn off autostart, the application menu entry, the `apvc` command,
   KRunner and the shortcut in Settings → App.
2. Quit the app and delete the program folder.
3. Delete the settings in `~/.config/advanced-client-for-proton-vpn/`, the history in
   `~/.local/share/advanced-client-for-proton-vpn/` and the cache in
   `~/.cache/advanced-client-for-proton-vpn/`.
4. If a desktop window used to open for the sign-in page of a hotel or train Wi-Fi: Proton's
   library has switched off NetworkManager's check for such pages. This switches it on again:

   ```bash
   busctl set-property org.freedesktop.NetworkManager /org/freedesktop/NetworkManager \
     org.freedesktop.NetworkManager ConnectivityCheckEnabled b true
   ```

The official app, your account and the packages `install.sh` added stay as they are.

## Usage

- **Quit the official app first.** Both control the same connection and Kill Switch.
- Turn other VPNs off before you connect. Beside one that takes all traffic, only the
  protocol WireGuard (UDP) reaches Proton's server.
- Settings such as Kill Switch, protocol and NetShield are shared with the official app.
  Signing out sets them back to Proton's defaults.
- With the Kill Switch on "Permanent" the sign-in is blocked too. The sign-in page has a
  button to turn it off. The same button appears if the app cannot start because the Kill
  Switch still blocks the internet after a drop.
- The Kill Switch can only be turned on while the VPN is disconnected.
- Quitting this app leaves a working VPN connection as it is. An unfinished or failed one is
  ended, unless the Kill Switch is on: then the app asks first, because the internet would
  stay blocked. With the Kill Switch on "Permanent" it asks while disconnected too.
- Signing out disconnects the VPN first. If that fails, you stay signed in.
- With the Kill Switch on, keep the app running if you change networks: Proton's block has to
  be adapted to the new network, and only a running app does that.
- If you switch networking off or on in the system while the Kill Switch is on, single packets
  can go out past the block for a fraction of a second, because NetworkManager handles the
  block and the network card one after the other.
- With the Kill Switch set to "On", its block ends when you restart the computer. "Permanent" stays.
- With every connection, Proton's library switches off NetworkManager's check for sign-in pages,
  and it stays off after disconnecting. The desktop may then no longer open the sign-in page of
  a hotel or train Wi-Fi by itself. The command under [Remove](#remove) switches the check on
  again, until the next connection.
- The app runs only once. Starting it again brings the running window to the front.
- In demo mode, the chip "Demo mode · Simulate drop" in the bottom bar simulates a dropped
  connection. Autostart, the menu entry, `apvc`, KRunner and the shortcut cannot be switched
  there, because these switches would change your real installation.

## Terminal, scripts and D-Bus

`apvc` controls the running app (Settings → App links it to `~/.local/bin/apvc`, otherwise use
`./apvc` in this folder; if the terminal does not know the command, log out of the desktop and
in again):

```sh
apvc status              # state; --short for one line (e.g. a Plasma widget), --json
apvc connect de          # also: switzerland, CH#4, profile:Torrent, list:"Close and fast"
apvc connect             # fastest server
apvc pause 30 | resume | rotate | disconnect | toggle
apvc profiles | lists | countries
apvc watch               # the state now and every change, until the app ends
apvc start               # start the app in the background
```

`connect`, `resume` and `rotate` wait until the VPN is up, at most 60 seconds, and `start`
waits until the app is ready. Exit codes: 0 done, 1 failed or refused (with the reason),
2 wrong input, 3 the app is not running. The exact name of a profile or list also works
without `profile:` or `list:`; country names and codes come first.

Underneath is the D-Bus interface `io.github.apvc.Client` at `/Client` with the methods
`Status`, `Connect`, `Disconnect`, `Toggle`, `Pause`, `Resume`, `Rotate`, `Profiles`, `Lists`,
`Countries`, `ShowWindow` and `Activate` (ShowWindow with an XDG activation token), and the
signals `StatusChanged` (JSON) and `ErrorMessage` (text). `Connect`, `Resume` and `Rotate`
return at once; `StatusChanged` tells how it went on. While `state` is `connected`, `coverage`
says for what: `full`, `diverted` (some traffic goes past the VPN) or `chosen` (Split
Tunneling, only the chosen apps). Demo mode registers as `io.github.apvc.Demo`:
`APVC_DBUS_NAME=io.github.apvc.Demo apvc status`; with this variable, `apvc start` starts the
demo.

## Privacy

The app has no telemetry and no server of its own. Proton's library could send crash reports
to Proton; this app keeps that part turned off. It talks to:

| Service | When | Why |
|---|---|---|
| Proton's API (through Proton's library) | always | sign-in, server list, connection, public IP check (in the leak test and once after each connect through the tunnel, except on Tor servers) |
| Google and Quad9 (DNS over HTTPS), then another address of Proton | only if Proton's API does not answer within 5 seconds, for example on a filtered network | Proton's library looks for another way to its API. Google and Quad9 see your IP address and that you use Proton, but no account data |
| Proton VPN servers | ping ranking, on demand, only while disconnected | latency (ICMP ping) |
| The connected Proton server | NetShield counter, only if you turn it on | blocked request counts |
| `stun.cloudflare.com`, then `stun.l.google.com` | leak test | the address WebRTC would reveal |
| `speed.cloudflare.com` | speed test, on demand | download and upload measurement |
| `browserleaks.com` | only when you click "Check in browser" | opens in your own browser |

Proton's library identifies itself to Proton's API as Proton's Linux client. This project
has no agreement with Proton, and Proton may change its API at any time.

Settings, history, speed tests and the NetShield figures stay on your computer in
`~/.config/advanced-client-for-proton-vpn/` and `~/.local/share/advanced-client-for-proton-vpn/`.
Only your user account can read these files. If you turn on the list of blocked addresses, the
app sees every name your programs look up through the system, but keeps only the last 500 blocked
ones, until you clear the list.

You enter your Proton password in this app. It hands the password to Proton's library to sign
you in, and neither stores nor logs it. The library keeps your session in the system keyring.
The app uses that session for the public IP check, and the VPN certificate with its key for the
NetShield counter.

Without an open keyring the app does not start: Proton's library would otherwise write your
sign-in unencrypted to `~/.config/Proton/`. Unlock the keyring, or install one such as KWallet
or GNOME Keyring. If old files of this kind are still there, the app offers to delete them. On a
computer without a keyring you can choose the unencrypted files yourself:
`PROTON_LOADER_OVERRIDES=keyring=json ./run.sh`.

## Development

```sh
./run.sh --demo --debug     # interface with test data, verbose log
SHOT_LANG=en QT_QPA_PLATFORM=offscreen .venv/bin/python tools/screenshot.py /tmp/shots readme
```

The second line renders the pictures in this README.

```sh
.venv/bin/python -m unittest              # all tests, takes a few minutes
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
system's icon theme, or from Breeze, at runtime and are not part of this repository. Details:
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Proton, Proton VPN, NetShield, Secure Core and Stealth are names or trademarks of Proton AG.
They are used here only to say which service this client works with. This project is not
affiliated with, endorsed by or sponsored by Proton AG.
