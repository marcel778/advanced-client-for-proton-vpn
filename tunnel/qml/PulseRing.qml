// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick

// Expanding, fading ring around a map dot. The size is animated (not the scale)
// so the outline stays crisp and keeps its width.
Rectangle {
    id: ring
    property color ringColor: Theme.red
    property bool animate: true
    property real maxScale: 4.5
    property int duration: 1800
    property real grow: 1

    readonly property real baseSize: 9
    width: baseSize * grow
    height: width
    radius: width / 2
    antialiasing: true
    color: "transparent"
    border.color: ringColor
    border.width: 1.5
    opacity: animate ? 0 : 0.5

    // Item.visible stays true while the window is hidden in the tray
    readonly property bool shown: visible && Window.visibility !== Window.Hidden
                                  && Window.visibility !== Window.Minimized

    ParallelAnimation {
        running: ring.shown && ring.animate
        loops: Animation.Infinite
        NumberAnimation { target: ring; property: "grow"; from: 1; to: ring.maxScale; duration: ring.duration; easing.type: Easing.OutCubic }
        NumberAnimation { target: ring; property: "opacity"; from: 0.85; to: 0; duration: ring.duration; easing.type: Easing.OutCubic }
    }
}
