// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick

// A bare icon that can be pressed, like the star of a country. Give it an Accessible.name.
Pressable {
    id: control
    property string iconName
    property int size: 16
    property color color: hovered ? Theme.text : Theme.textFaint
    // four pixels more on each side than the icon, for the mouse
    implicitWidth: size + 8
    implicitHeight: size + 8
    radius: 5
    HoverHandler { cursorShape: Qt.PointingHandCursor }
    Icon { anchors.centerIn: parent; name: control.iconName; size: control.size; color: control.color }
}
