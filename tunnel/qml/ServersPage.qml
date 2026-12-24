// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

// Settings page "Server und Ping": how "Schnellster" picks, ping measurement, own server lists.
SettingsPage {
    id: page
    readonly property var app: backend.appConfig
    readonly property var lat: backend.latency
    readonly property bool canMeasure: backend.status.state === "disconnected" && !backend.status.pausedUntil
    readonly property var countries: backend.countries      // kept: each access to backend converts the whole list
    readonly property var ranked: {
        const ms = lat.countries || {}, names = {}
        for (const country of countries) names[country.code] = country.name
        return Object.keys(ms).map(code => ({ code: code, ms: ms[code], name: names[code] || code }))
                              .sort((a, b) => a.ms - b.ms)
    }
    property bool showAll: false

    // "5 min ago" moves on by itself
    property real now: Date.now()
    Timer { interval: 60000; repeat: true; triggeredOnStart: true; running: page.visible && backend.windowShown; onTriggered: page.now = Date.now() }

    function age(ms) {
        const min = Math.round((page.now - ms) / 60000)
        return min < 1 ? qsTr("gerade eben") : min < 60 ? qsTr("vor %1 min").arg(min)
             : min < 1440 ? qsTr("vor %1 h").arg(Math.round(min / 60)) : qsTr("vor %n Tagen", "", Math.round(min / 1440))
    }

    SettingRow {
        title: qsTr("„Schnellster Server“ wählt nach")
        hint: page.app.fastestBy === "latency"
              ? qsTr("Deinem gemessenen Ping plus der Auslastung. Ohne frische Messung aus diesem Netz und bei Filtern, Profilen und Secure Core gilt Protons Wertung.")
              : qsTr("Protons Wertung aus Auslastung und Entfernung. Für Secure Core gilt immer sie.")
        Choice { label: "Proton"; selected: page.app.fastestBy !== "latency"; onPicked: backend.setAppConfig("fastestBy", "proton") }
        Choice { label: "Ping"; selected: page.app.fastestBy === "latency"; onPicked: backend.setAppConfig("fastestBy", "latency") }
    }
    Divider {}

    RowLayout {
        Layout.fillWidth: true
        spacing: 12
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 2
            Text { text: qsTr("Ping messen"); color: Theme.text; font.pixelSize: 14 }
            Note {
                text: page.lat.running ? qsTr("Pingt %1 % der Server an …").arg(Math.round((page.lat.progress || 0) * 100))
                    : page.lat.time > 0 ? (page.lat.network
                                           ? qsTr("%n von %1 Servern haben geantwortet, %2 im Netz „%3“.", "", page.lat.answered)
                                                 .arg(page.lat.measured).arg(page.age(page.lat.time)).arg(page.lat.network)
                                           : qsTr("%n von %1 Servern haben geantwortet, %2.", "", page.lat.answered)
                                                 .arg(page.lat.measured).arg(page.age(page.lat.time)))
                                          + (page.lat.fresh ? "" : " " + (page.lat.elsewhere ? qsTr("Im jetzigen Netz zählt das nicht.") : qsTr("Veraltet, bitte neu messen.")))
                    : qsTr("Pingt je Land die drei am wenigsten ausgelasteten Server an. Dauert etwa 20 Sekunden.")
            }
        }
        AppButton {
            visible: page.lat.time > 0 && !page.lat.running
            kind: "ghost"; text: qsTr("Löschen"); implicitHeight: 32
            onClicked: backend.clearLatency()
        }
        AppButton {
            kind: "primary"; iconName: "view-refresh"; implicitHeight: 34
            text: page.lat.running ? qsTr("Misst …") : page.lat.time > 0 ? qsTr("Neu messen") : qsTr("Messen")
            busy: page.lat.running === true
            enabled: page.canMeasure && !page.lat.running
            onClicked: backend.measureLatency()
        }
    }
    Rectangle {
        visible: page.lat.running === true
        Layout.fillWidth: true
        implicitHeight: 4
        radius: 2
        color: Theme.field
        Rectangle { width: parent.width * (page.lat.progress || 0); height: parent.height; radius: 2; color: Theme.accent }
    }
    Warn {
        visible: !page.canMeasure && !page.lat.running
        text: qsTr("Messen geht nur ohne VPN-Verbindung: Sonst liefe jeder Ping durch den Tunnel und alle Server wären gleich weit weg.")
    }
    Note { visible: text !== ""; text: page.lat.error || ""; color: Theme.redText }

    GridLayout {
        visible: page.ranked.length > 0
        Layout.fillWidth: true
        columns: 2
        columnSpacing: 10
        rowSpacing: 4
        Repeater {
            model: page.showAll ? page.ranked : page.ranked.slice(0, 10)
            delegate: Rectangle {
                id: lrow
                required property var modelData
                required property int index
                Layout.fillWidth: true
                implicitHeight: 32
                radius: 7
                color: Theme.field
                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 8
                    anchors.rightMargin: 10
                    spacing: 8
                    Text { text: (lrow.index + 1) + "."; color: Theme.textFaint; font.pixelSize: 11; Layout.preferredWidth: 20 }
                    CodeBadge { code: lrow.modelData.code }
                    Text { textFormat: Text.PlainText; text: lrow.modelData.name; color: Theme.text; font.pixelSize: 13; elide: Text.ElideRight; Layout.fillWidth: true }
                    Text {
                        text: Math.round(lrow.modelData.ms) + " ms"
                        color: lrow.modelData.ms < 40 ? Theme.greenText : lrow.modelData.ms < 120 ? Theme.text : Theme.amberText
                        font.pixelSize: 12
                    }
                }
            }
        }
    }
    AppButton {
        visible: page.ranked.length > 10
        kind: "ghost"; implicitHeight: 28
        text: page.showAll ? qsTr("Weniger zeigen") : qsTr("Alle %1 Länder zeigen").arg(page.ranked.length)
        onClicked: page.showAll = !page.showAll
    }

    Divider {}
    RowLayout {
        Layout.fillWidth: true
        Heading { text: qsTr("Eigene Serverlisten"); Layout.fillWidth: true }
        AppButton { kind: "secondary"; iconName: "list-add"; text: qsTr("Neue Liste"); implicitHeight: 32; onClicked: listDialog.edit(null) }
    }
    Note {
        text: (backend.serverLists.length === 0 ? qsTr("Noch keine.") + " " : "")
              + qsTr("Fasse Länder und einzelne Server zusammen, etwa „Nahe und schnell“ mit DE, NL, CH. Verbinden wählt den besten Server der Liste. Du findest die Listen auch unter Profile, im Systembereich und mit „apvc connect liste:NAME“.")
    }
    Repeater {
        model: backend.serverLists
        delegate: ListRow {
            required property var modelData
            text: modelData.name
            sub: modelData.entries.join(", ")
            iconName: modelData.icon || "view-list-details"
            editable: true
            onEdited: listDialog.edit(modelData)
            onRemoved: backend.deleteServerList(modelData.id)
        }
    }
}
