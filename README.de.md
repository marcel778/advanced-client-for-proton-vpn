<div align="center">

# Advanced Client for Proton VPN

**Ein inoffizieller Desktop-Client für Proton VPN unter Linux, gebaut mit Qt 6 und QML für KDE Plasma.**

[![Lizenz: GPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later-blue.svg)](LICENSE)
![Plattform: Linux](https://img.shields.io/badge/platform-Linux-informational.svg)
![Desktop: KDE Plasma 6](https://img.shields.io/badge/desktop-KDE%20Plasma%206-1d99f3.svg)
![Python 3 · PySide6](https://img.shields.io/badge/Python%203-PySide6%206.12-3776ab.svg)
![Status: inoffiziell](https://img.shields.io/badge/status-unofficial-lightgrey.svg)

[English](README.md) · Deutsch

<img src="screenshots/route.gif" alt="Die Karte zeigt den verschlüsselten Tunnel über den Secure-Core-Server in Schweden zum Ausgang in Deutschland und das offene letzte Stück zur Webseite" width="860">

</div>

> [!IMPORTANT]
> Dies ist ein unabhängiges Community-Projekt. Es stammt **nicht** von der Proton AG und wird
> von ihr weder unterstützt noch empfohlen. „Proton“ und „Proton VPN“ sind Marken der
> Proton AG. Du brauchst ein eigenes Proton-VPN-Konto und die offizielle Proton-VPN-App für
> Linux, deren Bibliotheken dieser Client nutzt.

Die Screenshots zeigen die englische Oberfläche; die App gibt es auch auf Deutsch,
Französisch und Spanisch.

## Warum noch ein Client?

Die offizielle Linux-App erfüllt ihren Zweck. Dieser Client ergänzt, was Vielnutzern am
Desktop fehlt: eine Karte, die zeigt, **welchen Weg dein Verkehr wirklich nimmt**, einen
eingebauten **Leak-Test mit WebRTC**, **Pause**, **Automatik**, **Regeln pro Netzwerk**,
**eigene Serverlisten**, einen **Geschwindigkeitstest**, einen **Terminal-Befehl** und eine
**D-Bus-Schnittstelle**. Er läuft neben Protons eigener App und nutzt dasselbe Konto,
dieselben Einstellungen und dieselbe Verbindung.

## Inhalt

- [Funktionen](#funktionen)
- [Installation](#installation)
- [Benutzung](#benutzung)
- [Terminal, Skripte und D-Bus](#terminal-skripte-und-d-bus)
- [Datenschutz](#datenschutz)
- [Entwicklung](#entwicklung)
- [Lizenz und Danksagung](#lizenz-und-danksagung)

## Funktionen

### Den Weg sehen

<img src="screenshots/main-window.png" alt="Hauptfenster, verbunden über Secure Core" width="860">

- Die Karte zeichnet jede Verbindung bis zur Webseite: den **verschlüsselten Tunnel** als
  Röhre mit Schlössern, das **unverschlüsselte letzte Stück** vom Ausgangsserver zur Webseite
  gestrichelt.
- **Secure Core** läuft über den Eingangsserver (Schweiz, Island oder Schweden) ins
  Ausgangsland. Anfragen laufen hin, Antworten auf demselben Weg zurück.
- Zoomen mit Mausrad oder Touchpad, den Knöpfen in der Ecke oder Strg + / Strg − / Strg 0.
  Animationen lassen sich unter Einstellungen → App abschalten.

### Den richtigen Server finden

| Länder und Server | Profile und Serverlisten |
|---|---|
| <img src="screenshots/country-servers.png" alt="Serverliste eines Landes mit Auslastung und Merkmalen" width="420"> | <img src="screenshots/profiles.png" alt="Profile und eigene Serverlisten" width="420"> |

- **Filter** für P2P, Streaming, Tor und Secure Core. Mit aktivem Filter wählt „Schnellster“
  nur passende Server.
- **Ping-Wertung**: misst je Land die drei am wenigsten ausgelasteten Server (nur ohne
  VPN-Verbindung) und kann „Schnellster“ nach Ping plus Auslastung statt nach Protons Wertung
  wählen.
- **Profile**: Ziel, Servertyp, Secure Core und optional Protokoll, NetShield und Port
  Forwarding mit einem Klick.
- **Serverlisten**: eigene Auswahl aus Ländern und einzelnen Servern, z. B. „Nahe und
  schnell“ = DE, NL, CH, AT. Verbinden nimmt den besten Server der Liste.
- Reiter **Favoriten** und **Zuletzt**, und ein Tray-Menü mit allem davon.

### Prüfen, dass nichts durchsickert

| Leak-Test mit WebRTC | Verbindungsdetails |
|---|---|
| <img src="screenshots/leak-test.png" alt="Leak-Test: IP, DNS, IPv6, Kill Switch und WebRTC" width="420"> | <img src="screenshots/connection-details.png" alt="Live-Durchsatz, Eingangs- und Ausgangs-IP" width="420"> |

- **Leak-Test**: öffentliche IP, DNS-Anfragen, welchen DNS-Server der Tunnel nutzt, IPv6, ob
  der Kill Switch wirklich sperrt, und **WebRTC**. Für WebRTC fragt die App wie ein Browser
  einen STUN-Server nach der sichtbaren Adresse und warnt vor Browsern, die Split Tunneling am
  VPN vorbeischickt. Ein Klick öffnet eine unabhängige Prüfung im eigenen Browser.
- **Verbindungsdetails**: Live-Graph des Durchsatzes, Protokoll, Server-Port, Eingangs- und
  Ausgangs-IP, Auslastung und Dauer.
- **Geschwindigkeitstest** mit und ohne VPN, mit Verlauf.

| Geschwindigkeitstest | Verlauf |
|---|---|
| <img src="screenshots/speed-test.png" alt="Geschwindigkeitstest mit früheren Messungen" width="420"> | <img src="screenshots/history.png" alt="Verbindungszeit pro Tag und letzte Verbindungen" width="420"> |

### Von selbst laufen lassen

| Automatik | Netzwerke |
|---|---|
| <img src="screenshots/automation.png" alt="IP-Wechsel und Befehle bei Ereignissen" width="420"> | <img src="screenshots/networks.png" alt="WLAN-Schutz und Regeln pro Netzwerk" width="420"> |

- **Pause** für 5, 15 oder 60 Minuten, danach wieder mit demselben Server.
- **Automatisch neu verbinden** nach einem Abbruch, mit wachsenden Abständen, und sofort,
  wenn das Netz zurückkommt. Bricht die Verbindung immer wieder direkt nach dem Aufbau ab,
  hört die App auf, trennt und rät zu einem anderen Protokoll.
- **IP regelmäßig wechseln**: alle 15 Minuten bis 3 Stunden ein anderer Server im selben Land.
- **Befehle bei Ereignissen** (verbunden, getrennt, abgebrochen, Port geändert) mit
  Umgebungsvariablen wie `$APVC_SERVER`, `$APVC_IP` und `$APVC_PORT`. Vorlagen tragen den
  neuen weitergeleiteten Port in qBittorrent oder Transmission ein.
- **Regeln pro Netzwerk**: für ein WLAN, Kabelnetz oder Handy-Tethering verbinden, ein Profil
  oder eine Liste wählen, trennen oder nichts tun.
- **WLAN-Schutz**: warnt in offenen (oder allen unbekannten) WLANs oder verbindet dann selbst.

### Protokolle, DNS und Split Tunneling

| Protokolle | Split Tunneling |
|---|---|
| <img src="screenshots/protocols.png" alt="Protokollliste mit WireGuard, OpenVPN und den Beta-Protokollen" width="420"> | <img src="screenshots/split-tunneling.png" alt="Apps und Netze am VPN vorbei" width="420"> |

- **WireGuard (UDP)**, **OpenVPN (UDP/TCP)** und mit Protons Beta-Paket `proton-vpn-linux`
  auch **Stealth**, **Proton WireGuard (UDP/TCP)** und **Smart**. Ohne das Paket tauchen
  diese nirgends auf.

  > **Bekanntes Problem:** Mit NetworkManager 1.54 brechen OpenVPN und die Beta-Protokolle
  > wenige Sekunden nach dem Verbinden ab. Die Ursache liegt zwischen Protons Bibliothek und
  > NetworkManager, nicht in dieser App. Nimm dort WireGuard.
- **Eigene DNS-Server** (IPv4 und IPv6). NetShield filtert über Protons DNS, deshalb schließen
  sich beide aus, und die App sagt das.
- **Split Tunneling** für Apps und IP-Bereiche, ausgenommen oder ausschließlich. Nutzt Protons
  eigenen Dienst, braucht einen bezahlten Tarif und wirkt nicht bei eingeschaltetem Kill Switch.
- **NetShield**, **Kill Switch**, **VPN Accelerator**, **Port Forwarding** und **Moderate NAT**,
  gemeinsam mit Protons App.

### Passt in den Desktop

<img src="screenshots/tray-icons.png" alt="Tray-Symbol: grünes Schild mit Haken verbunden, gelb beim Verbinden, rot mit Kreuz getrennt" width="540">

- **Tray-Symbol**, das den Zustand auf einen Blick zeigt, auf dunklen und hellen Leisten.
- **Autostart**, Eintrag im **Anwendungsmenü**, ein **globales Tastenkürzel** (Meta+Alt+V,
  standardmäßig aus) und **KRunner**: „vpn“, „vpn schweiz“, „vpn pause 30“ oder „vpn ip“.
- **Sprachen**: Englisch, Deutsch, Französisch und Spanisch, umschaltbar im laufenden Betrieb.
- **Diagnose**: letzte Log-Einträge und ein Problembericht ohne Konto, E-Mail, öffentliche
  IP-Adressen, MAC-Adressen, WLAN-Namen und ohne den Inhalt deiner Befehle.

## Installation

Getestet unter Ubuntu 26.04 mit KDE Plasma 6. Das Installationsskript kennt außerdem Debian,
Linux Mint und andere Ubuntu-Abkömmlinge, Fedora und Arch Linux; dort ist es noch nicht
ausprobiert. Rückmeldungen sind willkommen.

1. **Offizielle Proton-VPN-App installieren** und dort einmal anmelden. Sie bringt die
   Bibliotheken mit, die dieser Client nutzt. Protons Anleitungen:
   [Debian und Ubuntu](https://protonvpn.com/support/linux-vpn-debian-ubuntu) ·
   [Linux Mint](https://protonvpn.com/support/linux-vpn-mint) ·
   [Fedora](https://protonvpn.com/support/official-linux-vpn-fedora) ·
   [Arch Linux](https://protonvpn.com/support/linux-vpn-arch)
2. **Diesen Client holen und einrichten:**

   ```sh
   git clone https://github.com/marcel778/advanced-client-for-proton-vpn.git
   cd advanced-client-for-proton-vpn
   ./install.sh
   ```

   Ohne `git` geht es auch mit dem Archiv des [neuesten Release](https://github.com/marcel778/advanced-client-for-proton-vpn/releases/latest):
   entpacken, im Ordner `./install.sh` aufrufen.

   Das Skript prüft, ob Protons App da ist, installiert fehlende Systempakete (fragt dafür
   einmal nach deinem Passwort), lädt Qt für Python (PySide6, etwa 300 MB) in den Ordner
   `.venv` und legt einen Eintrag im Anwendungsmenü an. `./install.sh --dry-run` zeigt
   vorher, was es tun würde, `--no-menu` lässt den Menüeintrag weg. Ein zweiter Aufruf
   schadet nicht.
3. **Starten** über das Anwendungsmenü oder:

   ```sh
   ./run.sh            # echte Verbindung, übernimmt die Anmeldung der offiziellen App
   ./run.sh --demo     # erfundene Server, verbindet nichts: Oberfläche gefahrlos ausprobieren
   ./run.sh --hidden   # nur im Systembereich starten (z. B. für den Autostart)
   ```

   Unter Einstellungen → App lassen sich Autostart, Menüeintrag, der Befehl `apvc` und
   KRunner einrichten. Diese Einträge zeigen auf `run.sh` in diesem Ordner; nach einem Umzug
   des Ordners aus- und wieder einschalten.

<details>
<summary>Von Hand einrichten (ohne Skript)</summary>

```sh
sudo apt install python3-venv     # nur Debian, Ubuntu, Mint: venv kommt dort getrennt
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -r requirements.txt
```

`--system-site-packages` ist wichtig: Die virtuelle Umgebung muss Protons
Systembibliotheken sehen. Unter X11 braucht Qt außerdem `libxcb-cursor0` (Fedora und Arch:
`xcb-util-cursor`).

</details>

## Benutzung

- **Offizielle App vorher beenden.** Beide steuern dieselbe Verbindung und denselben Kill Switch.
- Einstellungen wie Kill Switch, Protokoll und NetShield teilt der Client mit der offiziellen App.
- Beendest du diese App, bleibt die VPN-Verbindung, wie sie ist.
- Die App läuft nur einmal. Ein erneuter Start holt das laufende Fenster nach vorn.
- Im Demo-Modus simuliert der Chip „Demo-Modus · Abbruch simulieren“ unten einen Abbruch.

## Terminal, Skripte und D-Bus

`apvc` steuert die laufende App (Einstellungen → App verlinkt sie nach `~/.local/bin/apvc`,
sonst `./apvc` in diesem Ordner):

```sh
apvc status              # Zustand; --short eine Zeile (z. B. für ein Plasma-Widget), --json
apvc connect de          # auch: Schweiz, CH#4, profil:Torrent, liste:"Nahe und schnell"
apvc connect             # schnellster Server
apvc pause 30 | resume | rotate | disconnect | toggle
apvc profiles | lists | countries
apvc watch               # Zustandsänderungen fortlaufend
apvc start               # App im Hintergrund starten
```

Läuft die App nicht, endet `apvc` mit Code 3. Darunter liegt die D-Bus-Schnittstelle
`io.github.apvc.Client` auf `/Client` mit den Methoden `Status`, `Connect`, `Disconnect`,
`Toggle`, `Pause`, `Resume`, `Rotate`, `Profiles`, `Lists`, `Countries`, `ShowWindow` und
`Activate` (ShowWindow mit XDG-Aktivierungstoken) und dem
Signal `StatusChanged` (JSON). Der Demo-Modus meldet sich als `io.github.apvc.Demo`:
`APVC_DBUS_NAME=io.github.apvc.Demo apvc status`.

## Datenschutz

Die App hat keine Telemetrie und keinen eigenen Server. Sie spricht mit:

| Dienst | Wann | Wozu |
|---|---|---|
| Protons API (über Protons Bibliothek) | immer | Anmeldung, Serverliste, Verbindung, Prüfung der öffentlichen IP |
| Proton-VPN-Server | Ping-Wertung, auf Wunsch, nur ohne Verbindung | Latenz (ICMP-Ping) |
| Der verbundene Proton-Server | NetShield-Zähler, nur wenn eingeschaltet | Zahl blockierter Anfragen |
| `stun.cloudflare.com`, sonst `stun.l.google.com` | Leak-Test | die Adresse, die WebRTC verraten würde |
| `speed.cloudflare.com` | Geschwindigkeitstest, auf Wunsch | Messung von Download und Upload |
| `browserleaks.com` | nur nach Klick auf „Im Browser prüfen“ | öffnet sich im eigenen Browser |

Protons Bibliothek meldet sich bei Protons API als Protons Linux-Client. Dieses Projekt hat
keine Vereinbarung mit Proton, und Proton kann seine API jederzeit ändern.

Einstellungen, Verlauf und Messungen bleiben auf deinem Rechner, in
`~/.config/advanced-client-for-proton-vpn/` und `~/.local/share/advanced-client-for-proton-vpn/`.
Passwort und Sitzung verwalten Protons Bibliothek und der Schlüsselbund des Systems, nicht
diese App.

## Entwicklung

```sh
./run.sh --demo --debug     # Oberfläche mit Testdaten, ausführliches Log
SHOT_LANG=en QT_QPA_PLATFORM=offscreen .venv/bin/python tools/screenshot.py /tmp/shots readme
```

Die zweite Zeile erzeugt die Bilder dieses README.

```sh
.venv/bin/python -m unittest              # alle Tests, etwa eine Minute
.venv/bin/python -m unittest tests.test_reconnector
```

Die Tests in `tests/` brauchen kein VPN, kein Proton-Konto und kein Netz: Sie nutzen den
Demo-Dienst und Attrappen und lassen deine Einstellungen in Ruhe.

- **Aufbau**: `tunnel/` enthält die App (Python-Backend; `tunnel/qml/` die Oberfläche),
  `tools/` die Hilfsskripte, `tests/` die Tests.
- **Übersetzungen**: Die Ausgangstexte stehen auf Deutsch im Code (`qsTr("…")`, `tr("…")`),
  `tunnel/i18n/<sprache>.json` ordnet die Übersetzungen zu. Nach Textänderungen
  `tools/i18n_extract.py` laufen lassen, leere Einträge füllen und mit
  `tools/i18n_extract.py --check` prüfen.
- **Screenshots**: `tools/screenshot.py <ordner> [readme|features|map|new|proto|webrtc|lang|reconnect]`
  rendert die Oberfläche im Demo-Modus ohne Bildschirm. `APVC_DEMO_NO_PROTUN=1` zeigt sie wie
  ohne Protons Beta-Paket.
- **Karte**: `tools/build_map.py` erzeugt `tunnel/assets/world.json` aus world-atlas.

Beiträge sind willkommen, siehe [CONTRIBUTING.md](CONTRIBUTING.md). Sicherheitslücken bitte
wie in [SECURITY.md](SECURITY.md) beschrieben melden. Was sich in welcher Version geändert hat,
steht in [CHANGELOG.md](CHANGELOG.md) (auf Englisch).

## Lizenz und Danksagung

Copyright © 2026 marcel778 und Mitwirkende.

Dieses Programm ist freie Software: Du kannst es unter den Bedingungen der **GNU General
Public License, wie von der Free Software Foundation veröffentlicht, weitergeben und/oder
verändern, entweder gemäß Version 3 der Lizenz oder (nach deiner Wahl) jeder späteren
Version**. Es wird in der Hoffnung verbreitet, dass es nützlich ist, aber **ohne jede
Gewährleistung**, sogar ohne die implizite Gewährleistung der Marktreife oder der Eignung für
einen bestimmten Zweck. Maßgeblich ist der englische Lizenztext in [LICENSE](LICENSE).

Der Client nutzt Protons Linux-Bibliotheken, die unter der GPL 3.0 oder neuer stehen.
Kartendaten: [Natural Earth](https://www.naturalearthdata.com/) (gemeinfrei), umgewandelt von
[world-atlas](https://github.com/topojson/world-atlas) (ISC-Lizenz). Symbole kommen zur
Laufzeit aus dem Symbolthema des Systems und sind nicht Teil dieses Repositorys. Einzelheiten:
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Proton, Proton VPN, NetShield, Secure Core und Stealth sind Namen oder Marken der Proton AG.
Sie stehen hier nur, um zu sagen, mit welchem Dienst dieser Client arbeitet. Dieses Projekt
ist nicht mit der Proton AG verbunden und wird von ihr weder unterstützt noch gesponsert.
