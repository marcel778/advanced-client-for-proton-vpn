// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

// A scrollable page of the settings dialog.
Flickable {
    id: pageFlick
    default property alias content: pageCol.data
    contentHeight: pageCol.implicitHeight + 8
    clip: true
    // the page that was left would keep the keyboard, and with it the switch last used
    enabled: visible
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
    readonly property Item focusItem: Window.activeFocusItem
    onFocusItemChanged: Theme.reveal(pageFlick, focusItem)
    function scroll(by) { contentY = Math.max(0, Math.min(contentHeight - height, contentY + by)) }
    ColumnLayout { id: pageCol; width: pageFlick.width - 14; spacing: 14 }
}
