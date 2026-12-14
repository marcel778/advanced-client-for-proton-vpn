// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick

// One option of a segmented choice.
Rectangle {
    id: choice
    property string label
    property bool selected
    signal picked()
    implicitWidth: choiceText.implicitWidth + 22
    implicitHeight: 30
    radius: 7
    opacity: enabled ? 1 : 0.5
    color: selected ? Theme.accent : choiceArea.containsMouse ? Theme.fieldHover : Theme.field
    Text { id: choiceText; anchors.centerIn: parent; text: choice.label; color: choice.selected ? "#fff" : Theme.text; font.pixelSize: 12 }
    MouseArea { id: choiceArea; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: choice.picked() }
}
