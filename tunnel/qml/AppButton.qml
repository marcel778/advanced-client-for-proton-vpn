// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls.Basic

// Flat button. kind: primary | secondary | danger | ghost
Button {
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
    hoverEnabled: true
    font.pixelSize: fontSize

    background: Rectangle {
        radius: 9
        color: control.down ? Qt.darker(control.hoverColor, 1.1)
             : control.hovered ? control.hoverColor : control.baseColor
        opacity: control.enabled ? 1 : 0.5
        Behavior on color { ColorAnimation { duration: 180 } }
    }

    contentItem: Row {
        spacing: 8
        anchors.centerIn: parent
        Icon {
            visible: control.iconName !== "" && !control.busy
            name: control.iconName
            color: control.fgColor
            size: 16
            anchors.verticalCenter: parent.verticalCenter
        }
        BusyDot {
            visible: control.busy
            dotColor: control.fgColor
            anchors.verticalCenter: parent.verticalCenter
        }
        Text {
            text: control.text
            color: control.fgColor
            font: control.font
            visible: text !== ""
            anchors.verticalCenter: parent.verticalCenter
        }
    }
}
