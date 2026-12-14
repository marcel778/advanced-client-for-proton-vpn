// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

// Create or edit a connection profile.
Popup {
    id: dlg
    modal: true
    focus: true
    padding: 22
    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
    width: Math.min(parent.width - 80, 520)
    anchors.centerIn: parent

    property var profile: ({})
    readonly property bool isNew: !profile.id
    readonly property var icons: ["bookmarks", "media-playback-start", "folder-download", "security-high", "applications-games", "go-home", "network-wireless", "applications-internet"]

    function edit(p) {
        profile = p ? Object.assign({}, p)
                    : { id: "", name: "", icon: "bookmarks", country: "", feature: "", secureCore: false,
                        protocol: "", netShield: -1, portForwarding: null }
        nameField.text = profile.name
        open()
        nameField.forceActiveFocus()
    }
    function set(key, value) { const p = Object.assign({}, profile); p[key] = value; profile = p }
    function save() {
        const p = Object.assign({}, profile)
        p.name = nameField.text
        backend.saveProfile(p)
        close()
    }

    Overlay.modal: Rectangle { color: "#99000000" }
    enter: Transition { NumberAnimation { property: "opacity"; from: 0; to: 1; duration: 150 } }
    exit: Transition { NumberAnimation { property: "opacity"; from: 1; to: 0; duration: 120 } }
    background: Rectangle { radius: 14; color: Theme.window; border.color: Theme.cardBorder }

    contentItem: ColumnLayout {
        spacing: 14

        Text { text: dlg.isNew ? qsTr("Neues Profil") : qsTr("Profil bearbeiten"); color: Theme.text; font.pixelSize: 17 }

        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            TextField {
                id: nameField
                Layout.fillWidth: true
                placeholderText: qsTr("Name, z. B. Streaming USA")
                placeholderTextColor: Theme.textFaint
                color: Theme.text
                font.pixelSize: 14
                background: Rectangle { radius: Theme.radius; color: Theme.field; border.color: nameField.activeFocus ? Theme.accent : "transparent"; implicitHeight: 38 }
                onAccepted: dlg.save()
            }
        }

        Flow {
            Layout.fillWidth: true
            spacing: 6
            Repeater {
                model: dlg.icons
                delegate: Rectangle {
                    required property string modelData
                    width: 34; height: 34; radius: 8
                    color: dlg.profile.icon === modelData ? Theme.accentSoft : iconArea.containsMouse ? Theme.fieldHover : Theme.field
                    border.color: dlg.profile.icon === modelData ? Theme.accent : "transparent"
                    Icon { anchors.centerIn: parent; name: parent.modelData; size: 16; color: Theme.accentText }
                    MouseArea { id: iconArea; anchors.fill: parent; hoverEnabled: true; onClicked: dlg.set("icon", parent.modelData) }
                }
            }
        }

        Rectangle { Layout.fillWidth: true; height: 1; color: Theme.line }

        SettingRow {
            title: qsTr("Ziel")
            DarkCombo {
                id: countryCombo
                width: 210
                model: [{ label: qsTr("Schnellstes Land"), value: "" }].concat(backend.countries.map(c => ({ label: c.name, value: c.code })))
                currentIndex: Math.max(0, model.findIndex(x => x.value === (dlg.profile.country || "")))
                onActivated: dlg.set("country", currentValue)
            }
        }
        SettingRow {
            title: qsTr("Server")
            Choice { label: qsTr("Standard"); selected: !dlg.profile.feature; onPicked: dlg.set("feature", "") }
            Choice { label: "P2P"; selected: dlg.profile.feature === "p2p"; onPicked: dlg.set("feature", "p2p") }
            Choice { label: "Streaming"; selected: dlg.profile.feature === "streaming"; onPicked: dlg.set("feature", "streaming") }
            Choice { label: "Tor"; selected: dlg.profile.feature === "tor"; onPicked: dlg.set("feature", "tor") }
        }
        SettingRow {
            title: "Secure Core"
            hint: qsTr("Leitet über einen zweiten Server in der Schweiz, Island oder Schweden.")
            ToggleSwitch { checked: dlg.profile.secureCore === true; onToggled: dlg.set("secureCore", checked) }
        }

        Rectangle { Layout.fillWidth: true; height: 1; color: Theme.line }
        Text { text: qsTr("Diese Einstellungen setzt das Profil beim Verbinden und sie bleiben danach aktiv."); color: Theme.textMuted; font.pixelSize: 12; wrapMode: Text.WordWrap; Layout.fillWidth: true }

        SettingRow {
            title: qsTr("Protokoll")
            DarkCombo {
                width: 210
                model: [{ label: qsTr("Wie eingestellt"), value: "" }].concat(backend.settings.protocols || [])
                currentIndex: Math.max(0, model.findIndex(x => x.value === (dlg.profile.protocol || "")))
                onActivated: dlg.set("protocol", currentValue)
            }
        }
        SettingRow {
            title: "NetShield"
            Choice { label: qsTr("Wie eingestellt"); selected: !(dlg.profile.netShield >= 0); onPicked: dlg.set("netShield", -1) }
            Choice { label: qsTr("Aus"); selected: dlg.profile.netShield === 0; onPicked: dlg.set("netShield", 0) }
            Choice { label: qsTr("Malware"); selected: dlg.profile.netShield === 1; onPicked: dlg.set("netShield", 1) }
            Choice { label: qsTr("Alles"); selected: dlg.profile.netShield === 2; onPicked: dlg.set("netShield", 2) }
        }
        SettingRow {
            title: qsTr("Port Forwarding")
            Choice { label: qsTr("Wie eingestellt"); selected: dlg.profile.portForwarding !== true && dlg.profile.portForwarding !== false; onPicked: dlg.set("portForwarding", null) }
            Choice { label: qsTr("An"); selected: dlg.profile.portForwarding === true; onPicked: dlg.set("portForwarding", true) }
            Choice { label: qsTr("Aus"); selected: dlg.profile.portForwarding === false; onPicked: dlg.set("portForwarding", false) }
        }

        RowLayout {
            Layout.fillWidth: true
            Layout.topMargin: 6
            spacing: 8
            AppButton {
                visible: !dlg.isNew
                kind: "danger"; text: qsTr("Löschen"); implicitHeight: 36
                onClicked: { backend.deleteProfile(dlg.profile.id); dlg.close() }
            }
            Item { Layout.fillWidth: true }
            AppButton { kind: "ghost"; text: qsTr("Abbrechen"); implicitHeight: 36; onClicked: dlg.close() }
            AppButton { kind: "primary"; text: qsTr("Speichern"); implicitHeight: 36; onClicked: dlg.save() }
        }
    }
}
