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
    readonly property var presets: [
        { label: "qBittorrent", command: "curl -s --data-urlencode 'json={\"listen_port\":'\"$APVC_PORT\"'}' http://localhost:8080/api/v2/app/setPreferences",
          note: qsTr("Braucht die Weboberfläche von qBittorrent auf Port 8080 mit „Authentifizierung für localhost überspringen“.") },
        { label: "Transmission", command: "transmission-remote -p \"$APVC_PORT\"",
          note: qsTr("Braucht transmission-remote und den eingeschalteten Fernzugriff von Transmission.") }
    ]
    property int presetIndex: -1   // the note follows a language switch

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
        text: qsTr("Läuft mit /bin/sh in deinem Home-Ordner, höchstens zwei Minuten. Verfügbar sind $APVC_EVENT, $APVC_STATE, $APVC_SERVER, $APVC_COUNTRY, $APVC_CITY, $APVC_IP, $APVC_PORT, $APVC_PROTOCOL. Ausgaben stehen unter Diagnose.")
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
                    Layout.fillWidth: true
                    font.pixelSize: 12
                    placeholderText: ev.modelData.key === "port" ? qsTr("z. B. eine Vorlage unten") : ev.modelData.key === "drop" ? qsTr("z. B. notify-send \"VPN weg\"") : qsTr("Befehl")
                    text: page.scripts[ev.modelData.key] || ""
                    onEditingFinished: if (text !== (page.scripts[ev.modelData.key] || "")) backend.setScript(ev.modelData.key, text)
                    // a template sets the command from outside
                    Connections {
                        target: page
                        function onScriptsChanged() { if (!cmd.activeFocus) cmd.text = page.scripts[ev.modelData.key] || "" }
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
        implicitHeight: 56
        radius: 10
        color: Theme.card
        border.color: Theme.cardBorder
        RowLayout {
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
    RowLayout {
        Layout.fillWidth: true
        spacing: 6
        Text { text: qsTr("Vorlage für „Port geändert“:"); color: Theme.textMuted; font.pixelSize: 12 }
        Repeater {
            model: page.presets
            delegate: AppButton {
                required property var modelData
                required property int index
                kind: "secondary"; text: modelData.label; implicitHeight: 30
                onClicked: { backend.setScript("port", modelData.command); page.presetIndex = index }
            }
        }
    }
    Note { visible: page.presetIndex >= 0; text: visible ? page.presets[page.presetIndex].note : "" }
    Item { implicitHeight: 4 }
}
