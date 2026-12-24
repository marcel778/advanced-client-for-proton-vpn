// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

// Asked before quitting while the kill switch blocks the internet: without the
// app nothing on the screen would explain why no page loads.
Popup {
    id: dlg
    modal: true
    focus: true
    padding: 22
    closePolicy: Popup.CloseOnEscape
    width: Math.min(parent.width - 80, 480)
    anchors.centerIn: parent

    readonly property bool permanent: backend.settings.killSwitchInForce === 2
    // Meanwhile the VPN has come up, or the internet is open again: nothing is left to ask
    function closeIfSettled() { if (visible && !backend.quitLeavesBlock()) close() }
    Connections {
        target: backend
        function onStatusChanged() { dlg.closeIfSettled() }
        function onSettingsChanged() { dlg.closeIfSettled() }
    }

    Overlay.modal: Rectangle { color: "#99000000" }
    enter: Transition { NumberAnimation { property: "opacity"; from: 0; to: 1; duration: 150 } }
    exit: Transition { NumberAnimation { property: "opacity"; from: 1; to: 0; duration: 120 } }
    background: Rectangle { radius: 14; color: Theme.window; border.color: Theme.cardBorder }

    contentItem: ColumnLayout {
        spacing: 14

        Text { text: qsTr("Das Internet bleibt gesperrt"); color: Theme.text; font.pixelSize: 17 }
        Text {
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            color: Theme.textMuted
            font.pixelSize: 13
            // the settings need somebody signed in; where nobody is, the page behind has a button, see BlockedHint
            text: !dlg.permanent
                  ? qsTr("Der Kill Switch sperrt das Internet auch nach dem Beenden. Soll die App vorher trennen? Dann ist das Internet wieder frei, aber ohne VPN.")
                  : ["login", "twofa", "error"].includes(backend.account.phase)
                  ? qsTr("Der Kill Switch steht auf „Dauerhaft“ und sperrt das Internet auch nach dem Beenden. Brauchst du das Internet, brich ab und klicke auf „Kill Switch ausschalten“.")
                  : qsTr("Der Kill Switch steht auf „Dauerhaft“ und sperrt das Internet auch nach dem Beenden. Ausschalten kannst du ihn in den Einstellungen unter „Verbindung“.")
        }
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            Item { Layout.fillWidth: true }
            AppButton { kind: "ghost"; text: qsTr("Abbrechen"); onClicked: dlg.close() }
            AppButton { objectName: "quitAnyway"; text: qsTr("Trotzdem beenden"); onClicked: backend.quit(false) }
            AppButton { objectName: "quitDisconnect"; visible: !dlg.permanent; kind: "primary"; text: qsTr("Trennen und beenden"); onClicked: backend.quit(true) }
        }
    }
}
