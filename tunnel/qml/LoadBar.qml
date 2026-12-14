// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick

// Server load as a short bar (green, amber, red).
Rectangle {
    property int load: -1
    width: 34
    height: 4
    radius: 2
    color: "#33333f"
    Rectangle {
        height: parent.height
        radius: 2
        width: parent.width * Math.max(0, Math.min(100, parent.load)) / 100
        color: Theme.loadColor(parent.load)
        Behavior on width { NumberAnimation { duration: 400 } }
    }
}
