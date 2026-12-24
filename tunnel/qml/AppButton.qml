// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Layouts

// Flat button. kind: primary | secondary | danger | ghost
Pressable {
    id: control
    property string kind: "secondary"
    property string iconName: ""
    property int fontSize: 13
    property bool busy: false

    readonly property color baseColor: kind === "primary" ? Theme.accent
                                     : kind === "danger" ? Theme.redButton
                                     : kind === "ghost" ? "transparent" : Theme.field
    readonly property color hoverColor: kind === "primary" ? Theme.accentHover
                                      : kind === "danger" ? Theme.redButtonHover : Theme.fieldHover
    readonly property color fgColor: kind === "primary" ? "#ffffff"
                                   : kind === "danger" ? "#F7C1C1" : Theme.text

    implicitHeight: 40
    leftPadding: 14
    rightPadding: 14
    radius: 9
    focusPolicy: Qt.StrongFocus     // a click also ends the editing of a text field
    font.pixelSize: fontSize
    opacity: enabled ? 1 : 0.5

    background: Rectangle {
        radius: control.radius
        color: control.down ? Qt.darker(control.hoverColor, 1.1)
             : control.hovered ? control.hoverColor : control.baseColor
        Behavior on color { ColorAnimation { duration: 180 } }
    }

    contentItem: RowLayout {
        spacing: 8
        Icon {
            visible: control.iconName !== "" && !control.busy
            name: control.iconName
            color: control.fgColor
            size: 16
        }
        BusyDot {
            visible: control.busy
            dotColor: control.fgColor
        }
        Text {
            textFormat: Text.PlainText
            text: control.text
            color: control.fgColor
            font: control.font
            visible: text !== ""
            fontSizeMode: Text.HorizontalFit       // a long text gets smaller before it is cut
            minimumPixelSize: 10
            elide: Text.ElideRight
            Layout.fillWidth: true
        }
    }
}
