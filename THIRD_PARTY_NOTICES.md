# Third-party notices

Advanced Client for Proton VPN is licensed under the GNU General Public License, version 3 or
(at your option) any later version (see [LICENSE](LICENSE)). It contains, uses or follows the
third-party works listed below.

## Included in this repository

### Map data: Natural Earth and world-atlas

`tunnel/assets/world.json` is derived from the 1:50m countries of
[Natural Earth](https://www.naturalearthdata.com/), which is in the public domain
("Made with Natural Earth"). The data was taken from the TopoJSON conversion in
[world-atlas](https://github.com/topojson/world-atlas), then projected, simplified and
converted to SVG paths by `tools/build_map.py`. world-atlas is published under the following
license:

```
Copyright 2013-2019 Michael Bostock

Permission to use, copy, modify, and/or distribute this software for any purpose
with or without fee is hereby granted, provided that the above copyright notice
and this permission notice appear in all copies.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY AND
FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM LOSS
OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER
TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR PERFORMANCE OF
THIS SOFTWARE.
```

Country borders on the map are simplified and do not express any position on disputed
territories.

## Used at runtime, not included

These are installed separately and loaded when the app runs. Their licenses apply to them.

| Component | License | Source |
|---|---|---|
| Proton VPN Linux libraries: `python3-proton-vpn-api-core`, `python3-proton-core`, `python3-proton-keyring-linux` and related packages | GPL-3.0-or-later, © Proton AG | installed with the official Proton VPN app |
| Proton VPN local agent (`python3-proton-vpn-local-agent`), used for the NetShield counter; its CA certificate is read from the installed package at runtime and not copied | © Proton AG, see the package | installed with the official Proton VPN app |
| Qt 6 / PySide6 (Qt for Python) | LGPL-3.0 (among others), © The Qt Company | installed with `pip` from PyPI |
| Icon theme (for example Breeze) | the theme's own license (Breeze: mainly LGPL) | your desktop environment, or the Breeze package of your distribution |
| iso-codes (localized country names) | LGPL-2.1-or-later | your distribution |

## Code modelled on other projects

- `tunnel/reconnector.py` follows the reconnect logic of
  [Proton's Linux app](https://github.com/ProtonVPN/proton-vpn-gtk-app) (GPL-3.0-or-later).
- `tunnel/apps.py` lists installed applications with the same rules as Proton's Linux app.
- `tunnel/netshield_stats.py` speaks the local agent protocol as documented by Proton's
  [go-vpn-lib](https://github.com/ProtonVPN/go-vpn-lib) (GPL-3.0-or-later).

## Trademarks

Proton, Proton VPN, NetShield, Secure Core and Stealth are names or trademarks of Proton AG.
Qt is a trademark of The Qt Company Ltd. KDE and Plasma are trademarks of KDE e.V.
Cloudflare and Google are trademarks of their owners. All are used only to name the products
this client works with. This project is not affiliated with, endorsed by or sponsored by any
of these companies.
