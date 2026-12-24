// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Layouts

// A value that wraps where it is too long, with a button to copy it.
RowLayout {
    id: copy
    property string label
    property string value
    property bool copyable: false
    signal copied()
    spacing: 1
    Text {
        textFormat: Text.PlainText
        text: copy.value || "–"
        color: Theme.text
        font.pixelSize: 13
        font.features: { "tnum": 1 }
        wrapMode: Text.WrapAtWordBoundaryOrAnywhere
        Layout.fillWidth: true
        Layout.maximumWidth: Math.ceil(implicitWidth)
    }
    IconButton {
        visible: copy.copyable && copy.value !== ""
        Layout.alignment: Qt.AlignTop
        Layout.topMargin: -2
        Layout.bottomMargin: -2
        iconName: "edit-copy"; size: 13
        Accessible.name: qsTr("%1 kopieren").arg(copy.label)
        onClicked: { backend.copyText(copy.value); copy.copied() }
    }
    Item { Layout.fillWidth: true }
}
