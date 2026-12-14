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
    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
    width: Math.min(parent.width - 80, 520)
    anchors.centerIn: parent

    property var list: ({})
    property var entries: []
    readonly property bool isNew: !list.id
    readonly property var icons: ["view-list-details", "bookmarks", "go-home", "applications-games", "folder-download", "media-playback-start", "security-high", "applications-internet"]
    readonly property var countryChoices: backend.countries.filter(c => !c.locked && entries.indexOf(c.code) < 0)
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
    function add(entry) {
        entry = entry.trim().toUpperCase()
        if (entry && entries.indexOf(entry) < 0) entries = entries.concat([entry])
    }
    function remove(entry) { entries = entries.filter(e => e !== entry) }
    function countryName(code) { return (backend.countries.find(c => c.code === code) || { name: code }).name }
    function save() {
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
            onAccepted: if (dlg.entries.length) dlg.save()
        }

        Flow {
            Layout.fillWidth: true
            spacing: 6
            Repeater {
                model: dlg.icons
                delegate: Rectangle {
                    required property string modelData
                    width: 34; height: 34; radius: 8
                    color: dlg.list.icon === modelData ? Theme.accent : iconArea.containsMouse ? Theme.fieldHover : Theme.field
                    Icon { anchors.centerIn: parent; name: parent.modelData; size: 18; color: dlg.list.icon === parent.modelData ? "#fff" : Theme.textMuted }
                    MouseArea {
                        id: iconArea
                        anchors.fill: parent
                        hoverEnabled: true
                        onClicked: { const l = Object.assign({}, dlg.list); l.icon = parent.modelData; dlg.list = l }
                    }
                }
            }
        }

        Heading { text: qsTr("Länder und Server") }
        Note {
            visible: dlg.entries.length === 0
            text: qsTr("Noch leer. Füge Länder hinzu, die App nimmt dann deren besten Server. Einzelne Server wie CH#4 gehen auch.")
        }
        Flow {
            visible: dlg.entries.length > 0
            Layout.fillWidth: true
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
                            text: chip.isServer ? chip.modelData : dlg.countryName(chip.modelData)
                            color: Theme.text; font.pixelSize: 12
                            anchors.verticalCenter: parent.verticalCenter
                        }
                        Text {
                            text: "×"; color: xArea.containsMouse ? Theme.text : Theme.textFaint; font.pixelSize: 15
                            anchors.verticalCenter: parent.verticalCenter
                            MouseArea { id: xArea; anchors.fill: parent; anchors.margins: -4; hoverEnabled: true; onClicked: dlg.remove(chip.modelData) }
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
                onActivated: { dlg.add(currentValue); currentIndex = -1 }
            }
            TextBox {
                id: serverField
                Layout.preferredWidth: 130
                placeholderText: qsTr("Server, z. B. CH#4")
                onAccepted: addServer.clicked()
                onTextChanged: serverError.text = ""
            }
            AppButton {
                id: addServer
                kind: "secondary"; iconName: "list-add"; implicitHeight: 34; leftPadding: 9; rightPadding: 9
                enabled: serverField.text.trim() !== ""
                onClicked: {
                    const name = serverField.text.trim().toUpperCase()
                    if (name.indexOf("#") < 0) { serverError.text = qsTr("Ein Servername enthält ein #, z. B. CH#4. Länder wählst du links."); return }
                    if (!backend.serverExists(name)) { serverError.text = qsTr("Server %1 gibt es nicht oder er ist in deinem Tarif nicht verfügbar.").arg(name); return }
                    dlg.add(name)
                    serverField.text = ""
                }
            }
        }
        Text { id: serverError; visible: text !== ""; color: Theme.redText; font.pixelSize: 12; wrapMode: Text.WordWrap; Layout.fillWidth: true }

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
                enabled: dlg.entries.length > 0 && nameField.text.trim() !== ""
                onClicked: dlg.save()
            }
        }
    }
}
