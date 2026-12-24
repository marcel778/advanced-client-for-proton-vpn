// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

// Offers to delete sign-ins that Proton's library wrote to plain text files while
// there was no keyring. Closed without an answer, it comes back at the next start.
Popup {
    id: dlg
    modal: true
    focus: true
    padding: 22
    closePolicy: Popup.CloseOnEscape
    width: Math.min(parent.width - 80, 480)
    anchors.centerIn: parent

    readonly property bool wanted: backend.account.plainSignIn
    onWantedChanged: wanted ? open() : close()

    Overlay.modal: Rectangle { color: "#99000000" }
    enter: Transition { NumberAnimation { property: "opacity"; from: 0; to: 1; duration: 150 } }
    exit: Transition { NumberAnimation { property: "opacity"; from: 1; to: 0; duration: 120 } }
    background: Rectangle { radius: 14; color: Theme.window; border.color: Theme.cardBorder }

    contentItem: ColumnLayout {
        spacing: 14

        Text { text: qsTr("Unverschlüsselte Anmeldung gefunden"); color: Theme.text; font.pixelSize: 17 }
        Text {
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            color: Theme.textMuted
            font.pixelSize: 13
            text: qsTr("In deinem persönlichen Ordner liegt noch eine Proton-Anmeldung als lesbare Datei. Sie stammt aus einer Zeit, als der Schlüsselbund gesperrt war oder fehlte. Diese App braucht sie nicht mehr. Nutzt die offizielle Proton-App hier keinen Schlüsselbund, musst du dich dort danach neu anmelden.")
        }
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            Item { Layout.fillWidth: true }
            AppButton { objectName: "keepPlainSignIn"; kind: "ghost"; text: qsTr("Behalten"); onClicked: backend.keepPlainSignIn() }
            AppButton { objectName: "deletePlainSignIn"; kind: "primary"; text: qsTr("Löschen"); onClicked: backend.deletePlainSignIn() }
        }
    }
}
