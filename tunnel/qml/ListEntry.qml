// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls.Basic

// A row of a list that can be pressed. A ListView is one stop for Tab: the arrow keys go
// through its rows, Tab goes on to the buttons in the current one.
Pressable {
    id: entry
    property alias color: back.color
    property alias cursorShape: hover.cursorShape
    // one hover state for the whole row: the buttons in it can't take it away, so nothing
    // toggles back and forth under the mouse
    readonly property bool lit: hover.hovered || (ListView.view ? ListView.isCurrentItem && ListView.view.inCurrentRow : activeFocus)
    radius: 7
    tabStop: ListView.view ? ListView.isCurrentItem : true
    background: Rectangle { id: back; radius: entry.radius }
    Accessible.role: Accessible.ListItem
    HoverHandler { id: hover; cursorShape: Qt.PointingHandCursor }
}
