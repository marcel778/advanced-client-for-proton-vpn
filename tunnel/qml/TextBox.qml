// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls.Basic

// A single-line text field in the app's style.
TextField {
    id: box
    property bool mono: false
    placeholderTextColor: Theme.textFaint
    color: Theme.text
    font.pixelSize: 13
    font.family: mono ? "monospace" : font.family
    selectByMouse: true
    Accessible.name: placeholderText
    background: Rectangle { radius: Theme.radius; color: Theme.field; border.color: box.activeFocus ? Theme.accent : "transparent"; implicitHeight: 34 }
}
