// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

// Details of the current connection with a live throughput graph.
Popup {
    id: dlg
    modal: true
    focus: true
    padding: 22
    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
    width: Math.min(parent.width - 80, 600)
    anchors.centerIn: parent

    readonly property var st: backend.status
    readonly property var traffic: backend.traffic
    readonly property var samples: backend.trafficHistory
    property var details: ({})
    property real now: Date.now()
    readonly property real peak: Math.max(0, ...samples.map(s => Math.max(s[0], s[1])))
    // a round top value for the scale: 100 KB/s, 200 KB/s, 500 KB/s, 1 MB/s ...
    readonly property real scaleMax: {
        for (const unit of [1024, 1048576])
            for (const m of [100, 200, 500, 1, 2, 5, 10, 20, 50, 100, 200, 500].slice(unit === 1024 ? 0 : 3)) {
                const v = unit * m
                if (v >= peak * 1.1) return v
            }
        return peak * 1.1
    }

    onOpened: details = backend.connectionDetails()
    Connections {
        target: backend
        enabled: dlg.visible
        function onStatusChanged() {
            if (backend.status.state !== "connected") dlg.close()
            else dlg.details = backend.connectionDetails()
        }
        function onTrafficChanged() { graph.requestPaint() }
    }
    Timer { interval: 1000; repeat: true; running: dlg.visible; triggeredOnStart: true; onTriggered: dlg.now = Date.now() }

    Overlay.modal: Rectangle { color: "#99000000" }
    enter: Transition { NumberAnimation { property: "opacity"; from: 0; to: 1; duration: 150 } }
    exit: Transition { NumberAnimation { property: "opacity"; from: 1; to: 0; duration: 120 } }
    background: Rectangle { radius: 14; color: Theme.window; border.color: Theme.cardBorder }

    component Fact: ColumnLayout {
        id: fact
        property string label
        property string value
        property bool copyable: false
        spacing: 1
        Layout.fillWidth: true
        Layout.preferredWidth: 1
        Text { text: fact.label; color: Theme.textMuted; font.pixelSize: 11 }
        Row {
            spacing: 5
            Text { text: fact.value || "–"; color: Theme.text; font.pixelSize: 13; font.features: { "tnum": 1 } }
            Icon {
                visible: fact.copyable && fact.value !== ""
                name: "edit-copy"; size: 13
                color: factCopy.containsMouse ? Theme.text : Theme.textFaint
                anchors.verticalCenter: parent.verticalCenter
                MouseArea {
                    id: factCopy
                    anchors.fill: parent; anchors.margins: -4
                    hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                    onClicked: { backend.copyText(fact.value); backend.showMessage(qsTr("%1 kopiert.").arg(fact.label)) }
                }
            }
        }
    }

    contentItem: ColumnLayout {
        spacing: 14

        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            CodeBadge { code: dlg.st.countryCode || ""; active: true }
            Text {
                text: [dlg.st.countryName, dlg.st.city, dlg.st.server].filter(x => x).join(" · ")
                color: Theme.text; font.pixelSize: 17; elide: Text.ElideRight; Layout.fillWidth: true
            }
            AppButton { kind: "ghost"; iconName: "window-close"; implicitHeight: 30; leftPadding: 6; rightPadding: 6; onClicked: dlg.close() }
        }

        GridLayout {
            Layout.fillWidth: true
            columns: 4
            columnSpacing: 16
            rowSpacing: 12
            Fact { label: qsTr("Protokoll"); value: dlg.st.protocol || "" }
            Fact { label: qsTr("Server-Port"); value: dlg.details.ports || "" }
            Fact { label: qsTr("Eintritts-IP"); value: dlg.details.entryIp || ""; copyable: true }
            Fact { label: qsTr("Austritts-IP"); value: dlg.st.ip || ""; copyable: true }
            Fact { label: qsTr("Verbunden seit"); value: dlg.st.since ? Theme.formatDuration(dlg.now - dlg.st.since) : "" }
            Fact { label: qsTr("Auslastung"); value: dlg.st.load >= 0 ? dlg.st.load + " %" : "" }
            Fact { label: qsTr("Eintritt über"); value: dlg.st.entryCode ? "Secure Core " + dlg.st.entryCode : qsTr("direkt") }
            Fact { label: qsTr("Weitergeleiteter Port"); value: dlg.st.forwardedPort ? String(dlg.st.forwardedPort) : ""; copyable: true }
        }

        Divider {}

        RowLayout {
            Layout.fillWidth: true
            spacing: 16
            Row {
                spacing: 6
                Rectangle { width: 10; height: 10; radius: 2; color: Theme.accent; anchors.verticalCenter: parent.verticalCenter }
                Text { text: qsTr("Download %1").arg(Theme.formatRate(dlg.traffic.rx || 0)); color: Theme.text; font.pixelSize: 12; font.features: { "tnum": 1 } }
            }
            Row {
                spacing: 6
                Rectangle { width: 10; height: 10; radius: 2; color: Theme.green; anchors.verticalCenter: parent.verticalCenter }
                Text { text: qsTr("Upload %1").arg(Theme.formatRate(dlg.traffic.tx || 0)); color: Theme.text; font.pixelSize: 12; font.features: { "tnum": 1 } }
            }
            Item { Layout.fillWidth: true }
            Text {
                text: qsTr("Spitze %1").arg(Theme.formatRate(dlg.peak))
                color: Theme.textMuted; font.pixelSize: 11
            }
        }

        Rectangle {
            Layout.fillWidth: true
            implicitHeight: 170
            radius: 8
            color: "#16161d"
            border.color: Theme.cardBorder

            Text { x: 8; y: 6; text: Theme.formatRate(dlg.scaleMax); color: Theme.textFaint; font.pixelSize: 10 }
            Text { x: 8; anchors.bottom: parent.bottom; anchors.bottomMargin: 4; text: qsTr("vor 90 s"); color: Theme.textFaint; font.pixelSize: 10 }
            Text { anchors.right: parent.right; anchors.rightMargin: 8; anchors.bottom: parent.bottom; anchors.bottomMargin: 4; text: qsTr("jetzt"); color: Theme.textFaint; font.pixelSize: 10 }

            Canvas {
                id: graph
                anchors.fill: parent
                anchors.topMargin: 22
                anchors.bottomMargin: 20
                anchors.leftMargin: 8
                anchors.rightMargin: 8
                onWidthChanged: requestPaint()
                onPaint: {
                    const ctx = getContext("2d")
                    ctx.reset()
                    const w = width, h = height, n = 90
                    ctx.strokeStyle = "#2a2a36"
                    ctx.lineWidth = 1
                    for (let i = 0; i <= 4; i++) {
                        const y = Math.round(h * i / 4) + 0.5
                        ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke()
                    }
                    const data = dlg.samples
                    if (data.length < 2) return
                    const step = w / (n - 1)
                    const x0 = w - (data.length - 1) * step
                    function line(index, stroke, fill) {
                        ctx.beginPath()
                        for (let i = 0; i < data.length; i++) {
                            const x = x0 + i * step
                            const y = h - h * Math.min(1, data[i][index] / dlg.scaleMax)
                            if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y)
                        }
                        ctx.strokeStyle = stroke
                        ctx.lineWidth = 2
                        ctx.lineJoin = "round"
                        ctx.stroke()
                        ctx.lineTo(w, h); ctx.lineTo(x0, h); ctx.closePath()
                        ctx.fillStyle = fill
                        ctx.fill()
                    }
                    line(0, "#6d64d8", "rgba(109,100,216,0.18)")
                    line(1, "#5DCAA5", "rgba(93,202,165,0.14)")
                }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            Text {
                text: qsTr("Empfangen %1 · Gesendet %2").arg(Theme.formatBytes(dlg.traffic.rxTotal || 0)).arg(Theme.formatBytes(dlg.traffic.txTotal || 0))
                color: Theme.textMuted; font.pixelSize: 12; Layout.fillWidth: true
            }
            AppButton {
                kind: "secondary"; iconName: "speedometer"; text: qsTr("Geschwindigkeit testen"); implicitHeight: 32
                onClicked: { dlg.close(); settings.openPage("speed"); backend.runSpeedTest() }
            }
        }
    }
}
