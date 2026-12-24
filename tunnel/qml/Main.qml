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
    // normal, maximised or full screen: what the window goes back to when it was minimised
    property int shape: Window.Windowed
    onVisibilityChanged: {
        if ([Window.Windowed, Window.Maximized, Window.FullScreen].includes(win.visibility)) shape = win.visibility
    }

    onClosing: close => {
        if (trayAvailable && backend.appConfig.closeToTray) {
            close.accepted = false
            win.hide()
        } else {
            // no tray to come back from, or closing to the tray is switched off:
            // closing the window ends the app instead of leaving it running unseen
            close.accepted = false
            backend.requestQuit()
        }
    }

    // settings and profiles need a loaded session
    onPhaseChanged: if (phase !== "ready") { closeSettings(); profileDialog.close(); listDialog.close(); detailsDialog.close() }

    onActiveChanged: if (active) backend.refreshSettings()

    Shortcut { sequences: [StandardKey.Quit]; onActivated: backend.requestQuit() }
    Shortcut { sequence: "Ctrl+,"; enabled: win.phase === "ready"; onActivated: win.openSettings("") }

    Connections {
        target: backend
        function onQuitQuestion() { quitDialog.open() }
        function onShowWindowRequested() {
            // not show(): that takes a maximised window back to its normal size
            if (win.visibility === Window.Minimized) win.visibility = win.shape
            else win.visible = true
            win.raise()
            win.requestActivate()
        }
        // WLAN warnings show as a banner in the main view; the tray handles them when the window is not in front
        function onMessage(kind, text) {
            if (kind !== "wifi") toast.show(kind, text)
            else if (win.phase !== "ready") toast.show("warning", text)
        }
    }

    StackLayout {
        anchors.fill: parent
        currentIndex: win.phase === "ready" ? 2 : (win.phase === "login" || win.phase === "twofa") ? 1 : 0
        // Loads the tooltip that all buttons share. Later the first one to appear would load it, and
        // if a signal from Python made it appear, the app would freeze: Qt's loader waits for the
        // translator, which is Python, and Python for the loader.
        readonly property QtObject sharedTip: ToolTip.toolTip

        // starting / loading / signing out / failed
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
                        : win.phase === "loading" ? qsTr("Serverliste wird geladen …")
                        : win.phase === "leaving" ? qsTr("Abmelden …") : qsTr("Advanced Client for Proton VPN startet …")
                    color: waitPage.failed ? Theme.text : Theme.textMuted
                    font.pixelSize: waitPage.failed ? 16 : 13
                }
                Text {
                    textFormat: Text.PlainText
                    visible: waitPage.failed && !(hint.visible && backend.account.blocked)     // it would blame the network
                    width: parent.width
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.WordWrap
                    text: backend.account.loadError || ""
                    color: Theme.textMuted
                }
                BlockedHint {
                    id: hint
                    visible: waitPage.failed && needed
                    width: parent.width
                }
                Row {
                    visible: waitPage.failed
                    spacing: 10
                    anchors.horizontalCenter: parent.horizontalCenter
                    AppButton { kind: "primary"; iconName: "view-refresh"; text: qsTr("Erneut versuchen"); onClicked: backend.retryStart() }
                    AppButton { kind: "ghost"; text: qsTr("Abmelden"); onClicked: logoutDialog.open() }
                    AppButton { kind: "ghost"; iconName: "edit-copy"; text: qsTr("Problembericht kopieren"); onClicked: backend.copyReport() }
                }
            }
        }

        // Only the page that is shown takes the keyboard: Qt lets a hidden field keep it,
        // so text typed in the main window would go into the sign-in form. A question in front
        // of the page keeps the keyboard, too; the form takes it once that is answered.
        LoginView { enabled: (win.phase === "login" || win.phase === "twofa") && !plainSignInDialog.visible && !quitDialog.visible }

        MainView {
            enabled: win.phase === "ready"
            onSettingsRequested: page => win.openSettings(page)
            onProfileEditRequested: profile => profileDialog.edit(profile)
            onDetailsRequested: detailsDialog.open()
        }
    }

    // The largest part of the window, and seldom used: built when it is opened for the first time.
    property SettingsDialog settings: null
    Component {
        id: settingsParts
        SettingsDialog { objectName: "settings"; onLogoutRequested: logoutDialog.open() }
    }
    function needSettings() { if (!settings) settings = settingsParts.createObject(win.contentItem) }
    function openSettings(page) { needSettings(); settings.openPage(page) }
    function closeSettings() { if (settings) settings.close() }
    ProfileDialog { id: profileDialog; objectName: "profileDialog" }
    ServerListDialog { id: listDialog; objectName: "listDialog" }
    DetailsDialog { id: detailsDialog; objectName: "detailsDialog" }
    QuitDialog { id: quitDialog; objectName: "quitDialog" }
    LogoutDialog { id: logoutDialog; objectName: "logoutDialog" }
    PlainSignInDialog { id: plainSignInDialog; objectName: "plainSignInDialog" }

    // Lies above the popups, so it sees a press before they do. Qt tells of a double click
    // only after the second press.
    Item {
        parent: Overlay.overlay.parent
        anchors.fill: parent
        z: Overlay.overlay.z + 1
        PointHandler {
            property point spot
            property real until: 0
            onActiveChanged: {
                const hints = Application.styleHints, at = point.scenePosition
                if (active) {
                    Theme.secondPress = Date.now() < until
                        && Math.max(Math.abs(at.x - spot.x), Math.abs(at.y - spot.y)) <= hints.mouseDoubleClickDistance
                    spot = at
                } else {       // a third press is a new click
                    until = Theme.secondPress ? 0 : Date.now() + hints.mouseDoubleClickInterval
                    Theme.secondPress = false
                }
            }
        }
    }

    // toast messages
    Rectangle {
        id: toast
        property string kind: "info"
        property alias text: toastText.text
        property var shown: []
        property real since: 0
        readonly property var weight: ({ error: 2, warning: 1 })
        // One click can have several answers, each from another part of the app. What comes
        // within a second stands together, in the colour of the most serious one.
        function show(k, t) {
            const now = Date.now(), together = hideTimer.running && now - since < 1000
            if (!together) since = now
            if (!together || (weight[k] || 0) > (weight[kind] || 0)) kind = k
            shown = together ? shown.filter(x => x !== t).slice(-2).concat(t) : [t]
            text = shown.join("\n")
            opacity = 1
            hideTimer.restart()
        }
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
        Accessible.role: Accessible.AlertMessage
        Accessible.name: text
        Text {
            id: toastText
            anchors.centerIn: parent
            textFormat: Text.PlainText     // messages can name networks and servers
            width: Math.min(implicitWidth, win.width - 120)
            wrapMode: Text.Wrap            // a file path can be one long word
            color: toast.kind === "error" ? "#F7C1C1" : toast.kind === "warning" ? Theme.amberText : Theme.text
            font.pixelSize: 13
        }
        MouseArea { anchors.fill: parent; onClicked: { toast.opacity = 0; hideTimer.stop() } }
        Timer { id: hideTimer; interval: 6000; onTriggered: toast.opacity = 0 }
    }
}
