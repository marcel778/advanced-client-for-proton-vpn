// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick.Layouts

// The way out where the settings cannot be reached: before the sign-in and after a failed start.
ColumnLayout {
    id: root
    // With "on" the block of the last run may still be up, after a drop
    readonly property bool dropped: backend.settings.killSwitch === 1 && backend.account.blocked && backend.account.phase === "error"
    readonly property bool needed: backend.settings.killSwitch === 2 || dropped
    visible: needed
    spacing: 8

    Warn {
        text: root.dropped ? qsTr("Der Kill Switch sperrt das Internet noch, weil das VPN zuletzt abgebrochen ist. Deshalb erreicht die App Proton nicht.")
            : qsTr("Der Kill Switch steht auf „Dauerhaft“ und sperrt das Internet, auch für die Anmeldung.")
    }
    AppButton {
        Layout.fillWidth: true
        text: qsTr("Kill Switch ausschalten")
        onClicked: backend.setSetting("killSwitch", 0)
    }
}
