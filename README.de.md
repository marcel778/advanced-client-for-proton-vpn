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
eingebauten **Leakage-Test mit WebRTC**, **Pause**, **Automatik**, **Regeln pro Netzwerk**,
**eigene Serverlisten**, einen **Geschwindigkeitstest**, einen **Terminal-Befehl** und eine
**D-Bus-Schnittstelle**. Er läuft neben der offiziellen App und nutzt dasselbe Konto,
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

- **Filter** für P2P, Streaming, Tor und Secure Core. Mit aktivem Filter wählen „Schnellster
  Server“, die Karte und die Länderliste nur passende Server. Das Menü im Systembereich, das
  globale Tastenkürzel, KRunner und `apvc` kennen den Filter nicht.
- **Ping-Wertung**: misst je Land die drei am wenigsten ausgelasteten Server (nur ohne
  VPN-Verbindung) und kann „Schnellster Server“ nach Ping plus Auslastung statt nach Protons
  Wertung wählen. Die Werte gelten einen Tag lang und nur in dem Netz, in dem du gemessen hast.
  Bei Filtern, Profilen und Secure Core gilt immer Protons Wertung.
- **Profile**: Ziel, Servertyp, Secure Core und optional Protokoll, NetShield und Port
  Forwarding mit einem Klick.
- **Serverlisten**: eigene Auswahl aus Ländern und einzelnen Servern, z. B. „Nahe und
  schnell“ = DE, NL, CH, AT. Verbinden nimmt den besten Server der Liste.
- Reiter **Favoriten** und **Zuletzt**, und ein Menü im Systembereich mit allem davon.

### Prüfen, dass nichts durchsickert

| Leakage-Test mit WebRTC | Verbindungsdetails |
|---|---|
| <img src="screenshots/leak-test.png" alt="Leakage-Test: IP, DNS, IPv6, Kill Switch und WebRTC" width="420"> | <img src="screenshots/connection-details.png" alt="Live-Durchsatz, Eingangs- und Ausgangs-IP" width="420"> |

- **Leakage-Test**: öffentliche IP, DNS-Anfragen, welchen DNS-Server der Tunnel nutzt, IPv6,
  Umleitungen, die Adressbereiche am Tunnel vorbeiführen, ob der Kill Switch wirklich sperrt, auch
  neben einem zweiten VPN, und **WebRTC**. Für WebRTC fragt die App wie ein Browser einen
  STUN-Server nach der sichtbaren Adresse und warnt vor Browsern, die Split Tunneling am VPN
  vorbeischickt. Ein Klick öffnet eine unabhängige Prüfung im eigenen Browser. „Kein Leck“ steht nur
  da, wenn alles gemessen werden konnte, und das Ergebnis verschwindet, sobald sich Verbindung,
  Netz, Kill Switch oder Split Tunneling ändern.
- **Schutz vor Umleitungen**: Ein fremdes WLAN kann Geräten eigene Wege für einen Teil des
  Internets vorgeben (als „TunnelVision“ bekannt) und ihn so am VPN vorbeiführen. Tunnel und
  Kill Switch bekommen deshalb eigene Routing-Tabellen, die Vorrang haben. Nur Geräte mit
  privater Adresse wie Drucker oder Router bleiben direkt erreichbar. Läuft trotzdem etwas
  vorbei, stehen im Fenster, im Systembereich und bei `apvc` binnen Sekunden „Nicht vollständig
  geschützt“ und ein Rat. Die eigenen Tabellen greifen in Protons Bibliothek ein; ist sie anders
  aufgebaut als erwartet, lässt die App sie in Ruhe, und es bleibt bei der Warnung.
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

- **Pause** für 5, 15 oder 60 Minuten, danach wieder mit demselben Server, auch nach einem Neustart
  der App. Gibt es einen Secure-Core- oder Tor-Server dann nicht mehr, ersetzt ihn nur einer
  derselben Art im selben Land. Fehlt der, bleibt das VPN aus, und die App sagt es dir.
