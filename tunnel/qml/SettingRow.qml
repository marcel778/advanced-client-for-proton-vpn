// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Layouts

// Title and one-line explanation on the left, a control on the right.
RowLayout {
    property string title
    property string hint
    default property alias control: holder.data
    Layout.fillWidth: true
    spacing: 14
    ColumnLayout {
        Layout.fillWidth: true
        spacing: 2
        Text { text: title; color: Theme.text; font.pixelSize: 14; visible: title !== ""; Layout.fillWidth: true }
        Text { text: hint; color: Theme.textMuted; font.pixelSize: 12; wrapMode: Text.WordWrap; Layout.fillWidth: true; visible: hint !== "" }
    }
    Row { id: holder; Layout.alignment: Qt.AlignVCenter; spacing: 6 }
}
