// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls.Basic

// A scrolling list of ListEntry rows, with the keys a list has everywhere.
ListView {
    id: view
    clip: true
    spacing: 1
    boundsBehavior: Flickable.StopAtBounds
    highlightMoveDuration: 0       // else a held arrow key runs ahead of the view
    // puts the keyboard on the current row
    function enter() { if (currentItem) currentItem.forceActiveFocus(Qt.TabFocusReason) }
    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
    Keys.onPressed: event => {
        const page = Math.max(1, Math.floor(height / 50))
        const to = ({ [Qt.Key_Home]: 0, [Qt.Key_End]: count - 1, [Qt.Key_PageUp]: currentIndex - page, [Qt.Key_PageDown]: currentIndex + page })[event.key]
        event.accepted = to !== undefined && count > 0
        if (event.accepted) currentIndex = Math.max(0, Math.min(count - 1, to))
    }
    // Tab goes in the order in which the items were added: rows, then the footer
    onCurrentItemChanged: if (footerItem) { footerItem.parent = view; footerItem.parent = contentItem }
    // the footer can hold controls too
    readonly property Item focusItem: Window.activeFocusItem
    readonly property bool inCurrentRow: {
        let item = focusItem
        while (item && item !== currentItem) item = item.parent
        return !!item
    }
    onFocusItemChanged: Theme.reveal(view, focusItem)
}
