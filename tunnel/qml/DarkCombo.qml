// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls.Basic

// Dark drop-down; model items are {label, value}.
ComboBox {
    id: combo
    width: 190
    textRole: "label"
    valueRole: "value"
    implicitHeight: 34
    leftPadding: 12
    font.pixelSize: 13
    Accessible.name: (parent && parent.title) || ""      // of the SettingRow
    background: Rectangle {
        radius: 8
        color: combo.hovered ? Theme.fieldHover : Theme.field
        border.color: Theme.cardBorder
        FocusFrame { visible: combo.visualFocus; radius: 8 }
    }
    contentItem: Text {
        textFormat: Text.PlainText
        text: combo.displayText
        color: Theme.text
        font: combo.font
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
        rightPadding: 28
    }
    indicator: Icon {
        name: "arrow-down"; size: 14; color: Theme.textMuted
        x: combo.width - width - 12
        anchors.verticalCenter: parent.verticalCenter
    }
    delegate: ItemDelegate {
        required property var modelData
        required property int index
        width: ListView.view.width
        highlighted: combo.highlightedIndex === index
        contentItem: Item {
            implicitHeight: 20
            Text {
                textFormat: Text.PlainText
                anchors.left: parent.left
                anchors.right: betaTag.visible ? betaTag.left : parent.right
                anchors.rightMargin: 6
                anchors.verticalCenter: parent.verticalCenter
                text: modelData.label
                color: Theme.text
                font.pixelSize: 13
                elide: Text.ElideRight
            }
            // items with beta: true (Proton's own protocols) get a small tag
            Rectangle {
                id: betaTag
                visible: modelData.beta === true
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                width: betaText.implicitWidth + 10; height: 16; radius: 4
                color: "transparent"; border.color: Theme.textFaint
                Text { id: betaText; anchors.centerIn: parent; text: qsTr("Beta"); color: Theme.textMuted; font.pixelSize: 10 }
            }
        }
        background: Rectangle { radius: 6; color: highlighted ? Theme.rowSelected : "transparent" }
    }
    // swallows the second half of a double click, which would close the list again
    MouseArea { anchors.fill: parent; onPressed: mouse => mouse.accepted = Theme.secondPress }
    popup: Popup {
        y: combo.height + 4
        width: combo.width
        padding: 4
        implicitHeight: Math.min(contentItem.implicitHeight + 8, 320)
        contentItem: ListView {
            clip: true
            implicitHeight: contentHeight
            model: combo.popup.visible ? combo.delegateModel : null
            currentIndex: combo.highlightedIndex
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
        }
        background: Rectangle { radius: 8; color: Theme.card; border.color: Theme.cardBorder }
    }
}
