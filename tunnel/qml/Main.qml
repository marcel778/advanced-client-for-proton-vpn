// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ApplicationWindow {
    id: win
    width: 1140
    height: 740
    minimumWidth: 900
    minimumHeight: 600
    visible: !startHidden
    title: backend.status.state === "connected" ? qsTr("Advanced Client for Proton VPN · verbunden") : "Advanced Client for Proton VPN"
    color: Theme.sea
    font.pixelSize: 13

    readonly property string phase: backend.account.phase

    onClosing: close => {
        if (trayAvailable && backend.appConfig.closeToTray) {
            close.accepted = false
            win.hide()
        } else {
            // no tray to come back from, or closing to the tray is switched off:
            // closing the window ends the app instead of leaving it running unseen
            Qt.quit()
        }
    }

    // settings and profiles need a loaded session
    onPhaseChanged: if (phase !== "ready") { settings.close(); profileDialog.close(); listDialog.close(); detailsDialog.close() }

    Shortcut { sequence: StandardKey.Quit; onActivated: Qt.quit() }
    Shortcut { sequence: "Ctrl+,"; enabled: win.phase === "ready"; onActivated: settings.open() }

    Connections {
        target: backend
        function onShowWindowRequested() { win.show(); win.raise(); win.requestActivate() }
        // WLAN warnings show as a banner in the window; the tray handles them when it is hidden
        function onMessage(kind, text) { if (kind !== "wifi") toast.show(kind, text) }
    }

    StackLayout {
        anchors.fill: parent
        currentIndex: win.phase === "ready" ? 2 : (win.phase === "login" || win.phase === "twofa") ? 1 : 0

        // starting / loading / failed
        Rectangle {
            id: waitPage
            color: Theme.sea
            readonly property bool failed: win.phase === "error"
            Column {
                anchors.centerIn: parent
                spacing: 14
                width: Math.min(parent.width - 80, 460)
                Icon {
                    name: waitPage.failed ? "dialog-warning" : "network-vpn"; size: 40
                    color: waitPage.failed ? Theme.amberText : Theme.accentText
                    anchors.horizontalCenter: parent.horizontalCenter
                }
                BusyDot { visible: !waitPage.failed; anchors.horizontalCenter: parent.horizontalCenter; dotColor: Theme.accentText }
                Text {
                    width: parent.width
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.WordWrap
                    text: waitPage.failed ? qsTr("Die App konnte nicht starten")
                        : win.phase === "loading" ? qsTr("Serverliste wird geladen …") : qsTr("Advanced Client for Proton VPN startet …")
                    color: waitPage.failed ? Theme.text : Theme.textMuted
                    font.pixelSize: waitPage.failed ? 16 : 13
                }
                Text {
                    visible: waitPage.failed
                    width: parent.width
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.WordWrap
                    text: backend.account.loadError || ""
                    color: Theme.textMuted
                }
                Row {
                    visible: waitPage.failed
                    spacing: 10
                    anchors.horizontalCenter: parent.horizontalCenter
                    AppButton { kind: "primary"; iconName: "view-refresh"; text: qsTr("Erneut versuchen"); onClicked: backend.retryStart() }
                    AppButton { kind: "ghost"; text: qsTr("Abmelden"); onClicked: backend.logout() }
                }
            }
        }

        LoginView {}

        MainView {
            onSettingsRequested: page => settings.openPage(page)
            onProfileEditRequested: profile => profileDialog.edit(profile)
            onDetailsRequested: detailsDialog.open()
        }
    }

    SettingsDialog { id: settings; objectName: "settings" }
    ProfileDialog { id: profileDialog; objectName: "profileDialog" }
    ServerListDialog { id: listDialog; objectName: "listDialog" }
    DetailsDialog { id: detailsDialog; objectName: "detailsDialog" }

    // toast messages
    Rectangle {
        id: toast
        property string kind: "info"
        property alias text: toastText.text
        function show(k, t) { kind = k; text = t; opacity = 1; hideTimer.restart() }
        // in the overlay layer and above the popups: the modal settings and
        // profile dialogs would otherwise cover every message
        parent: Overlay.overlay
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.bottom
        anchors.bottomMargin: 200
        width: Math.min(toastText.implicitWidth + 40, parent.width - 80)
        height: toastText.implicitHeight + 22
        radius: 10
        color: kind === "error" ? Theme.redButton : kind === "warning" ? Theme.amberBg : "#2d2d3a"
        border.color: kind === "error" ? "#7a3a3a" : kind === "warning" ? "#6b5220" : Theme.cardBorder
        opacity: 0
        visible: opacity > 0
        z: 1000
        Behavior on opacity { NumberAnimation { duration: 200 } }
        Text {
            id: toastText
            anchors.centerIn: parent
            textFormat: Text.PlainText     // messages can name networks and servers
            width: Math.min(implicitWidth, win.width - 120)
            wrapMode: Text.WordWrap
            color: toast.kind === "error" ? "#F7C1C1" : toast.kind === "warning" ? Theme.amberText : Theme.text
            font.pixelSize: 13
        }
        MouseArea { anchors.fill: parent; onClicked: toast.opacity = 0 }
        Timer { id: hideTimer; interval: 6000; onTriggered: toast.opacity = 0 }
    }
}
