// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick

// One of the buttons that choose a page. Together they are one stop for Tab, and the arrow
// keys change the page.
Pressable {
    property bool selected
    tabStop: selected
    Accessible.role: Accessible.PageTab
    Accessible.selected: selected
    onReached: clicked()
    // Another one was clicked: the keyboard does not stay on this one, but Tab goes on from here
    onSelectedChanged: if (!selected && focus) parent.focus = true
}