- **Automatisch wiederverbinden** nach einem Abbruch, mit wachsenden Abständen, und sofort, wenn
  das Netz zurückkommt. Nach dem dritten Fehlversuch geht jeder zweite Versuch an einen anderen
  Server derselben Art im selben Land. Bricht die Verbindung immer wieder direkt nach dem Aufbau
  ab, obwohl das Netz da ist, hört die App auf, trennt und rät zu einem anderen Protokoll. Mit
  eingeschaltetem Kill Switch trennt sie nicht: Das Internet bleibt gesperrt, bis du selbst
  trennst. Verbindungen, die die App von selbst startet, versucht sie genauso weiter.
- **IP-Adresse regelmäßig wechseln**: alle 15 Minuten bis 3 Stunden ein anderer Server im selben
  Land, wenn möglich keiner der letzten 20. Wie bei jedem anderen Serverwechsel läuft dabei nichts
  am VPN vorbei, auch ohne Kill Switch.
- **Befehle bei Ereignissen** (verbunden, getrennt, abgebrochen, Port geändert) mit
  Umgebungsvariablen wie `$APVC_SERVER`, `$APVC_IP` und `$APVC_PORT`. Vorlagen tragen den
  neuen weitergeleiteten Port in qBittorrent oder Transmission ein. Ein Befehl endet nach zwei
  Minuten oder mit der App, samt allem, was er gestartet hat. Ein Programm, das weiterlaufen
  soll, startest du mit `programm >/dev/null 2>&1 &`.
- **Regeln pro Netzwerk**: für ein WLAN, Kabelnetz oder Handy-Tethering verbinden, ein Profil
  oder eine Liste wählen, trennen oder nichts tun. „Trennen“ und „Nichts tun“ für ein bestimmtes
  WLAN gelten in einem offenen Netz dieses Namens nur, wenn du die Regel dort angelegt hast.
  Bei Kabel steht der Name meist für den Anschluss deines Rechners, nicht für das Netz: Die
  Regel gilt dann an jeder Netzwerkdose, auch im Hotel oder Büro. Kommst du während einer Pause
  in ein Netz mit Regel, beendet „Trennen“ die Pause, und ein Profil oder eine Liste bestimmt,
  womit sich das VPN danach verbindet.
- **WLAN-Schutz**: warnt in offenen (oder allen unbekannten) WLANs oder verbindet dann selbst.
  „Offen“ ist jedes Netz ohne Passwort, auch mit „Enhanced Open“. Kam eine Anmeldeseite
  dazwischen und du hast getrennt, sieht die App nach etwa zwei Minuten noch einmal nach.

### Protokolle, DNS und Split Tunneling

| Protokolle | Split Tunneling |
|---|---|
| <img src="screenshots/protocols.png" alt="Protokollliste mit WireGuard, OpenVPN und den Beta-Protokollen" width="420"> | <img src="screenshots/split-tunneling.png" alt="Apps am VPN vorbei" width="420"> |

- **WireGuard (UDP)**, **OpenVPN (UDP/TCP)** und mit Protons Beta-Paket `proton-vpn-linux`
  auch **Stealth**, **Proton WireGuard (UDP/TCP)** und **Smart**. Ohne das Paket tauchen
  diese nirgends auf. Neuere Versionen von Protons Bibliothek bringen sie selbst mit.

  > **Bekanntes Problem:** Mit NetworkManager 1.54 können OpenVPN, Proton WireGuard und Smart
  > wenige Sekunden nach dem Verbinden abbrechen; mit den aktuellen Versionen von Protons
  > Paketen sind sie noch nicht wieder ausprobiert. Stealth lief dort über 27 Stunden ohne
  > Abbruch. Bricht ein Protokoll immer wieder ab, nimm WireGuard. Nach einem Ausfall mit
  > OpenVPN öffnen sich womöglich keine Webseiten mehr; die App sagt dann, was hilft.
- **Eigene DNS-Server**, mindestens einer davon mit IPv4-Adresse. Server im Heimnetz, etwa ein
  Pi-hole, sind durch das VPN nicht erreichbar, und die App sagt das. NetShield filtert über
  Protons DNS, deshalb schließen sich beide aus.
