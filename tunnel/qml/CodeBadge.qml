// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick

// Two-letter country code tile.
Rectangle {
    property string code: ""
    property bool active: false
    width: 28
    height: 19
    radius: 4
    color: active ? "#2a5a4a" : Theme.accentSoft
    Text {
        anchors.centerIn: parent
        textFormat: Text.PlainText
        text: parent.code
        color: parent.active ? "#E1F5EE" : Theme.accentText
        font.pixelSize: 11
        font.weight: Font.Medium
    }
}
