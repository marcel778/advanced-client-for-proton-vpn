// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import QtQuick.Shapes

// Settings page "Geschwindigkeit": speed test through the tunnel (or without it), with history.
SettingsPage {
    id: page
    readonly property var sp: backend.speedTest
    readonly property bool running: sp.running === true
    readonly property var results: sp.results || []
    readonly property var lastVpn: results.find(r => r.vpn)
    readonly property var lastPlain: results.find(r => !r.vpn)
    readonly property real gaugeMax: Math.max(100, ...results.map(r => r.down)) * 1.15
    readonly property real shown: running ? (sp.current || 0) : (sp.down || 0)

    function mbit(v) { return v >= 100 ? String(Math.round(v)) : Number(v).toLocaleString(Qt.locale(Qt.uiLanguage), "f", 1) }

    Note {
        text: backend.status.state === "connected"
              ? qsTr("Misst Ping, Download und Upload durch den Tunnel über %1. Dauert etwa 20 Sekunden und lädt je nach Leitung einige hundert MB.").arg(backend.status.server)
              : qsTr("Du bist nicht verbunden: der Test misst deine Leitung ohne VPN. So kannst du später vergleichen, was der Tunnel kostet.")
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: 22

        // gauge
        Item {
            id: gauge
            Layout.preferredWidth: 200
            Layout.preferredHeight: 150
            readonly property real frac: Math.min(1, page.shown / page.gaugeMax)
            Shape {
                anchors.fill: parent
                preferredRendererType: Shape.CurveRenderer
                ShapePath {
                    strokeColor: Theme.field; strokeWidth: 12; fillColor: "transparent"; capStyle: ShapePath.RoundCap
                    PathAngleArc { centerX: 100; centerY: 100; radiusX: 84; radiusY: 84; startAngle: 150; sweepAngle: 240 }
                }
                ShapePath {
                    strokeColor: page.sp.phase === "upload" ? Theme.green : Theme.accent
                    strokeWidth: 12; fillColor: "transparent"; capStyle: ShapePath.RoundCap
                    PathAngleArc { centerX: 100; centerY: 100; radiusX: 84; radiusY: 84; startAngle: 150; sweepAngle: Math.max(0.5, 240 * gauge.frac) }
                }
            }
            Column {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 66
                spacing: 0
                Text {
                    anchors.horizontalCenter: parent.horizontalCenter
                    text: page.shown > 0 ? page.mbit(page.shown) : "–"
                    color: Theme.text; font.pixelSize: 30
                }
                Text {
                    anchors.horizontalCenter: parent.horizontalCenter
                    text: "Mbit/s " + (page.running ? ({ ping: qsTr("Ping …"), download: qsTr("Download"), upload: qsTr("Upload") })[page.sp.phase] || "" : page.sp.down ? qsTr("Download") : "")
                    color: Theme.textMuted; font.pixelSize: 11
                }
            }
        }

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 10
            RowLayout {
                spacing: 10
                Layout.fillWidth: true
                Tile { Layout.preferredWidth: 1; label: qsTr("Ping, ms"); value: page.sp.ping ? Math.round(page.sp.ping) : "–" }
                Tile { Layout.preferredWidth: 1; label: qsTr("Down, Mbit/s"); value: page.sp.down ? page.mbit(page.sp.down) : "–" }
                Tile { Layout.preferredWidth: 1; label: qsTr("Up, Mbit/s"); value: page.sp.up ? page.mbit(page.sp.up) : "–" }
            }
            RowLayout {
                spacing: 10
                AppButton {
                    kind: page.running ? "secondary" : "primary"
                    iconName: page.running ? "media-playback-stop" : "speedometer"
                    text: page.running ? qsTr("Abbrechen") : page.results.length ? qsTr("Erneut messen") : qsTr("Test starten")
                    implicitHeight: 36
                    enabled: page.running || ["connected", "disconnected"].indexOf(backend.status.state) >= 0
                    onClicked: page.running ? backend.cancelSpeedTest() : backend.runSpeedTest()
                }
            }
            Note {
                visible: !page.running && page.lastVpn !== undefined && page.lastPlain !== undefined && page.lastPlain.down > 0
                text: visible ? qsTr("Mit VPN zuletzt %1 % der Download-Geschwindigkeit ohne VPN.")
                                .arg(Math.round(100 * page.lastVpn.down / page.lastPlain.down)) : ""
            }
            Text { visible: (page.sp.error || "") !== ""; text: page.sp.error || ""; color: Theme.redText; font.pixelSize: 12; wrapMode: Text.WordWrap; Layout.fillWidth: true }
        }
    }

    Divider {}
    Heading { text: qsTr("Bisherige Messungen") }
    Note { visible: page.results.length === 0; text: qsTr("Noch keine. Die Ergebnisse bleiben auf diesem Rechner.") }
    Repeater {
        model: page.results
        delegate: Rectangle {
            id: rrow
            required property var modelData
            Layout.fillWidth: true
            implicitHeight: 36
            radius: 7
            color: Theme.field
            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 10
                anchors.rightMargin: 12
                spacing: 10
                CodeBadge { visible: rrow.modelData.vpn; code: rrow.modelData.country || "" }
                Icon { visible: !rrow.modelData.vpn; name: "network-wired"; size: 16; color: Theme.textFaint }
                Text {
                    text: rrow.modelData.vpn ? rrow.modelData.server : qsTr("Ohne VPN")
                    color: rrow.modelData.vpn ? Theme.text : Theme.textMuted; font.pixelSize: 13
                    Layout.preferredWidth: 90; elide: Text.ElideRight
                }
                Text {
                    text: new Date(rrow.modelData.time).toLocaleString(Qt.locale(Qt.uiLanguage), qsTr("ddd d. MMM, HH:mm"))
                    color: Theme.textMuted; font.pixelSize: 12; Layout.fillWidth: true; elide: Text.ElideRight
                }
                Text { text: "↓ " + page.mbit(rrow.modelData.down); color: Theme.text; font.pixelSize: 12; Layout.preferredWidth: 60; horizontalAlignment: Text.AlignRight }
                Text { text: "↑ " + page.mbit(rrow.modelData.up); color: Theme.text; font.pixelSize: 12; Layout.preferredWidth: 52; horizontalAlignment: Text.AlignRight }
                Text { text: Math.round(rrow.modelData.ping) + " ms"; color: Theme.textMuted; font.pixelSize: 12; Layout.preferredWidth: 46; horizontalAlignment: Text.AlignRight }
            }
        }
    }
    Note {
        text: qsTr("Gemessen wird gegen speed.cloudflare.com. Proton sieht dabei nichts, Cloudflare sieht die Adresse, von der du testest.")
        font.pixelSize: 11
        color: Theme.textFaint
    }
}
