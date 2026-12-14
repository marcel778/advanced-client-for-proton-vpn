// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick

// Breeze icon from the system theme, tinted in any color. Always `size` pixels,
// also inside layouts (an Image alone would report its doubled sourceSize there).
Item {
    id: icon
    property string name
    property color color: Theme.text
    property int size: 18

    width: size
    height: size
    implicitWidth: size
    implicitHeight: size

    Image {
        anchors.fill: parent
        sourceSize: Qt.size(icon.size * 2, icon.size * 2)
        fillMode: Image.PreserveAspectFit
        smooth: true
        source: icon.name ? "image://icon/" + icon.name + "?" + encodeURIComponent(icon.color.toString()) : ""
    }
}
