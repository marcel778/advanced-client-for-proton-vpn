// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Layouts

// One entry of a list with an optional edit and a remove button.
Rectangle {
    id: lrow
    property string iconSource: ""
    property string iconName: ""
    property string text
    property string sub: ""
    property bool editable: false
    property bool removable: true
    signal removed()
    signal edited()
    Layout.fillWidth: true
    implicitHeight: Math.max(sub ? 44 : 36, texts.implicitHeight + 12)
    radius: 7
    color: lrArea.containsMouse ? Theme.rowHover : Theme.field
    MouseArea { id: lrArea; anchors.fill: parent; hoverEnabled: true; onDoubleClicked: if (lrow.editable) lrow.edited() }
    RowLayout {
        anchors.fill: parent
        anchors.leftMargin: 10
        anchors.rightMargin: 4
        spacing: 9
        Image { visible: lrow.iconSource !== ""; source: lrow.iconSource; sourceSize: Qt.size(40, 40); Layout.preferredWidth: 20; Layout.preferredHeight: 20 }
        Icon { visible: lrow.iconName !== ""; name: lrow.iconName; size: 16; color: Theme.textMuted }
        ColumnLayout {
            id: texts
            Layout.fillWidth: true
            spacing: 0
            // plain text: rows show network names, which whoever runs the network picks
            Text { text: lrow.text; textFormat: Text.PlainText; color: Theme.text; font.pixelSize: 13; wrapMode: Text.Wrap; maximumLineCount: 2; elide: Text.ElideRight; Layout.fillWidth: true }
            Text { visible: lrow.sub !== ""; text: lrow.sub; textFormat: Text.PlainText; color: Theme.textFaint; font.pixelSize: 11; elide: Text.ElideMiddle; Layout.fillWidth: true }
        }
        AppButton { visible: lrow.editable; kind: "ghost"; iconName: "document-edit"; Accessible.name: qsTr("%1 bearbeiten").arg(lrow.text); implicitHeight: 28; leftPadding: 5; rightPadding: 5; onClicked: lrow.edited() }
        AppButton { visible: lrow.removable; kind: "ghost"; iconName: "edit-delete-remove"; Accessible.name: qsTr("%1 entfernen").arg(lrow.text); implicitHeight: 28; leftPadding: 5; rightPadding: 5; onClicked: lrow.removed() }
    }
}
