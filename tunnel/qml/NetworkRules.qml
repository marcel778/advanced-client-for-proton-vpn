// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

// Rules per network: what to do when you join a WLAN, a cable network or a phone's tethering.
ColumnLayout {
    id: rules
    Layout.fillWidth: true
    spacing: 10

    readonly property var net: backend.wifi.network || ({})
    readonly property var list: backend.appConfig.networkRules || []
    readonly property var kinds: [
        { label: qsTr("WLAN"), value: "wifi", icon: "network-wireless" },
        { label: qsTr("Kabel"), value: "ethernet", icon: "network-wired" },
        { label: qsTr("Handy (Tethering)"), value: "mobile", icon: "phone" }
    ]
    readonly property var actions: [
        { label: qsTr("Schnellsten Server verbinden"), value: "connect" },
        { label: qsTr("Profil verbinden"), value: "profile" },
        { label: qsTr("Serverliste verbinden"), value: "list" },
        { label: qsTr("VPN trennen"), value: "disconnect" },
        { label: qsTr("Nichts tun, nicht warnen"), value: "none" }
    ]
    readonly property var targets: actionCombo.currentValue === "profile"
                                   ? backend.profiles.map(p => ({ label: p.name, value: p.id }))
                                   : backend.serverLists.map(l => ({ label: l.name, value: l.id }))

    function kindInfo(kind) { return kinds.find(k => k.value === kind) || kinds[0] }
    function describe(rule) {
        const a = rule.action
        const target = a === "profile" ? (backend.profiles.find(p => p.id === rule.target) || { name: "?" }).name
                     : a === "list" ? (backend.serverLists.find(l => l.id === rule.target) || { name: "?" }).name : ""
        return ({ connect: qsTr("Schnellsten Server verbinden"), profile: qsTr("Profil „%1“ verbinden").arg(target),
                  list: qsTr("Liste „%1“ verbinden").arg(target), disconnect: qsTr("VPN trennen"), none: qsTr("Nichts tun") })[a] || a
    }
    function prefillCurrent() {
        const index = kinds.findIndex(k => k.value === net.kind)
        if (index < 0) return
        kindCombo.currentIndex = index
        nameField.text = net.name || ""
    }

    RowLayout {
        Layout.fillWidth: true
        Heading { text: qsTr("Regeln pro Netzwerk"); Layout.fillWidth: true }
    }
    Note {
        text: qsTr("Beim Betreten eines Netzes macht die App, was hier steht, einmal pro Netzwechsel. Eine Regel für ein bestimmtes Netz geht vor einer für alle Netze dieser Art. Gibt es eine Regel, schweigt der WLAN-Schutz für dieses Netz.")
    }
    Note {
        text: qsTr("In einem offenen WLAN gelten „VPN trennen“ und „Nichts tun“ für ein bestimmtes Netz nur, wenn du die Regel dort angelegt hast. Den Namen kann jeder nachmachen.")
    }

    Repeater {
        model: rules.list
        delegate: ListRow {
            required property var modelData
            text: (modelData.name ? qsTr("%1 „%2“").arg(rules.kindInfo(modelData.kind).label).arg(modelData.name)
                                  : qsTr("%1, alle").arg(rules.kindInfo(modelData.kind).label)) + "  →  " + rules.describe(modelData)
            sub: backend.wifi.rule && backend.wifi.rule.id === modelData.id ? qsTr("Gilt gerade") : ""
            iconName: rules.kindInfo(modelData.kind).icon
            onRemoved: backend.deleteNetworkRule(modelData.id)
        }
    }

    Rectangle {
        Layout.fillWidth: true
        implicitHeight: form.implicitHeight + 24
        radius: 10
        color: Theme.card
        border.color: Theme.cardBorder
        GridLayout {
            id: form
            anchors.fill: parent
            anchors.margins: 12
            columns: 2
            columnSpacing: 10
            rowSpacing: 8
            Text { text: qsTr("Netz"); color: Theme.textMuted; font.pixelSize: 12 }
            RowLayout {
                Layout.fillWidth: true
                spacing: 6
                DarkCombo { id: kindCombo; Accessible.name: qsTr("Netz"); model: rules.kinds; Layout.preferredWidth: 170 }
                TextBox { id: nameField; Layout.fillWidth: true; placeholderText: qsTr("Name, leer = alle dieser Art") }
                AppButton {
                    id: currentButton
                    // only a kind a rule can have (not a bridge or the like, kind "other")
                    visible: rules.kinds.some(k => k.value === rules.net.kind)
                    kind: "ghost"; text: qsTr("Aktuelles"); implicitHeight: 32
                    onClicked: rules.prefillCurrent()
                    NameTip {
                        visible: currentButton.hovered
                        text: rules.net.name ? qsTr("Übernimmt „%1“").arg(rules.net.name) : qsTr("Übernimmt das aktuelle Netz")
                    }
                }
            }
            Note {
                Layout.columnSpan: 2
                visible: kindCombo.currentValue === "ethernet"
                text: qsTr("Bei Kabel steht der Name meist für den Anschluss deines Rechners, nicht für das Netz: Die Regel gilt dann an jeder Netzwerkdose, auch im Hotel oder Büro.")
            }
            Text { text: qsTr("Dann"); color: Theme.textMuted; font.pixelSize: 12 }
            DarkCombo { id: actionCombo; Accessible.name: qsTr("Dann"); model: rules.actions; Layout.fillWidth: true }
            Item {}
            RowLayout {
                Layout.fillWidth: true
                spacing: 6
                DarkCombo {
                    id: targetCombo
                    Accessible.name: actionCombo.displayText
                    visible: actionCombo.currentValue === "profile" || actionCombo.currentValue === "list"
                    model: rules.targets
                    Layout.fillWidth: true
                    displayText: rules.targets.length ? currentText : actionCombo.currentValue === "profile" ? qsTr("Keine Profile") : qsTr("Keine Listen")
                }
                Item { Layout.fillWidth: !targetCombo.visible }
                AppButton {
                    kind: "primary"; iconName: "list-add"; text: qsTr("Hinzufügen"); implicitHeight: 32
                    enabled: !targetCombo.visible || rules.targets.length > 0
                    onClicked: {
                        backend.addNetworkRule(kindCombo.currentValue, nameField.text.trim(), actionCombo.currentValue,
                                               targetCombo.visible ? targetCombo.currentValue : "")
                        nameField.text = ""
                    }
                }
            }
        }
    }
}
