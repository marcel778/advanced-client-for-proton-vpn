# Changelog

## 1.0.0 – 2026-12-14

The first release of Advanced Client for Proton VPN, an unofficial desktop client for
Proton VPN on Linux, built with Qt 6 and QML for KDE Plasma. It uses the libraries, account
and settings of the official Proton VPN app and runs next to it.

### Highlights

- **Route map**: the encrypted tunnel, Secure Core entry and the unencrypted last leg to
  the website, drawn on a world map.
- **Leak test** for public IP, DNS, IPv6, kill switch and WebRTC, plus a **speed test** with
  history and live **connection details**.
- **Servers**: filters, ping ranking, profiles, your own server lists, favorites and recents.
- **Automation**: pause, automatic reconnect, regular IP change, commands on events
  (e.g. to pass a forwarded port to qBittorrent or Transmission), rules per network and
  Wi-Fi protection.
- **Protocols**: WireGuard and OpenVPN, and with Proton's beta package Stealth, Proton
  WireGuard and Smart. Custom DNS, split tunneling, NetShield, kill switch, port forwarding.
- **Desktop**: tray icon, autostart, global shortcut, KRunner, the `apvc` terminal command
  and a D-Bus API. English, German, French and Spanish.
- **Diagnostics** with a problem report that leaves out account, IP addresses, Wi-Fi names
  and paths.

### Requirements

- Linux with the official Proton VPN app installed and signed in once (tested on
  Ubuntu 26.04 with KDE Plasma 6).
- Python 3. `./install.sh` adds the missing system packages and Qt for Python (PySide6)
  on Debian, Ubuntu, Linux Mint, Fedora and Arch Linux, see the
  [installation steps](README.md#installation). So far tested on Ubuntu only.

### Known issues

- With NetworkManager 1.54, OpenVPN and the beta protocols drop a few seconds after
  connecting. The cause lies between Proton's library and NetworkManager. The app notices
  it, stops retrying and suggests another protocol. Use WireGuard there.
- Quit the official app before using this one: both control the same connection.