- **Split Tunneling** für Apps, ausgenommen oder ausschließlich. Nutzt Protons eigenen Dienst,
  braucht einen bezahlten Tarif und wirkt nicht bei eingeschaltetem Kill Switch und nicht mit
  OpenVPN; Stealth, Smart und Proton WireGuard brauchen dafür eine neuere Version von Protons
  Bibliothek. Ändern lässt es sich nur bei getrenntem VPN. Starte Apps neu, die beim Verbinden
  schon offen waren.
- **NetShield**, **Kill Switch**, **VPN Accelerator**, **Port Forwarding** und **Moderate NAT**,
  gemeinsam mit der offiziellen App.
- **Was NetShield blockiert hat**: Werbung, Tracker und Malware für diese Verbindung, heute,
  7 Tage und insgesamt, mit einem Balken je Tag. Auf Wunsch auch die blockierten Adressen, mit
  Art, Häufigkeit und Uhrzeit. Die Art bestimmt Proton: Auch große Werbenetze stehen dort auf der
  Malware-Liste. Für diese Liste liest die App die Namensanfragen deines Rechners mit, deshalb
  fragt Linux nach jedem Start der App nach dem Administratorpasswort. Es braucht ein neueres
  `systemd-resolved`; was ein Browser über eigenes verschlüsseltes DNS nachschlägt, fehlt.
  Beides ist ab Werk aus.

| Was NetShield blockiert hat | Blockierte Adressen |
|---|---|
| <img src="screenshots/netshield.png" alt="Werbung, Tracker und Malware der letzten 7 Tage mit einem Balken je Tag" width="420"> | <img src="screenshots/blocked-addresses.png" alt="Liste der blockierten Adressen mit Art, Häufigkeit und Uhrzeit" width="420"> |

### Passt in den Desktop

<img src="screenshots/tray-icons.png" alt="Symbol im Systembereich: grünes Schild mit Haken verbunden, gelb beim Verbinden, rot mit Kreuz getrennt" width="540">

- **Symbol im Systembereich**, das den Zustand auf einen Blick zeigt, auf dunklen und hellen
  Leisten.
- **Autostart**, Eintrag im **Anwendungsmenü**, ein **globales Tastenkürzel** (Meta+Alt+V,
  standardmäßig aus) und **KRunner**: „vpn“, „vpn schweiz“, „vpn pause 30“ oder „vpn ip“.
- **Tastatur**: Das ganze Fenster lässt sich ohne Maus bedienen (Tab, Pfeiltasten, Enter,
  Leertaste, Escape), Knöpfe und Listen haben Namen für Bildschirmleser.
- **Sprachen**: Englisch, Deutsch, Französisch und Spanisch, umschaltbar im laufenden Betrieb.
- **Diagnose**: letzte Einträge des Protokolls und ein Problembericht ohne Konto, E-Mail,
  öffentliche IP-Adressen, MAC-Adressen, WLAN-Namen und ohne Inhalt und Ausgaben deiner Befehle.
  Der Knopf zum Kopieren des Protokolls lässt dasselbe weg.

## Installation

Getestet unter Ubuntu 26.04 mit KDE Plasma 6. Das Installationsskript kennt außerdem Debian,
Linux Mint und andere Ubuntu-Abkömmlinge, Fedora und Arch Linux; dort ist es noch nicht
ausprobiert. Rückmeldungen sind willkommen. Nötig ist Python 3.10 oder neuer.

Getestet mit Version 5.1.2 von Protons Bibliothek (`proton-vpn-api-core`). Die Versionen 6 und 7
sind berücksichtigt, aber noch nicht ausprobiert; ist deine so neu, weist das Installationsskript
darauf hin.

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

   Das Skript prüft, ob die offizielle App da ist, installiert fehlende Systempakete und die
   Breeze-Symbole (fragt dafür einmal nach deinem Passwort), lädt Qt für Python (PySide6,
   etwa 90 MB) in den Ordner `.venv` und legt einen Eintrag im Anwendungsmenü an.
   `./install.sh --dry-run` zeigt vorher, was es tun würde, `--no-menu` lässt den Menüeintrag
   weg. Ein zweiter Aufruf schadet nicht.
