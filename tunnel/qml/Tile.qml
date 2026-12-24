// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Layouts

// A number with a label below, as on the Verlauf page.
Rectangle {
    id: tile
    property string label
    property string value
    property color valueColor: Theme.text
    Layout.fillWidth: true
    implicitHeight: 64
    radius: 10
    color: Theme.card
    border.color: Theme.cardBorder
    Column {
        anchors.verticalCenter: parent.verticalCenter
        x: 12
        width: tile.width - 24
        spacing: 3
        Text { textFormat: Text.PlainText; text: tile.value; color: tile.valueColor; font.pixelSize: 19; elide: Text.ElideRight; width: parent.width }
        Text { textFormat: Text.PlainText; text: tile.label; color: Theme.textMuted; font.pixelSize: 11; elide: Text.ElideRight; width: parent.width }
    }
}
