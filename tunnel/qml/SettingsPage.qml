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
    readonly property bool scrolls: contentHeight > height
    // always there when the page goes on: a bar that hides leaves a page that seems to end in the middle
    ScrollBar.vertical: ScrollBar {
        id: bar
        policy: pageFlick.scrolls ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
        contentItem: Rectangle { implicitWidth: 6; radius: 3; color: bar.pressed || bar.hovered ? Theme.textMuted : Theme.textFaint }
    }
    readonly property Item focusItem: Window.activeFocusItem
    onFocusItemChanged: Theme.reveal(pageFlick, focusItem)
    function scroll(by) { contentY = Math.max(0, Math.min(contentHeight - height, contentY + by)) }
    ColumnLayout { id: pageCol; width: pageFlick.width - 14; spacing: 14 }
    // and what is cut off at the lower edge fades out
    Rectangle {
        objectName: "pageFade"
        visible: pageFlick.contentY + pageFlick.height < pageFlick.contentHeight - 8
        y: pageFlick.contentY + pageFlick.height - height
        width: pageCol.width
        height: 24
        gradient: Gradient {
            GradientStop { position: 0; color: Qt.alpha(Theme.window, 0) }
            GradientStop { position: 1; color: Theme.window }
        }
    }
}
