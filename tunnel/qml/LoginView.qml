// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

// Sign-in with a Proton account, then the 2FA code if the account uses one.
Rectangle {
    id: login
    color: Theme.sea
    readonly property var account: backend.account
    readonly property bool twofa: account.phase === "twofa"

    component Field: TextField {
        id: f
        Layout.fillWidth: true
        color: Theme.text
        placeholderTextColor: Theme.textFaint
        font.pixelSize: 14
        leftPadding: 12
        background: Rectangle {
            implicitHeight: 42
            radius: Theme.radius
            color: Theme.field
            border.color: f.activeFocus ? Theme.accent : "transparent"
        }
    }

    Rectangle {
        anchors.centerIn: parent
        width: 380
        height: form.implicitHeight + 56
        radius: 14
        color: Theme.card
        border.color: Theme.cardBorder

        ColumnLayout {
            id: form
            anchors.fill: parent
            anchors.margins: 28
            spacing: 12

            Icon { name: "network-vpn"; size: 34; color: Theme.accentText; Layout.alignment: Qt.AlignHCenter }
            Text {
                text: login.twofa ? qsTr("Bestätigungscode") : qsTr("Anmelden")
                color: Theme.text; font.pixelSize: 20
                Layout.alignment: Qt.AlignHCenter
            }
            Text {
                text: login.twofa ? qsTr("Gib den Code aus deiner Authenticator-App ein.") : qsTr("Mit deinem Proton-Konto")
                color: Theme.textMuted; font.pixelSize: 13
                Layout.alignment: Qt.AlignHCenter
                Layout.bottomMargin: 6
            }

            Field {
                id: user
                visible: !login.twofa
                placeholderText: qsTr("Benutzername oder E-Mail")
                focus: !login.twofa
                onAccepted: pass.forceActiveFocus()
                onTextEdited: backend.account.loginError && backend.cancelLogin()
            }
            Field {
                id: pass
                visible: !login.twofa
                placeholderText: qsTr("Passwort")
                echoMode: TextInput.Password
                onAccepted: submit()
            }
            Field {
                id: code
                visible: login.twofa
                placeholderText: "123456"
                inputMethodHints: Qt.ImhDigitsOnly
                maximumLength: 8
                font.pixelSize: 20
                font.letterSpacing: 4
                horizontalAlignment: Text.AlignHCenter
                onAccepted: submit()
                onVisibleChanged: if (visible) forceActiveFocus()
            }

            Text {
                visible: login.account.loginError !== ""
                text: login.account.loginError
                color: Theme.redText
                font.pixelSize: 12
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }

            AppButton {
                Layout.fillWidth: true
                Layout.topMargin: 4
                implicitHeight: 44
                kind: "primary"
                fontSize: 14
                busy: login.account.busy
                text: login.account.busy ? "" : (login.twofa ? qsTr("Bestätigen") : qsTr("Anmelden"))
                onClicked: submit()
            }
            AppButton {
                visible: login.twofa
                Layout.fillWidth: true
                kind: "ghost"
                text: qsTr("Zurück")
                onClicked: { code.text = ""; backend.cancelLogin() }
            }
            Text {
                visible: !login.twofa
                text: qsTr("Bist du in der offiziellen Proton-App angemeldet, wirst du hier automatisch übernommen.")
                color: Theme.textFaint
                font.pixelSize: 11
                wrapMode: Text.WordWrap
                horizontalAlignment: Text.AlignHCenter
                Layout.fillWidth: true
                Layout.topMargin: 4
            }
        }
    }

    function submit() {
        if (login.account.busy) return
        if (login.twofa) backend.submitTwoFactor(code.text)
        else backend.login(user.text, pass.text)
    }

    Connections {
        target: backend
        function onAccountChanged() {
            if (backend.account.phase === "ready") { pass.text = ""; code.text = "" }
        }
    }
}
