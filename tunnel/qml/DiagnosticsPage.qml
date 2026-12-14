// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtCore
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Dialogs
import QtQuick.Layouts

// Settings page "Diagnose": recent log lines and a problem report without personal data.
SettingsPage {
    id: page
    property bool warningsOnly: false
    property string log: ""

    // Reading older lines stops the jump to the end, scrolling back down resumes
    // it. Taken from where the view stands, however it got there (wheel, drag,
    // the scroll bar), not from Flickable's movement signals.
    function reload(toEnd) {
        const atEnd = logView.contentY >= logView.contentHeight - logView.height - 4
        log = backend.logText(warningsOnly)
        if (toEnd || atEnd) Qt.callLater(() => logView.contentY = Math.max(0, logView.contentHeight - logView.height))
    }
    Component.onCompleted: reload(true)
    onWarningsOnlyChanged: reload(true)
    onVisibleChanged: if (visible) reload(true)
    Connections { target: backend; enabled: page.visible; function onLogChanged() { page.reload() } }

    Note {
        text: qsTr("Was die App zuletzt getan hat, auch Ausgaben deiner Befehle. Startest du die App mit --debug, steht hier mehr.")
    }
    RowLayout {
        Layout.fillWidth: true
        spacing: 6
        Choice { label: qsTr("Alles"); selected: !page.warningsOnly; onPicked: page.warningsOnly = false }
        Choice { label: qsTr("Nur Warnungen und Fehler"); selected: page.warningsOnly; onPicked: page.warningsOnly = true }
        Item { Layout.fillWidth: true }
        AppButton {
            kind: "ghost"; iconName: "edit-copy"; text: qsTr("Kopieren"); implicitHeight: 30
            onClicked: { backend.copyText(page.log); backend.showMessage(qsTr("Protokoll kopiert.")) }
        }
    }
    Rectangle {
        Layout.fillWidth: true
        implicitHeight: 230
        radius: 8
        color: "#16161d"
        border.color: Theme.cardBorder
        Flickable {
            id: logView
            anchors.fill: parent
            anchors.margins: 8
            clip: true
            contentHeight: logText.implicitHeight
            contentWidth: width
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
            TextEdit {
                id: logText
                width: logView.width - 12
                readOnly: true
                selectByMouse: true
                wrapMode: TextEdit.WrapAnywhere
                text: page.log || qsTr("Noch keine Einträge.")
                color: page.log ? "#c8c8d4" : Theme.textFaint
                font.family: "monospace"
                font.pixelSize: 11
                selectionColor: Theme.accent
            }
        }
    }

    Divider {}
    SettingRow {
        title: qsTr("Problembericht")
        hint: qsTr("System, Versionen, Einstellungen und Protokoll in einer Textdatei, etwa für ein GitHub-Issue. Ohne Zugangsdaten: Konto, E-Mail, öffentliche IP-Adressen, MAC-Adressen, WLAN-Namen und deine Befehle werden entfernt.")
        AppButton {
            kind: "ghost"; iconName: "edit-copy"; implicitHeight: 34
            ToolTip.visible: hovered; ToolTip.text: qsTr("In die Zwischenablage")
            onClicked: { backend.copyText(backend.reportText()); backend.showMessage(qsTr("Problembericht kopiert.")) }
        }
        AppButton { kind: "secondary"; iconName: "document-save"; text: qsTr("Exportieren …"); implicitHeight: 34; onClicked: saveDialog.open() }
    }
    Text { id: exportResult; visible: text !== ""; color: Theme.textMuted; font.pixelSize: 12; wrapMode: Text.WordWrap; Layout.fillWidth: true }

    FileDialog {
        id: saveDialog
        title: qsTr("Problembericht speichern")
        fileMode: FileDialog.SaveFile
        nameFilters: [qsTr("Textdateien") + " (*.txt)"]
        defaultSuffix: "txt"
        currentFolder: StandardPaths.writableLocation(StandardPaths.DocumentsLocation)
        onVisibleChanged: if (visible) selectedFile = currentFolder + "/" + qsTr("apvc-bericht") + "-" + new Date().toLocaleString(Qt.locale("C"), "yyyy-MM-dd") + ".txt"
        onAccepted: {
            const err = backend.exportReport(selectedFile.toString())
            exportResult.color = err ? Theme.redText : Theme.textMuted
            exportResult.text = err || qsTr("Gespeichert: %1").arg(decodeURIComponent(selectedFile.toString().replace("file://", "")))
        }
    }
}
