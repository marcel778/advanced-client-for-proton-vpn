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
    closePolicy: Theme.closePolicy
    width: Math.min(parent.width - 80, 520)
    height: Math.min(implicitHeight, parent.height - 4)
    anchors.centerIn: parent

    property var profile: ({})
    readonly property bool isNew: !profile.id
    readonly property bool free: !backend.account.tier
    readonly property bool plain: !profile.feature && !profile.secureCore
    readonly property var countries: backend.countries.filter(c => Theme.usable(c, profile.feature, profile.secureCore)
                                                                   || (plain && c.maintenance))
    readonly property var icons: ["bookmarks", "media-playback-start", "folder-download", "security-high", "applications-games", "go-home", "network-wireless", "applications-internet"]

    function edit(p) {
        profile = p ? Object.assign({}, p)
                    : { id: "", name: "", icon: "bookmarks", country: "", feature: "", secureCore: false,
                        protocol: "", netShield: -1, portForwarding: null }
        nameField.text = profile.name
        fields.contentY = 0
        open()
        nameField.forceActiveFocus()
    }
    // A stored value the list no longer offers stays in it, so the box shows what the profile has.
    function withStored(items, value, name) {
        return !value || items.some(x => x.value === value) ? items
             : items.concat([{ label: qsTr("%1 (nicht verfügbar)").arg(name), value: value }])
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

        TextBox {
            id: nameField
            Layout.fillWidth: true
            placeholderText: qsTr("Name, z. B. Streaming USA")
            onAccepted: dlg.save()
        }

        // scrolls where the window is too low, so the buttons below stay in it
        Flickable {
            id: fields
            Layout.fillWidth: true
            Layout.fillHeight: true
            // The bar stands in the dialog's margin. Taking its width from the texts would be endless
            // work for the layout: a text that then needs one more line changes the dialog's height.
            Layout.rightMargin: -14
            implicitHeight: contentHeight
            contentHeight: fieldCol.implicitHeight
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
            readonly property Item focusItem: Window.activeFocusItem
            onFocusItemChanged: Theme.reveal(fields, focusItem)
            ColumnLayout {
                id: fieldCol
                width: fields.width - 14
                spacing: 14

                Flow {
                    Layout.fillWidth: true
                    spacing: 6
                    Repeater {
                        model: dlg.icons
                        delegate: Pressable {
                            id: iconChoice
                            required property string modelData
                            required property int index
                            readonly property bool selected: dlg.profile.icon === modelData
                            width: 34; height: 34
                            Accessible.role: Accessible.RadioButton
                            Accessible.name: qsTr("Symbol %1").arg(index + 1)
                            Accessible.checkable: true
                            Accessible.checked: selected
                            background: Rectangle {
                                radius: iconChoice.radius
                                color: iconChoice.selected ? Theme.accentSoft : iconChoice.hovered ? Theme.fieldHover : Theme.field
                                border.color: iconChoice.selected ? Theme.accent : "transparent"
                            }
                            Icon { anchors.centerIn: parent; name: iconChoice.modelData; size: 16; color: Theme.accentText }
                            onClicked: dlg.set("icon", modelData)
                        }
                    }
                }

                Divider {}

                SettingRow {
                    title: qsTr("Ziel")
                    DarkCombo {
                        id: countryCombo
                        width: 260
                        readonly property string stored: dlg.profile.country || ""
                        model: dlg.withStored([{ label: qsTr("Schnellstes Land"), value: "" }].concat(dlg.countries.map(c => ({ label: c.name, value: c.code }))),
                                              stored, backend.countryName(stored))
                        currentIndex: model.findIndex(x => x.value === stored)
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
                Warn {
                    visible: !dlg.plain && dlg.countries.length === 0
                    text: dlg.free ? qsTr("Nur mit Plus") : qsTr("Kein Land hat Server mit dieser Kombination.")
                }

                Divider {}
                Text { text: qsTr("Diese Einstellungen setzt das Profil beim Verbinden und sie bleiben danach aktiv."); color: Theme.textMuted; font.pixelSize: 12; wrapMode: Text.WordWrap; Layout.fillWidth: true }

                SettingRow {
                    title: qsTr("Protokoll")
                    DarkCombo {
                        width: 260
                        readonly property string stored: dlg.profile.protocol || ""
                        model: dlg.withStored([{ label: qsTr("Wie eingestellt"), value: "" }].concat(backend.settings.protocols || []),
                                              stored, backend.protocolName(stored))
                        currentIndex: model.findIndex(x => x.value === stored)
                        onActivated: dlg.set("protocol", currentValue)
                    }
                }
                SettingRow {
                    title: "NetShield"
                    Choice { label: qsTr("Wie eingestellt"); selected: !(dlg.profile.netShield >= 0); onPicked: dlg.set("netShield", -1) }
                    Choice { label: qsTr("Aus"); selected: dlg.profile.netShield === 0; onPicked: dlg.set("netShield", 0) }
                    Choice { label: qsTr("Malware"); selected: dlg.profile.netShield === 1; enabled: selected || !dlg.free; onPicked: dlg.set("netShield", 1) }
                    Choice { label: qsTr("Alles"); selected: dlg.profile.netShield === 2; enabled: selected || !dlg.free; onPicked: dlg.set("netShield", 2) }
                }
                SettingRow {
                    title: qsTr("Port Forwarding")
                    Choice { label: qsTr("Wie eingestellt"); selected: dlg.profile.portForwarding !== true && dlg.profile.portForwarding !== false; onPicked: dlg.set("portForwarding", null) }
                    Choice { label: qsTr("An"); selected: dlg.profile.portForwarding === true; enabled: selected || !dlg.free; onPicked: dlg.set("portForwarding", true) }
                    Choice { label: qsTr("Aus"); selected: dlg.profile.portForwarding === false; onPicked: dlg.set("portForwarding", false) }
                }
            }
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
