// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick

// Small three-dot activity indicator.
Row {
    id: busy
    property color dotColor: Theme.text
    spacing: 3
    Repeater {
        model: 3
        Rectangle {
            required property int index
            width: 5
            height: 5
            radius: 2.5
            color: busy.dotColor
            opacity: 0.3
            SequentialAnimation on opacity {
                running: busy.visible && backend.windowShown
                loops: Animation.Infinite
                PauseAnimation { duration: index * 160 }
                NumberAnimation { to: 1; duration: 260 }
                NumberAnimation { to: 0.3; duration: 260 }
                PauseAnimation { duration: (2 - index) * 160 }
            }
        }
    }
}