3. **Starten** über das Anwendungsmenü oder:

   ```sh
   ./run.sh            # echte Verbindung, übernimmt die Anmeldung der offiziellen App
   ./run.sh --demo     # erfundene Server, verbindet nichts: Oberfläche gefahrlos ausprobieren
   ./run.sh --hidden   # nur im Systembereich starten (z. B. für den Autostart)
   ```

   Unter Einstellungen → App lassen sich Autostart, Menüeintrag, der Befehl `apvc` und
   KRunner einrichten. Hast du den Ordner verschoben oder umbenannt, starte die App dort
   einmal mit `./run.sh`: Sie berichtigt die Einträge, die noch an den alten Ort führen.

<details>
<summary>Von Hand einrichten (ohne Skript)</summary>

```sh
sudo apt install python3-venv     # nur Debian, Ubuntu, Mint: venv kommt dort getrennt
/usr/bin/python3 -m venv --system-site-packages .venv
.venv/bin/pip install -r requirements.txt
```

`--system-site-packages` ist wichtig: Die virtuelle Umgebung muss Protons
Systembibliotheken sehen. Unter X11 braucht Qt außerdem `libxcb-cursor0` (Fedora und Arch:
`xcb-util-cursor`). Außerhalb von KDE Plasma installiere auch das Symbolthema Breeze:
`breeze-icon-theme` (Arch: `breeze-icons`). Ohne Breeze fehlt vielen Knöpfen das Symbol, und du
siehst sie nicht.

</details>

### Aktualisieren

1. App beenden. Das VPN bleibt währenddessen verbunden.
2. Im Programmordner `git pull` aufrufen, oder das Archiv der neuen Version entpacken und den
   alten Ordner durch den neuen ersetzen.
3. `./install.sh` noch einmal aufrufen und die App mit `./run.sh` starten.
4. Nach einer Aktualisierung von Version 1.0.0 einmal neu verbinden. Erst eine neue Verbindung
   ist vor Netzen geschützt, die eigene Wege vorgeben.

`./install.sh` ist auch nach einem System-Upgrade nötig, das eine neue Python-Version
mitbringt; bis dahin startet die App nicht. Frühere Versionen haben ganz Qt installiert:
Lösche vor Schritt 3 den Ordner `.venv`, um diesen Platz freizugeben.

### Entfernen

1. VPN trennen und unter Einstellungen → App Autostart, Menüeintrag, den Befehl `apvc`,
   KRunner und das Tastenkürzel ausschalten.
2. App beenden und den Programmordner löschen.
3. Die Einstellungen in `~/.config/advanced-client-for-proton-vpn/`, den Verlauf in
   `~/.local/share/advanced-client-for-proton-vpn/` und den Zwischenspeicher in
   `~/.cache/advanced-client-for-proton-vpn/` löschen.
4. Falls sich früher ein Fenster für die Anmeldeseite im Hotel- oder Bahn-WLAN geöffnet hat:
   Protons Bibliothek hat die Suche des NetworkManagers nach solchen Seiten ausgeschaltet. So
   schaltest du sie wieder ein:

   ```bash
   busctl set-property org.freedesktop.NetworkManager /org/freedesktop/NetworkManager \
     org.freedesktop.NetworkManager ConnectivityCheckEnabled b true
   ```

Die offizielle App, dein Konto und die Pakete, die `install.sh` ergänzt hat, bleiben, wie sie sind.

## Benutzung

- **Offizielle App vorher beenden.** Beide steuern dieselbe Verbindung und denselben Kill Switch.
- Andere VPNs vor dem Verbinden ausschalten. Neben einem, das den ganzen Verkehr übernimmt,
  erreicht nur das Protokoll WireGuard (UDP) Protons Server.
- Einstellungen wie Kill Switch, Protokoll und NetShield teilt der Client mit der offiziellen App.
  Beim Abmelden gehen sie auf Protons Vorgaben zurück.
- Steht der Kill Switch auf „Dauerhaft“, sperrt er auch die Anmeldung. Auf der Anmeldeseite
  gibt es einen Knopf, der ihn ausschaltet. Derselbe Knopf erscheint, wenn die App nicht
  starten kann, weil der Kill Switch nach einem Abbruch das Internet noch sperrt.
