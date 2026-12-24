// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtCore
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Dialogs
import QtQuick.Layouts

// Settings page "Diagnose": recent log lines and a problem report. What the page
// copies or exports is without personal data, the view shows the log as it is.
SettingsPage {
    id: page
    property bool warningsOnly: false
    property string log: ""
    // Item.visible stays true while the window is hidden in the tray
    readonly property bool shown: visible && Window.visibility !== Window.Hidden

    // Reading older lines stops the jump to the end, scrolling back down resumes
    // it. Taken from where the view stands, however it got there (wheel, drag,
    // the scroll bar), not from Flickable's movement signals.
    function reload(toEnd) {
        if (!toEnd && (press.active || logText.selectedText !== "")) return     // a new text would undo what the user marks
        const atEnd = logView.contentY >= logView.contentHeight - logView.height - 4
        const cursor = logText.cursorPosition        // where Shift+click marks from
        log = backend.logText(warningsOnly, 500)     // every new line lays out the whole text again
        if (logText.selectedText === "") logText.cursorPosition = Math.min(cursor, logText.length)
        if (toEnd || atEnd) Qt.callLater(() => logView.contentY = Math.max(0, logView.contentHeight - logView.height))
    }
    Component.onCompleted: reload(true)
    onWarningsOnlyChanged: reload(true)
    onShownChanged: if (shown) reload(true)
    Connections { target: backend; enabled: page.shown; function onLogChanged() { page.reload() } }

    Note {
        text: qsTr("Was die App zuletzt getan hat, auch Ausgaben deiner Befehle. Noch mehr steht im Terminal, wenn du die App dort mit --debug startest, allerdings mit Adressen und Namen.")
    }
    RowLayout {
        Layout.fillWidth: true
        spacing: 6
        Choice { label: qsTr("Alles"); selected: !page.warningsOnly; onPicked: page.warningsOnly = false }
        Choice { label: qsTr("Nur Warnungen und Fehler"); selected: page.warningsOnly; onPicked: page.warningsOnly = true }
        Item { Layout.fillWidth: true }
        AppButton {
            kind: "ghost"; iconName: "edit-copy"; text: qsTr("Kopieren"); implicitHeight: 30
            ToolTip.visible: hovered; ToolTip.text: qsTr("Ohne Adressen, Namen und Ausgaben deiner Befehle")
            onClicked: backend.copyLog(page.warningsOnly)
        }
    }
    Rectangle {
        Layout.fillWidth: true
        implicitHeight: 230
        radius: 8
        color: "#16161d"
        border.color: logText.activeFocus ? Theme.accent : Theme.cardBorder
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
                activeFocusOnTab: true
                Accessible.name: qsTr("Protokoll der App")
                Keys.onPressed: event => {
                    const by = ({ [Qt.Key_Up]: -40, [Qt.Key_Down]: 40, [Qt.Key_PageUp]: 40 - logView.height, [Qt.Key_PageDown]: logView.height - 40,
                                  [Qt.Key_Home]: -logView.contentHeight, [Qt.Key_End]: logView.contentHeight })[event.key]
                    event.accepted = by !== undefined
                    if (by) logView.contentY = Math.max(0, Math.min(logView.contentHeight - logView.height, logView.contentY + by))
                }
                onSelectedTextChanged: if (selectedText === "") page.reload()
                PointHandler { id: press; onActiveChanged: if (!active) page.reload() }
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
        hint: qsTr("System, Versionen, Einstellungen und Protokoll in einer Textdatei, etwa für ein GitHub-Issue. Ohne Zugangsdaten: Konto, E-Mail, öffentliche IP-Adressen, MAC-Adressen, WLAN-Namen und deine Befehle mit ihren Ausgaben werden entfernt.")
        AppButton {
            kind: "ghost"; iconName: "edit-copy"; implicitHeight: 34
            ToolTip.visible: hovered; ToolTip.text: qsTr("In die Zwischenablage")
            onClicked: backend.copyReport()
        }
        AppButton { kind: "secondary"; iconName: "document-save"; text: qsTr("Exportieren …"); implicitHeight: 34; onClicked: saveDialog.open() }
    }

    FileDialog {
        id: saveDialog
        title: qsTr("Problembericht speichern")
        fileMode: FileDialog.SaveFile
        nameFilters: [qsTr("Textdateien") + " (*.txt)"]
        defaultSuffix: "txt"
        currentFolder: StandardPaths.writableLocation(StandardPaths.DocumentsLocation)
        onVisibleChanged: if (visible) selectedFile = currentFolder + "/" + qsTr("apvc-bericht") + "-" + new Date().toLocaleString(Qt.locale("C"), "yyyy-MM-dd") + ".txt"
        onAccepted: backend.exportReport(selectedFile.toString())
    }
}
