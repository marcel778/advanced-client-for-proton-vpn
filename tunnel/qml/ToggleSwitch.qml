// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls.Basic

Switch {
    id: control
    hoverEnabled: true
    padding: 0
    implicitWidth: 36
    implicitHeight: 20
    indicator: Rectangle {
        width: 36
        height: 20
        radius: 10
        color: control.checked ? Theme.accent : "#3a3a48"
        opacity: control.enabled ? 1 : 0.45
        Behavior on color { ColorAnimation { duration: 150 } }
        Rectangle {
            width: 16
            height: 16
            radius: 8
            y: 2
            x: control.checked ? parent.width - width - 2 : 2
            color: control.checked ? "#ffffff" : "#a8a8b6"
            Behavior on x { NumberAnimation { duration: 150; easing.type: Easing.OutCubic } }
        }
    }
    contentItem: Item {}
}
