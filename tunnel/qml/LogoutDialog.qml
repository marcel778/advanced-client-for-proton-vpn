// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

// Asked before signing out: Proton's library deletes the VPN settings with it.
Popup {
    id: dlg
    modal: true
    focus: true
    padding: 22
    closePolicy: Popup.CloseOnEscape
    width: Math.min(parent.width - 80, 480)
    anchors.centerIn: parent

    Overlay.modal: Rectangle { color: "#99000000" }
    enter: Transition { NumberAnimation { property: "opacity"; from: 0; to: 1; duration: 150 } }
    exit: Transition { NumberAnimation { property: "opacity"; from: 1; to: 0; duration: 120 } }
    background: Rectangle { radius: 14; color: Theme.window; border.color: Theme.cardBorder }

    contentItem: ColumnLayout {
        spacing: 14

        Text { text: qsTr("Wirklich abmelden?"); color: Theme.text; font.pixelSize: 17 }
        Note {
            font.pixelSize: 13
            text: qsTr("Das trennt die VPN-Verbindung und meldet dich auch in der offiziellen Proton-App ab. Deine VPN-Einstellungen wie Protokoll, NetShield und Kill Switch gehen auf Protons Vorgaben zurück.")
        }
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            Item { Layout.fillWidth: true }
            AppButton { kind: "ghost"; text: qsTr("Abbrechen"); onClicked: dlg.close() }
            AppButton { objectName: "logoutConfirmed"; kind: "danger"; text: qsTr("Abmelden"); onClicked: { dlg.close(); backend.logout() } }
        }
    }
}
