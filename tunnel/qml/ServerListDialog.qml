// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

// Create or edit an own server list: countries and single servers.
Popup {
    id: dlg
    modal: true
    focus: true
    padding: 22
    closePolicy: Theme.closePolicy
    width: Math.min(parent.width - 80, 520)
    anchors.centerIn: parent

    property var list: ({})
    property var entries: []
    readonly property bool isNew: !list.id
    readonly property bool canSave: nameField.text.trim() !== "" && (entries.length > 0 || serverField.text.trim() !== "")
    readonly property var icons: ["view-list-details", "bookmarks", "go-home", "applications-games", "folder-download", "media-playback-start", "security-high", "applications-internet"]
    readonly property var countryChoices: backend.countries.filter(c => (!c.locked || c.maintenance) && entries.indexOf(c.code) < 0)
                                                           .map(c => ({ label: c.name, value: c.code }))

    function edit(item) {
        list = item ? Object.assign({}, item) : { id: "", name: "", icon: "view-list-details", entries: [] }
        entries = (list.entries || []).slice()
        nameField.text = list.name
        serverField.text = ""
        serverError.text = ""
        open()
        nameField.forceActiveFocus()
    }
    function add(entry) { if (entries.indexOf(entry) < 0) entries = entries.concat([entry]) }
    // Takes the server from the text field into the list; false if there is no such server.
    function addTyped() {
        const name = serverField.text.trim().toUpperCase()
        if (!name) return true
        if (name.indexOf("#") < 0) serverError.text = qsTr("Ein Servername enthält ein #, z. B. CH#4. Länder wählst du links.")
        else if (!backend.serverExists(name)) serverError.text = qsTr("Server %1 gibt es nicht oder er ist in deinem Tarif nicht verfügbar.").arg(name)
        else {
            add(name)
            serverField.text = ""
            return true
        }
        return false
    }
    function remove(entry) { entries = entries.filter(e => e !== entry) }
    function save() {
        if (!canSave || !addTyped()) return
        backend.saveServerList({ id: list.id, name: nameField.text, icon: list.icon, entries: entries })
        close()
    }

    Overlay.modal: Rectangle { color: "#99000000" }
    enter: Transition { NumberAnimation { property: "opacity"; from: 0; to: 1; duration: 150 } }
    exit: Transition { NumberAnimation { property: "opacity"; from: 1; to: 0; duration: 120 } }
    background: Rectangle { radius: 14; color: Theme.window; border.color: Theme.cardBorder }

    contentItem: ColumnLayout {
        spacing: 14

        Text { text: dlg.isNew ? qsTr("Neue Serverliste") : qsTr("Serverliste bearbeiten"); color: Theme.text; font.pixelSize: 17 }

        TextBox {
            id: nameField
            Layout.fillWidth: true
            placeholderText: qsTr("Name, z. B. Nahe und schnell")
            onAccepted: dlg.save()
        }

        Flow {
            Layout.fillWidth: true
            spacing: 6
            Repeater {
                model: dlg.icons
                delegate: Pressable {
                    id: iconChoice
                    required property string modelData
                    required property int index
                    readonly property bool selected: dlg.list.icon === modelData
                    width: 34; height: 34
                    Accessible.role: Accessible.RadioButton
                    Accessible.name: qsTr("Symbol %1").arg(index + 1)
                    Accessible.checkable: true
                    Accessible.checked: selected
                    background: Rectangle { radius: iconChoice.radius; color: iconChoice.selected ? Theme.accent : iconChoice.hovered ? Theme.fieldHover : Theme.field }
                    Icon { anchors.centerIn: parent; name: iconChoice.modelData; size: 18; color: iconChoice.selected ? "#fff" : Theme.textMuted }
                    onClicked: dlg.list = Object.assign({}, dlg.list, { icon: modelData })
                }
            }
        }

        Heading { text: qsTr("Länder und Server") }
        Note {
            visible: dlg.entries.length === 0
            text: qsTr("Noch leer. Füge Länder hinzu, die App nimmt dann deren besten Server. Einzelne Server wie CH#4 gehen auch.")
        }
        // long lists scroll, so the buttons below stay in the window
        Flickable {
            id: entryView
            visible: dlg.entries.length > 0
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(contentHeight, 200)
            contentHeight: entryFlow.implicitHeight
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
            readonly property Item focusItem: Window.activeFocusItem
            onFocusItemChanged: Theme.reveal(entryView, focusItem)
            Flow {
                id: entryFlow
                width: entryView.width - 10
                spacing: 6
                Repeater {
                    model: dlg.entries
                    delegate: Rectangle {
                        id: chip
                        required property string modelData
                        readonly property bool isServer: modelData.indexOf("#") >= 0
                        height: 30
                        width: chipRow.implicitWidth + 16
                        radius: 15
                        color: Theme.field
                        Row {
                            id: chipRow
                            anchors.centerIn: parent
                            spacing: 6
                            CodeBadge { visible: !chip.isServer; code: chip.modelData; anchors.verticalCenter: parent.verticalCenter }
                            Icon { visible: chip.isServer; name: "computer"; size: 14; color: Theme.textMuted; anchors.verticalCenter: parent.verticalCenter }
                            Text {
                                id: entryName
                                textFormat: Text.PlainText
                                text: chip.isServer ? chip.modelData : backend.countryName(chip.modelData)
                                color: Theme.text; font.pixelSize: 12
                                anchors.verticalCenter: parent.verticalCenter
                            }
                            IconButton {
                                iconName: "window-close"; size: 12
                                anchors.verticalCenter: parent.verticalCenter
                                Accessible.name: qsTr("%1 entfernen").arg(entryName.text)
                                onClicked: dlg.remove(chip.modelData)
                            }
                        }
                    }
                }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            DarkCombo {
                id: countryCombo
                Layout.fillWidth: true
                model: dlg.countryChoices
                displayText: qsTr("Land hinzufügen …")
                Accessible.name: displayText
                onActivated: index => {      // -1 for Enter in the open list with nothing chosen yet
                    if (index < 0) return
                    dlg.add(currentValue)
                    currentIndex = -1
                }
                // while the list is closed each press would add the next country
                Keys.onDownPressed: event => { if (popup.visible) event.accepted = false; else popup.open() }
                Keys.onUpPressed: event => event.accepted = !popup.visible
            }
            TextBox {
                id: serverField
                Layout.preferredWidth: 155
                placeholderText: qsTr("Server, z. B. CH#4")
                onAccepted: dlg.addTyped()
                onTextChanged: serverError.text = ""
            }
            AppButton {
                kind: "secondary"; iconName: "list-add"; implicitHeight: 34; leftPadding: 9; rightPadding: 9
                Accessible.name: qsTr("Hinzufügen")
                enabled: serverField.text.trim() !== ""
                onClicked: dlg.addTyped()
            }
        }
        Note { id: serverError; visible: text !== ""; color: Theme.redText }

        RowLayout {
            Layout.fillWidth: true
            Layout.topMargin: 6
            spacing: 8
            AppButton {
                visible: !dlg.isNew
                kind: "danger"; text: qsTr("Löschen"); implicitHeight: 36
                onClicked: { backend.deleteServerList(dlg.list.id); dlg.close() }
            }
            Item { Layout.fillWidth: true }
            AppButton { kind: "ghost"; text: qsTr("Abbrechen"); implicitHeight: 36; onClicked: dlg.close() }
            AppButton {
                kind: "primary"; text: qsTr("Speichern"); implicitHeight: 36
                enabled: dlg.canSave
                onClicked: dlg.save()
            }
        }
    }
}
