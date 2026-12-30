# Changelog

## 1.4.0 – 2026-12-30

- **The warning about traffic past the VPN stayed away** while a network card with a special character
  in its name was up, such as a WireGuard tunnel or a bridge called "büro". The window then said
  "Protected" even if the network led traffic past the VPN. After a dropped connection it could also
  be wrong about whether the internet is blocked. Routing and Kill Switch themselves were not
  affected, nor were computers whose network cards have plain names, as Linux gives them.
- **The problem report** can now be made even if the name of a network card is not valid text.

## 1.3.0 – 2026-12-25

There is no version 1.2.0.

- **What NetShield has blocked** is now kept: ads, trackers and malware for today, 7 days and in
  total, with a bar per day. It needs "Count blocked requests" to be on.
- **The blocked addresses** can be listed, with kind, how often and when. This is off by default: the app
  listens to the name lookups of your computer for it, so Linux asks for the administrator password
  after each start of the app. The list stays on your computer and can be cleared at any time.
- **Long settings pages** now show that they go on: the scroll bar stays visible, and the lower edge
  fades out.

## 1.1.0 – 2026-12-24

Version 1.0.0 could protect you less than it showed. Please [update](#after-the-update).

### Safety: what could go wrong in 1.0.0

- **Foreign networks** could send part of your traffic past the VPN and the Kill Switch with
  routes of their own (known as "TunnelVision"). Tunnel and Kill Switch now have routing tables
  that come first; devices with a private address, such as printers, stay reachable, those with
  only a public one do not. If traffic goes past all the same, the window, the tray and `apvc`
  say "Not fully protected".
- **The Kill Switch could stop blocking**: after three quick drops in a row, when networking was
  turned off and on with WireGuard, when a setting was changed during a change of servers, when
  its block was ended in the desktop's network menu, or when the app was restarted after a drop.
  Now it stays or comes back.
- **"Protected" without a VPN**: after a restart of NetworkManager, for example during a system
  update, the window could show a VPN that was gone. The app now checks every two seconds. With
  Stealth, Smart and Proton WireGuard it said "Protected" before the VPN server had answered.
- **NetShield, Port Forwarding and Moderate NAT** could stay on until the next connection when
  you turned them off while connected; a forwarded port then stayed open.
- **Changing servers** with the Kill Switch off let traffic out without the VPN for about a
  tenth of a second, also when the IP address changed regularly. The app now blocks it
  meanwhile.
- **Secure Core and Tor servers** that were gone after a drop or a pause were replaced by
  ordinary ones without a hint. Now only a server of the same kind takes over.
- **Split Tunneling** missed some apps, which then ran without the VPN under "Only these".
  Excluding an app started through Python, Java or Wine excluded others of that kind, too, and
  open apps kept their old way after a change.
- **The leak test** said "No leak" even if it could not measure everything. It now says so, and
  also finds diverted routes, a second VPN that comes first, other DNS servers set in the system
  and a public IPv6 address that WebRTC can reveal.
- **Wi-Fi protection** trusted an open network with the name of a trusted one and took "Enhanced
  Open" for protected. A network's name could also contain a link or make the app load an image.
- **Your data**: with a locked or missing keyring, a new sign-in was stored unencrypted in your
  home folder. A copied log could contain your real address, a problem report most of it, the
  forwarded port and the output of your commands. Other users of the computer could read your
  commands for events while they ran. Proton's crash reporting could be active; now it stays off
  here.

### What behaves differently

- **Kill Switch**: you can only turn it on while disconnected. With it on, changing from another
  protocol to WireGuard needs a disconnect first, the internet stays blocked when the app gives
  up on a connection, and quitting asks first if the internet would stay blocked. If you
  disconnect the VPN outside the app, "On" does not block, as before; the app now tells you.
- **Sign-in**: the app does not start while the keyring is locked or missing, and says so. The
  [README](README.md#privacy) shows the way without a keyring. Signing out asks first and
  disconnects the VPN; if that fails, you stay signed in.
- **Split Tunneling** can only be changed while disconnected. "IP addresses and networks" is
  gone: Proton's service never used them. With "Only these" the window says "Only chosen apps
  protected".
- **Filters** such as "Secure Core" also apply to the big connect buttons and the map.
- **Reconnecting**: after the third failed attempt, every second one goes to another server of
  the same kind in the same country. Connections that the app starts by itself are retried, too.
- **Network rules and pause**: rules with a profile or server list also apply while the VPN is
  on. If you delete the profile or list, the rule stays and connects to the fastest server. A
  pause goes on after a restart of the app.
- **"New IP"** is the address that websites see. The app asks Proton once after each connect,
  except on Tor servers.
- **`apvc`**: `connect`, `resume` and `rotate` wait for the VPN and exit with 1 if it fails.
  `status --json` has the new fields `phase`, `coverage`, `diverted` and `ipFromServer`.
- **Commands for events**: when a command ends after two minutes or because you quit, the
  programs it has started now end, too. The README shows how to leave one running.
- **Custom DNS** needs an IPv4 address. The app marks servers that the VPN cannot reach.

### Other fixes

- **Connection**: your last click counts, also "Disconnect" in the middle of a change of server.
  The app notices sooner that the network is back, does not give up because of a poor network
  and says when Proton has ended your session. It no longer freezes next to Proton's own app,
  and quitting while connecting no longer leaves the internet blocked with the Kill Switch off.
  Settings changed in Proton's own app are not overwritten any more. After WireGuard, the other
  protocols reach its server from a new network, too. Setting the clock keeps the time connected.
- **Automation**: a new network is noticed in about half a second, "Connect on startup" waits
  for the network, and notifications also appear while the window is minimized or covered. A
  command for an event is kept when the app ends while you are typing it.
- **Sign-in**: clear messages for rare errors, too many wrong codes and security keys. A
  permanent Kill Switch can be turned off on the sign-in page.
- **Window**: it works with the keyboard alone and has names for screen readers. Double clicks
  no longer cancel what they have started, and long texts are shown in full.
- **Measurements**: no more false alarms of the leak test with OpenVPN, Tor servers and blocked
  IPv6; its DNS checks also work with older versions of systemd, as in Ubuntu 24.04. A second
  ping test no longer freezes the window.
- **Desktop**: the global shortcut now works in KDE Plasma. Autostart and menu entry survive a
  moved folder once you have started the app from there. `install.sh` repairs broken
  installations, adds the Breeze icons and downloads about 90 MB instead of 300 MB.
- **Processor and memory**: an open window kept a quarter of a processor core busy or more. The
  map now moves in fewer steps, and only while you use the window. The app needs about 100 MB
  less: it no longer loads a C compiler that comes with Proton's library, builds the settings
  only when you open them, and gives memory back when its window is closed.
- **Version number**: it is now shown in the settings, at the bottom left.
- **Stability**: rare crashes while connecting and growing memory use are fixed, and damaged
  settings and history files are kept instead of overwritten. Manipulated data from servers can no
  longer load an image, control the terminal through `apvc` or fill the memory in a speed test.

### Known issues

- With NetworkManager 1.54, OpenVPN, Proton WireGuard and Smart may drop a few seconds after
  connecting; they have not been tried again with current versions of Proton's packages. Stealth
  ran there for more than 27 hours without a drop. If a protocol keeps dropping, use WireGuard.
  After an outage with OpenVPN, websites may not open any more; the app then says what helps.
- If you turn networking off or on in the system, single packets can get past the Kill Switch.
- Quit the official Proton app before using this one: both control the same connection. Turn
  other VPNs off, too: beside one that takes all traffic, only WireGuard (UDP) connects.

### After the update

1. Quit the app, get the new version, run `./install.sh` and start the app with `./run.sh`.
2. Disconnect and connect again: a connection made with 1.0.0 lacks the new protection.
3. In open Wi-Fi networks, set your trust and rules such as "Disconnect VPN" once more.
4. Remove apps started through Python, Java or Wine, and Snap packages with several programs
   such as LibreOffice, from the Split Tunneling list and add them again.
5. If you use a template for qBittorrent or Transmission, click it again. The new one for
   qBittorrent signs in with your password; the app says which file it needs.
6. If the app finds an old unencrypted sign-in, you can delete it there: this app does not need
   it.
7. If you have posted a log or problem report from 1.0.0, check it for your address.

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
