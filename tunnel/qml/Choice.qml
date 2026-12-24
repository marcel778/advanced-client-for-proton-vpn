// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick

// One option of a segmented choice.
Pressable {
    id: choice
    property alias label: choice.text
    property bool selected
    signal picked()
    implicitWidth: choiceText.implicitWidth + 22
    implicitHeight: 30
    radius: 7
    opacity: enabled ? 1 : 0.5
    onClicked: picked()
    Accessible.role: Accessible.RadioButton
    Accessible.checkable: true
    Accessible.checked: selected
    HoverHandler { cursorShape: Qt.PointingHandCursor }
    background: Rectangle { radius: choice.radius; color: choice.selected ? Theme.accent : choice.hovered ? Theme.fieldHover : Theme.field }
    Text { id: choiceText; textFormat: Text.PlainText; anchors.centerIn: parent; text: choice.label; color: choice.selected ? "#fff" : Theme.text; font.pixelSize: 12 }
}