- Der Kill Switch lässt sich nur einschalten, solange das VPN getrennt ist.
- Beendest du diese App, bleibt eine bestehende VPN-Verbindung, wie sie ist. Eine unfertige
  oder abgebrochene wird beendet, außer bei eingeschaltetem Kill Switch: Dann fragt die App
  vorher, weil das Internet gesperrt bliebe. Steht der Kill Switch auf „Dauerhaft“, fragt sie
  auch, wenn du nicht verbunden bist.
- Abmelden trennt zuerst das VPN. Klappt das nicht, bleibst du angemeldet.
- Lass die App bei eingeschaltetem Kill Switch laufen, wenn du das Netz wechselst: Protons
  Sperre muss an das neue Netz angepasst werden, und das macht nur die laufende App.
- Schaltest du bei eingeschaltetem Kill Switch das Netzwerk im System aus oder ein, können für
  den Bruchteil einer Sekunde einzelne Pakete an der Sperre vorbei nach außen gehen, weil der
  NetworkManager die Sperre und die Netzwerkkarte nacheinander schaltet.
- Steht der Kill Switch auf „An“, endet seine Sperre mit einem Neustart des Rechners. „Dauerhaft“ bleibt.
- Protons Bibliothek schaltet bei jeder Verbindung die Suche des NetworkManagers nach
  Anmeldeseiten aus, und sie bleibt auch nach dem Trennen aus. Der Desktop öffnet dann
  womöglich die Anmeldeseite im Hotel- oder Bahn-WLAN nicht mehr von selbst. Der Befehl unter
  [Entfernen](#entfernen) schaltet sie wieder ein, bis zur nächsten Verbindung.
- Die App läuft nur einmal. Ein erneuter Start holt das laufende Fenster nach vorn.
- Im Demo-Modus simuliert der Chip „Demo-Modus · Abbruch simulieren“ unten einen Abbruch.
  Autostart, Menüeintrag, `apvc`, KRunner und Tastenkürzel lassen sich dort nicht umschalten,
  weil diese Schalter deine echte Installation ändern würden.

## Terminal, Skripte und D-Bus

`apvc` steuert die laufende App (Einstellungen → App verlinkt sie nach `~/.local/bin/apvc`,
sonst `./apvc` in diesem Ordner; kennt das Terminal den Befehl nicht, melde dich einmal ab
und wieder an):

```sh
apvc status              # Zustand; --short eine Zeile (z. B. für ein Plasma-Widget), --json
apvc connect de          # auch: Schweiz, CH#4, profil:Torrent, liste:"Nahe und schnell"
apvc connect             # schnellster Server
apvc pause 30 | resume | rotate | disconnect | toggle
apvc profiles | lists | countries
apvc watch               # Zustand und jede Änderung, bis die App endet
apvc start               # App im Hintergrund starten
```

`connect`, `resume` und `rotate` warten, bis das VPN steht, höchstens 60 Sekunden, und
`start` wartet, bis die App bereit ist. Rückgabewerte: 0 geklappt, 1 fehlgeschlagen oder
abgelehnt (mit dem Grund), 2 falsche Eingabe, 3 App läuft nicht. Der genaue Name eines Profils
oder einer Liste geht auch ohne `profil:` oder `liste:`; Ländernamen und Kürzel haben Vorrang.

Darunter liegt die D-Bus-Schnittstelle `io.github.apvc.Client` auf `/Client` mit den Methoden
`Status`, `Connect`, `Disconnect`, `Toggle`, `Pause`, `Resume`, `Rotate`, `Profiles`, `Lists`,
`Countries`, `ShowWindow` und `Activate` (ShowWindow mit XDG-Aktivierungstoken) und den
Signalen `StatusChanged` (JSON) und `ErrorMessage` (Text). `Connect`, `Resume` und `Rotate`
kehren sofort zurück; wie es weitergeht, sagt `StatusChanged`. Steht `state` auf `connected`,
sagt `coverage`, wofür das gilt: `full`, `diverted` (ein Teil läuft am VPN vorbei) oder
`chosen` (Split Tunneling, nur die gewählten Apps). Der Demo-Modus meldet sich als
`io.github.apvc.Demo`: `APVC_DBUS_NAME=io.github.apvc.Demo apvc status`; mit dieser Variable
startet `apvc start` die Demo.

## Datenschutz

Die App hat keine Telemetrie und keinen eigenen Server. Protons Bibliothek könnte Fehlerberichte
an Proton schicken; diese App lässt den Teil ausgeschaltet. Sie spricht mit:

| Dienst | Wann | Wozu |
|---|---|---|
| Protons API (über Protons Bibliothek) | immer | Anmeldung, Serverliste, Verbindung, Prüfung der öffentlichen IP (im Leakage-Test und einmal nach jedem Verbinden durch den Tunnel, außer auf Tor-Servern) |
| Google und Quad9 (DNS über HTTPS), danach eine andere Adresse von Proton | nur wenn Protons API nicht binnen 5 Sekunden antwortet, etwa in einem gefilterten Netz | Protons Bibliothek sucht einen anderen Weg zu ihrer API. Google und Quad9 sehen deine IP-Adresse und dass du Proton nutzt, aber keine Kontodaten |
| Proton-VPN-Server | Ping-Wertung, auf Wunsch, nur ohne Verbindung | Latenz (ICMP-Ping) |
| Der verbundene Proton-Server | NetShield-Zähler, nur wenn eingeschaltet | Zahl blockierter Anfragen |
| `stun.cloudflare.com`, sonst `stun.l.google.com` | Leakage-Test | die Adresse, die WebRTC verraten würde |
| `speed.cloudflare.com` | Geschwindigkeitstest, auf Wunsch | Messung von Download und Upload |
| `browserleaks.com` | nur nach Klick auf „Im Browser prüfen“ | öffnet sich im eigenen Browser |

Protons Bibliothek meldet sich bei Protons API als Protons Linux-Client. Dieses Projekt hat
keine Vereinbarung mit Proton, und Proton kann seine API jederzeit ändern.

Einstellungen, Verlauf, Messungen und NetShield-Zahlen bleiben auf deinem Rechner, in
`~/.config/advanced-client-for-proton-vpn/` und `~/.local/share/advanced-client-for-proton-vpn/`.
Lesen kann diese Dateien nur dein Benutzerkonto. Schaltest du die Liste blockierter Adressen ein,
sieht die App jeden Namen, den deine Programme über das System nachschlagen, behält aber nur die
letzten 500 blockierten, bis du die Liste löschst.

Dein Proton-Passwort gibst du in dieser App ein. Sie übergibt es zum Anmelden an Protons
Bibliothek und speichert und protokolliert es nicht. Die Bibliothek bewahrt deine Sitzung im
Schlüsselbund des Systems auf. Die App nutzt diese Sitzung für die Prüfung der öffentlichen IP
und das VPN-Zertifikat samt Schlüssel für den NetShield-Zähler.

Ohne offenen Schlüsselbund startet die App nicht: Protons Bibliothek würde deine Anmeldung sonst
unverschlüsselt in `~/.config/Proton/` ablegen. Entsperre den Schlüsselbund oder installiere
einen, etwa KWallet oder GNOME Keyring. Liegen dort noch alte Dateien dieser Art, bietet die App
an, sie zu löschen. Auf einem Rechner ohne Schlüsselbund kannst du dich selbst für die
unverschlüsselten Dateien entscheiden: `PROTON_LOADER_OVERRIDES=keyring=json ./run.sh`.

## Entwicklung

```sh
./run.sh --demo --debug     # Oberfläche mit Testdaten, ausführliches Log
SHOT_LANG=en QT_QPA_PLATFORM=offscreen .venv/bin/python tools/screenshot.py /tmp/shots readme
```

Die zweite Zeile erzeugt die Bilder dieses README.

```sh
.venv/bin/python -m unittest              # alle Tests, dauert ein paar Minuten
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
Laufzeit aus dem Symbolthema des Systems oder aus Breeze und sind nicht Teil dieses
Repositorys. Einzelheiten:
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Proton, Proton VPN, NetShield, Secure Core und Stealth sind Namen oder Marken der Proton AG.
Sie stehen hier nur, um zu sagen, mit welchem Dienst dieser Client arbeitet. Dieses Projekt
ist nicht mit der Proton AG verbunden und wird von ihr weder unterstützt noch gesponsert.
