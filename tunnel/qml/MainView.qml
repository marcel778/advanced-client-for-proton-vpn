// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

// Sidebar on the left, map with overlays on the right.
RowLayout {
    id: view
    spacing: 0
    signal settingsRequested(string page)
    signal detailsRequested()
    signal profileEditRequested(var profile)

    readonly property var status: backend.status
    readonly property var settings: backend.settings
    readonly property string st: status.state
    readonly property bool paused: st === "disconnected" && status.pausedUntil > 0

    Sidebar {
        objectName: "sidebar"
        id: sidebar
        Layout.preferredWidth: 310
        Layout.fillHeight: true
        onSettingsRequested: view.settingsRequested("")
        onProfileEditRequested: profile => view.profileEditRequested(profile)
    }

    Item {
        Layout.fillWidth: true
        Layout.fillHeight: true

        WorldMap {
            id: map
            objectName: "worldmap"
            anchors.fill: parent
            focusCode: sidebar.openCode
            topInset: statusCard.y + statusCard.height
            bottomInset: parent.height - bottomBar.y
        }

        StatusCard {
            id: statusCard
            anchors.top: parent.top
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.margins: 14
            onDetailsRequested: view.detailsRequested()
        }

        ColumnLayout {
            id: bottomBar
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.bottom: parent.bottom
            anchors.margins: 14
            spacing: 10

            // WLAN protection: unprotected in an open or untrusted network
            Rectangle {
                id: wifiBanner
                readonly property var w: backend.wifi
                // keeps clicks, hover and the wheel from reaching the map underneath
                MouseArea { anchors.fill: parent; hoverEnabled: true; acceptedButtons: Qt.AllButtons; onWheel: wheel => wheel.accepted = true }
                visible: w.risky === true && backend.appConfig.wifiMode !== "off" && !view.paused
                         && (view.st === "disconnected" || (view.st === "error" && !(view.status.reconnectAt > 0)))
                Layout.fillWidth: true
                implicitHeight: 52
                radius: 10
                color: Theme.amberBg
                border.color: "#6b5220"
                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 14
                    anchors.rightMargin: 8
                    spacing: 10
                    Icon { name: "network-wireless"; size: 18; color: Theme.amberText }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 0
                        Text {
                            text: (wifiBanner.w.open ? qsTr("Offenes WLAN „%1“") : qsTr("Unbekanntes WLAN „%1“")).arg(wifiBanner.w.ssid)
                            textFormat: Text.PlainText     // the SSID is the network operator's choice
                            color: Theme.amberText; font.pixelSize: 13; elide: Text.ElideRight; Layout.fillWidth: true
                        }
                        Text {
                            text: wifiBanner.w.open ? qsTr("Jeder im Netz kann unverschlüsselten Verkehr mitlesen. Verbinde das VPN.")
                                                    : qsTr("Du bist nicht geschützt. Verbinde das VPN oder vertraue diesem Netz.")
                            color: Theme.textMuted; font.pixelSize: 11; elide: Text.ElideRight; Layout.fillWidth: true
                        }
                    }
                    AppButton { kind: "ghost"; text: qsTr("Vertrauen"); implicitHeight: 32; onClicked: backend.trustCurrentNetwork() }
                    AppButton { kind: "primary"; iconName: "network-connect"; text: qsTr("Verbinden"); implicitHeight: 32; onClicked: backend.quickConnect() }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                AppButton {
                    Layout.fillWidth: true
                    implicitHeight: 46
                    fontSize: 15
                    visible: (view.st === "disconnected" && !view.paused) || view.st === "error"
                    kind: "primary"
                    iconName: "network-connect"
                    readonly property bool waiting: view.st === "error" && view.status.reconnectAt > 0
                    text: waiting ? qsTr("Jetzt erneut versuchen") : view.st === "error" ? qsTr("Erneut verbinden") : qsTr("Schnell verbinden")
                    onClicked: waiting ? backend.retryNow()
                             : view.st === "error" && view.status.server ? backend.connectServer(view.status.server)
                             : backend.quickConnect()
                }
                // paused: continue now, or stay disconnected
                AppButton {
                    Layout.fillWidth: true
                    implicitHeight: 46
                    fontSize: 15
                    visible: view.paused
                    kind: "primary"
                    iconName: "media-playback-start"
                    text: qsTr("Jetzt fortsetzen")
                    onClicked: backend.resume()
                }
                AppButton {
                    implicitHeight: 46
                    fontSize: 15
                    visible: view.paused
                    kind: "secondary"
                    text: qsTr("Getrennt bleiben")
                    onClicked: backend.endPause()
                }
                AppButton {
                    Layout.fillWidth: true
                    implicitHeight: 46
                    fontSize: 15
                    visible: view.st === "connected"
                    kind: "secondary"
                    iconName: "view-refresh"
                    text: qsTr("Schnellster Server")
                    onClicked: backend.quickConnect()
                }
                AppButton {
                    id: pauseButton
                    implicitHeight: 46
                    fontSize: 15
                    visible: view.st === "connected"
                    kind: "secondary"
                    iconName: "media-playback-pause"
                    text: qsTr("Pause")
                    onClicked: pauseMenu.open()
                    // the connection ended meanwhile: the entries would do nothing useful
                    onVisibleChanged: if (!visible) pauseMenu.close()
                    Popup {
                        id: pauseMenu
                        y: -height - 6
                        padding: 6
                        background: Rectangle { radius: 10; color: Theme.window; border.color: Theme.cardBorder }
                        contentItem: Column {
                            spacing: 2
                            Text { text: qsTr("Trennen und danach wieder verbinden"); color: Theme.textMuted; font.pixelSize: 11; leftPadding: 8; topPadding: 4; bottomPadding: 4 }
                            Repeater {
                                model: [5, 15, 60]
                                delegate: AppButton {
                                    required property int modelData
                                    width: 230
                                    kind: "ghost"; implicitHeight: 34
                                    text: modelData < 60 ? qsTr("%n Minuten", "", modelData) : qsTr("1 Stunde")
                                    onClicked: { pauseMenu.close(); backend.pause(modelData) }
                                }
                            }
                            AppButton {
                                width: 230
                                kind: "ghost"; implicitHeight: 34; iconName: "view-refresh"
                                text: qsTr("Stattdessen neue IP-Adresse")
                                onClicked: { pauseMenu.close(); backend.rotateNow() }
                            }
                        }
                    }
                }
                AppButton {
                    Layout.fillWidth: true
                    implicitHeight: 46
                    fontSize: 15
                    // also after a failed connection: Proton keeps the kill switch
                    // up in that state, and disconnecting is the way to lift it
                    visible: view.st === "connected" || view.st === "connecting" || view.st === "disconnecting"
                             || view.st === "error"
                    kind: "danger"
                    busy: view.st === "disconnecting"
                    iconName: "network-disconnect"
                    text: view.st === "connecting" || (view.st === "error" && view.status.reconnectAt > 0) ? qsTr("Abbrechen")
                        : view.st === "disconnecting" ? qsTr("Trenne") : qsTr("Trennen")
                    onClicked: backend.disconnect()
                }
            }

            RowLayout {
                spacing: 8
                component Chip: Rectangle {
                    id: chip
                    property string iconName
                    property string label
                    property bool on: false
                    signal clicked()
                    implicitHeight: 30
                    implicitWidth: chipRow.implicitWidth + 20
                    radius: Theme.radius
                    color: chipArea.containsMouse ? Theme.fieldHover : Theme.field
                    opacity: 0.96
                    Row {
                        id: chipRow
                        anchors.centerIn: parent
                        spacing: 6
                        Icon { name: chip.iconName; size: 14; color: chip.on ? Theme.greenText : Theme.textMuted; anchors.verticalCenter: parent.verticalCenter }
                        Text { text: chip.label; color: Theme.text; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter }
                    }
                    MouseArea { id: chipArea; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: chip.clicked() }
                }
                Chip {
                    iconName: "lock"
                    on: (view.settings.killSwitch || 0) > 0
                    label: [qsTr("Kill Switch aus"), qsTr("Kill Switch an"), qsTr("Kill Switch dauerhaft")][view.settings.killSwitch || 0]
                    onClicked: view.settingsRequested("connection")
                }
                Chip {
                    readonly property var ns: backend.netshield
                    readonly property int blocked: (ns.ads || 0) + (ns.trackers || 0) + (ns.malware || 0)
                    iconName: "security-high"
                    on: (view.settings.netShield || 0) > 0
                    label: (view.settings.netShield || 0) > 0 && ns.available === true && view.st === "connected"
                           ? qsTr("NetShield · %1 blockiert").arg(Theme.formatCount(blocked))
                           : [qsTr("NetShield aus"), qsTr("NetShield: Malware"), qsTr("NetShield: Werbung + Tracker")][view.settings.netShield || 0]
                    onClicked: view.settingsRequested("netshield")
                }
                Chip {
                    readonly property var lt: backend.leakTest
                    readonly property bool leak: (lt.checks || []).some(c => c.result === "fail")
                    iconName: leak ? "dialog-warning" : "security-medium"
                    on: (lt.checks || []).length > 0 && !leak
                    label: lt.running ? qsTr("Leakage-Test läuft …") : (lt.checks || []).length === 0 ? qsTr("Leakage-Test") : leak ? qsTr("Leck gefunden") : qsTr("Kein Leck")
                    onClicked: { view.settingsRequested("leak"); if (!lt.running) backend.runLeakTest() }
                }
                Chip {
                    visible: backend.account.demo === true
                    iconName: "help-about"
                    label: view.st === "connected" ? qsTr("Demo-Modus · Abbruch simulieren") : qsTr("Demo-Modus")
                    onClicked: if (view.st === "connected") backend.simulateDrop()
                }
            }
        }
    }
}
