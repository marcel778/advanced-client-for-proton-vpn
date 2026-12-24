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
            feature: sidebar.feature
            secureCore: sidebar.secureCore
            onCountryPicked: code => sidebar.connectTo(code)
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
                implicitHeight: Math.max(52, bannerRow.implicitHeight + 16)
                radius: 10
                color: Theme.amberBg
                border.color: "#6b5220"
                RowLayout {
                    id: bannerRow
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
                            color: Theme.amberText; font.pixelSize: 13; Layout.fillWidth: true
                            wrapMode: Text.Wrap; maximumLineCount: 2; elide: Text.ElideRight
                        }
                        Text {
                            text: wifiBanner.w.open ? qsTr("Jeder im Netz kann unverschlüsselten Verkehr mitlesen. Verbinde das VPN.")
                                                    : qsTr("Du bist nicht geschützt. Verbinde das VPN oder vertraue diesem Netz.")
                            color: Theme.textMuted; font.pixelSize: 11; wrapMode: Text.WordWrap; Layout.fillWidth: true
                        }
                    }
                    AppButton { kind: "ghost"; text: qsTr("Vertrauen"); implicitHeight: 32; onClicked: backend.trustCurrentNetwork() }
                    AppButton { kind: "primary"; iconName: "network-connect"; text: qsTr("Verbinden"); implicitHeight: 32; onClicked: sidebar.connectTo("") }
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
                    readonly property bool again: view.st === "error" && view.status.server !== ""
                    text: waiting ? qsTr("Jetzt erneut versuchen") : again ? qsTr("Erneut verbinden")
                        : sidebar.fastestText || qsTr("Schnell verbinden")
                    enabled: waiting || again || sidebar.canConnect
                    onClicked: waiting ? backend.retryNow()
                             : again ? backend.connectServer(view.status.server)
                             : sidebar.connectTo("")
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
                    text: sidebar.fastestText || qsTr("Schnellster Server")
                    enabled: sidebar.canConnect
                    onClicked: sidebar.connectTo("")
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
                        focus: true
                        closePolicy: Theme.closePolicy
                        onOpened: if (pauseButton.byKeyboard) pauseFirst.itemAt(0).forceActiveFocus(Qt.TabFocusReason)
                        y: -height - 6
                        padding: 6
                        background: Rectangle { radius: 10; color: Theme.window; border.color: Theme.cardBorder }
                        contentItem: Column {
                            spacing: 2
                            component Entry: AppButton {
                                width: 230
                                kind: "ghost"; implicitHeight: 34
                                Keys.onUpPressed: step(-1)
                                Keys.onDownPressed: step(1)
                            }
                            Text { text: qsTr("Trennen und danach wieder verbinden"); color: Theme.textMuted; font.pixelSize: 11; leftPadding: 8; topPadding: 4; bottomPadding: 4 }
                            Repeater {
                                id: pauseFirst
                                model: [5, 15, 60]
                                delegate: Entry {
                                    required property int modelData
                                    text: modelData < 60 ? qsTr("%n Minuten", "", modelData) : qsTr("1 Stunde")
                                    onClicked: { pauseMenu.close(); backend.pause(modelData) }
                                }
                            }
                            Entry {
                                iconName: "view-refresh"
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

            Flow {       // a second line in a narrow window
                Layout.fillWidth: true
                spacing: 8
                component Chip: Pressable {
                    id: chip
                    property string iconName
                    property alias label: chip.text
                    property bool on: false
                    implicitHeight: 30
                    implicitWidth: chipRow.implicitWidth + 20
                    opacity: 0.96
                    background: Rectangle { radius: chip.radius; color: chip.hovered ? Theme.fieldHover : Theme.field }
                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                    Row {
                        id: chipRow
                        anchors.centerIn: parent
                        spacing: 6
                        Icon { name: chip.iconName; size: 14; color: chip.on ? Theme.greenText : Theme.textMuted; anchors.verticalCenter: parent.verticalCenter }
                        Text { textFormat: Text.PlainText; text: chip.label; color: Theme.text; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter }
                    }
                }
                Chip {
                    iconName: "lock"
                    on: (view.settings.killSwitch || 0) > 0
                    label: [qsTr("Kill Switch aus"), qsTr("Kill Switch an"), qsTr("Kill Switch dauerhaft")][view.settings.killSwitch || 0]
                    onClicked: view.settingsRequested("connection")
                }
                Chip {
                    readonly property var ns: backend.netshield
                    // the free plan has none, whatever is still set from before
                    readonly property int level: backend.account.tier > 0 ? view.settings.netShield || 0 : 0
                    readonly property int blocked: (ns.ads || 0) + (ns.trackers || 0) + (ns.malware || 0)
                    iconName: "security-high"
                    on: level > 0
                    label: level > 0 && ns.available === true && view.st === "connected"
                           ? qsTr("NetShield · %1 blockiert").arg(Theme.formatCount(blocked))
                           : [qsTr("NetShield aus"), qsTr("NetShield: Malware"), qsTr("NetShield: Werbung + Tracker")][level]
                    onClicked: view.settingsRequested("netshield")
                }
                Chip {
                    readonly property var lt: backend.leakTest
                    objectName: "leakChip"
                    iconName: lt.verdict === "leak" ? "dialog-warning" : "security-medium"
                    on: lt.verdict === "ok" && !lt.running
                    label: lt.running ? qsTr("Leakage-Test läuft …")
                         : ({ leak: qsTr("Leck gefunden"), warn: qsTr("Leakage-Test: bitte prüfen"),
                              partial: qsTr("Leakage-Test unvollständig"), ok: qsTr("Kein Leck") })[lt.verdict] || qsTr("Leakage-Test")
                    // Without VPN the test shows the real address to a STUN server: the page says so before it starts.
                    onClicked: { view.settingsRequested("leak"); if (view.st === "connected" && !lt.running) backend.runLeakTest() }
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
