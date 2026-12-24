// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

// Settings page "Automatik": IP rotation, scripts on events, port forwarding helper.
SettingsPage {
    id: page
    readonly property var app: backend.appConfig
    readonly property var scripts: app.scripts || ({})
    readonly property var st: backend.status
    readonly property int port: st.state === "connected" ? (st.forwardedPort || 0) : 0
    readonly property var events: [
        { key: "connect", title: qsTr("Verbunden"), hint: qsTr("Nach jedem Verbinden, auch nach einem Serverwechsel") },
        { key: "disconnect", title: qsTr("Getrennt"), hint: qsTr("Nachdem die Verbindung getrennt wurde") },
        { key: "drop", title: qsTr("Abgebrochen"), hint: qsTr("Wenn die Verbindung unerwartet abreißt") },
        { key: "port", title: qsTr("Port geändert"), hint: qsTr("Wenn Proton einen neuen weitergeleiteten Port vergibt") }
    ]
    // old: the command of an earlier version of the template; a click on any template may replace it
    // --noproxy, no_proxy: with http_proxy set, curl and Transmission send even what is meant for this computer to the proxy
    readonly property var presets: [
        { label: "qBittorrent",
          // the first part ends it when the port or the file is missing: behind the pipe nobody would hear of it
          command: ": \"${APVC_PORT:?}\" < \"$HOME/.config/qbittorrent-password\" && "
                 + "tr -d '\\n' < \"$HOME/.config/qbittorrent-password\" | curl -fsS --noproxy localhost --max-time 20 -b '' "
                 + "--data-urlencode username=admin --data-urlencode password@- http://localhost:8080/api/v2/auth/login "
                 + "--next -fsS --noproxy localhost --max-time 20 -b '' --data-urlencode 'json={\"listen_port\":'\"$APVC_PORT\"'}' http://localhost:8080/api/v2/app/setPreferences",
          note: qsTr("Braucht die Weboberfläche von qBittorrent auf Port 8080 und die Datei ~/.config/qbittorrent-password mit deinem Passwort dafür. Nur du darfst sie lesen können (chmod 600). Heißt dein Benutzer dort nicht admin, ändere das im Befehl.")
                + " " + qsTr("Das Passwort bekommt jedes Programm, das auf Port 8080 antwortet: Auf einem Rechner mit mehreren Benutzern sollte qBittorrent deshalb laufen, bevor du verbindest, und erst nach dem Trennen enden.") },
        { label: qsTr("qBittorrent ohne Passwort"),
          command: "curl -fsS --noproxy localhost --max-time 20 --data-urlencode 'json={\"listen_port\":'\"${APVC_PORT:?}\"'}' http://localhost:8080/api/v2/app/setPreferences",
          old: "curl -s --data-urlencode 'json={\"listen_port\":'\"$APVC_PORT\"'}' http://localhost:8080/api/v2/app/setPreferences",
          note: qsTr("Braucht die Weboberfläche von qBittorrent auf Port 8080 mit „Authentifizierung für localhost überspringen“."),
          warning: qsTr("Achtung: Mit dieser Einstellung können alle Benutzer und alle Programme dieses Rechners qBittorrent steuern und darüber auch Programme mit deinen Rechten starten. Nimm sie nur auf einem Rechner, den du allein benutzt.") },
        { label: "Transmission", command: "no_proxy=localhost transmission-remote -p \"${APVC_PORT:?}\"", old: "transmission-remote -p \"$APVC_PORT\"",
          note: qsTr("Braucht transmission-remote und den eingeschalteten Fernzugriff von Transmission.") }
    ]
    readonly property string portCommand: scripts.port || ""
    readonly property var preset: presets.find(p => p.command === portCommand || p.old === portCommand) || ({})

    // ---------- rotation ----------
    SettingRow {
        title: qsTr("IP-Adresse regelmäßig wechseln")
        hint: (page.app.rotateMinutes || 0) > 0
              ? qsTr("Alle %n Minuten zu einem anderen Server im selben Land. Kurze Unterbrechung bei jedem Wechsel.", "", page.app.rotateMinutes)
              : qsTr("Wechselt in festen Abständen zu einem anderen Server im selben Land, so bekommst du eine neue Adresse.")
    }
    Row {
        spacing: 4
        Repeater {
            model: [0, 15, 30, 60, 180]
            delegate: Choice {
                required property int modelData
                label: modelData === 0 ? qsTr("Aus") : modelData < 60 ? modelData + " min" : (modelData / 60) + " h"
                selected: (page.app.rotateMinutes || 0) === modelData
                onPicked: backend.setAppConfig("rotateMinutes", modelData)
            }
        }
        Item { width: 12; height: 1 }
        AppButton {
            kind: "secondary"; iconName: "view-refresh"; text: qsTr("Jetzt wechseln"); implicitHeight: 30
            enabled: page.st.state === "connected"
            onClicked: backend.rotateNow()
        }
    }
    Divider {}

    // ---------- scripts ----------
    Heading { text: qsTr("Befehle bei Ereignissen") }
    Note {
        text: qsTr("Läuft mit /bin/sh in deinem persönlichen Ordner, höchstens zwei Minuten und nur, solange die App läuft. Verfügbar sind $APVC_EVENT, $APVC_STATE, $APVC_SERVER, $APVC_COUNTRY, $APVC_CITY, $APVC_IP, $APVC_PORT, $APVC_PROTOCOL. Ausgaben stehen unter Diagnose. Ein Programm, das danach weiterlaufen soll, startest du so: programm >/dev/null 2>&1 &")
    }
    Repeater {
        model: page.events
        delegate: ColumnLayout {
            id: ev
            required property var modelData
            Layout.fillWidth: true
            spacing: 4
            RowLayout {
                Layout.fillWidth: true
                Text { text: ev.modelData.title; color: Theme.text; font.pixelSize: 13 }
                Text { text: ev.modelData.hint; color: Theme.textFaint; font.pixelSize: 11; elide: Text.ElideRight; Layout.fillWidth: true }
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 6
                TextBox {
                    id: cmd
                    mono: true
                    Accessible.name: ev.modelData.title
                    Layout.fillWidth: true
                    font.pixelSize: 12
                    placeholderText: ev.modelData.key === "port" ? qsTr("z. B. eine Vorlage unten") : ev.modelData.key === "drop" ? qsTr("z. B. notify-send \"VPN weg\"") : qsTr("Befehl")
                    // no binding: it would take back what is being typed when another setting changes
                    Component.onCompleted: text = page.scripts[ev.modelData.key] || ""
                    onEditingFinished: if (text !== (page.scripts[ev.modelData.key] || "")) backend.setScript(ev.modelData.key, text)
                    // a template sets the command from outside
                    Connections {
                        target: page
                        function onScriptsChanged() { if (!cmd.activeFocus) cmd.text = page.scripts[ev.modelData.key] || "" }
                    }
                    // the app can end while the cursor is still in the field
                    Connections {
                        target: Application
                        function onAboutToQuit() { cmd.editingFinished() }
                    }
                }
                AppButton {
                    kind: "ghost"; iconName: "media-playback-start"; implicitHeight: 32; leftPadding: 8; rightPadding: 8
                    enabled: cmd.text.trim() !== ""
                    ToolTip.visible: hovered; ToolTip.text: qsTr("Jetzt testweise ausführen")
                    onClicked: { backend.setScript(ev.modelData.key, cmd.text); backend.testScript(ev.modelData.key) }
                }
            }
        }
    }
    Divider {}

    // ---------- port forwarding ----------
    Heading { text: qsTr("Port Forwarding") }
    Rectangle {
        Layout.fillWidth: true
        implicitHeight: Math.max(56, portRow.implicitHeight + 18)
        radius: 10
        color: Theme.card
        border.color: Theme.cardBorder
        RowLayout {
            id: portRow
            anchors.fill: parent
            anchors.leftMargin: 14
            anchors.rightMargin: 10
            spacing: 12
            Icon { name: "network-connect"; size: 20; color: page.port ? Theme.greenText : Theme.textMuted }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 1
                Text {
                    text: page.port ? qsTr("Weitergeleiteter Port %1").arg(page.port) : qsTr("Kein weitergeleiteter Port")
                    color: Theme.text; font.pixelSize: 14
                }
                Text {
                    text: page.port ? qsTr("Trage ihn in deinem Torrent-Programm als Port für eingehende Verbindungen ein, oder lass das die Vorlage unten machen.")
                        : backend.settings.portForwarding !== true ? qsTr("Port Forwarding ist unter Verbindung ausgeschaltet.")
                        : qsTr("Verbinde mit einem P2P-Server, dann vergibt Proton einen Port.")
                    color: Theme.textMuted; font.pixelSize: 12; wrapMode: Text.WordWrap; Layout.fillWidth: true
                }
            }
            AppButton {
                visible: page.port > 0
                kind: "secondary"; iconName: "edit-copy"; text: qsTr("Kopieren"); implicitHeight: 32
                onClicked: { backend.copyText(String(page.port)); backend.showMessage(qsTr("Port %1 kopiert.").arg(page.port)) }
            }
        }
    }
    Note { text: qsTr("Vorlage für „Port geändert“:") }
    Flow {
        Layout.fillWidth: true
        spacing: 6
        Repeater {
            model: page.presets
            delegate: AppButton {
                required property var modelData
                kind: "secondary"; text: modelData.label; implicitHeight: 30
                onClicked: {
                    if (page.portCommand.trim() && !page.preset.command) {
                        backend.showMessage(qsTr("Bei „Port geändert“ steht schon ein eigener Befehl. Leere das Feld zuerst."))
                        return
                    }
                    backend.setScript("port", modelData.command)
                }
            }
        }
    }
    Note { visible: text !== ""; text: page.preset.note || "" }
    Warn { visible: text !== ""; text: page.preset.warning || "" }
    Warn {
        visible: page.preset.old === page.portCommand
        text: qsTr("Der Befehl bei „Port geändert“ stammt aus einer älteren Vorlage, die Fehler nicht immer bemerkt. Klicke die Vorlage neu an.")
    }
    Item { implicitHeight: 4 }
}
