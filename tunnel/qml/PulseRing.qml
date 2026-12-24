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
    // ms, from the map: all that moves there takes its steps together
    property real clock: 0
    property real begin: 0
    onVisibleChanged: begin = clock
    onDurationChanged: begin = clock
    // fast at first, then slower (as Easing.OutCubic)
    readonly property real way: animate ? 1 - Math.pow(1 - (Math.max(0, clock - begin) % duration) / duration, 3) : 0
    readonly property real grow: 1 + (maxScale - 1) * way

    readonly property real baseSize: 9
    width: baseSize * grow
    height: width
    radius: width / 2
    antialiasing: true
    color: "transparent"
    border.color: ringColor
    border.width: 1.5
    opacity: animate ? 0.85 * (1 - way) : 0.5
}
