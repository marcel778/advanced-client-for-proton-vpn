// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Layouts

// Title and one-line explanation on the left, a control on the right.
RowLayout {
    id: row
    property string title
    property string hint
    default property alias control: holder.data
    Layout.fillWidth: true
    spacing: 14
    Accessible.role: Accessible.Grouping
    Accessible.name: title
    Accessible.description: hint
    ColumnLayout {
        Layout.fillWidth: true
        spacing: 2
        Text { textFormat: Text.PlainText; text: title; color: Theme.text; font.pixelSize: 14; visible: title !== ""; Layout.fillWidth: true }
        Text { textFormat: Text.PlainText; text: hint; color: Theme.textMuted; font.pixelSize: 12; wrapMode: Text.WordWrap; Layout.fillWidth: true; visible: hint !== "" }
    }
    Row { id: holder; readonly property string title: row.title; Layout.alignment: Qt.AlignVCenter; spacing: 6 }
}
