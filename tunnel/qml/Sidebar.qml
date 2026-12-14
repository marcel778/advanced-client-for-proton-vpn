// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

// Left column: search, countries / favorites / recents, and a server page per country.
Rectangle {
    id: side
    color: Theme.sidebar

    property string openCode: ""           // country whose servers are shown
    property int tab: 0                    // 0 countries, 1 favorites, 2 recents, 3 profiles
    property string feature: ""            // "" | p2p | streaming | tor
    property bool secureCore: false
    readonly property bool filtering: feature !== "" || secureCore
    readonly property var featureNames: ({ "": "", p2p: "P2P", streaming: "Streaming", tor: "Tor" })
    // "Secure-Core-P2P" etc., names the active filter in headings
    readonly property string filterLabel: [secureCore ? "Secure-Core" : "", featureNames[feature]].filter(x => x).join("-")
    signal settingsRequested()
    signal profileEditRequested(var profile)
    // measured ping per country and server, if the user measured (Einstellungen → Server und Ping)
    readonly property var pingCountries: backend.latency.fresh ? backend.latency.countries || ({}) : ({})
    readonly property var pingServers: backend.latency.fresh ? backend.latency.servers || ({}) : ({})

    readonly property var countries: backend.countries
    readonly property var favorites: backend.favorites
    readonly property var status: backend.status
    readonly property var openCountry: openCode ? countries.find(c => c.code === openCode) || null : null

    // A click on a country opens its server page at once, so the second click
    // of a double click would land on whatever lies there now (a server row,
    // the back button). For the length of a double click the sidebar ignores
    // clicks; see clickBlocker at the end.
    property bool justOpened: false
    Timer { id: justOpenedTimer; interval: Application.styleHints.mouseDoubleClickInterval; onTriggered: side.justOpened = false }

    // The lists show ListModels that are updated in place (Theme.syncModel), so
    // new server loads don't reset them and throw the user back to the top.
    readonly property var filteredCountries: filtered()
    // depends on the countries too, so loads refresh with the server list
    readonly property var openServers: { countries; return side && side.serverList ? side.serverList(openCode) : [] }
    onFilteredCountriesChanged: Theme.syncModel(countryModel, filteredCountries, "code")
    onOpenServersChanged: Theme.syncModel(serverModel, openServers, "name")
    Component.onCompleted: {
        Theme.syncModel(countryModel, filteredCountries, "code")
        Theme.syncModel(serverModel, openServers, "name")
    }
    ListModel { id: countryModel }
    ListModel { id: serverModel }

    function filtered() {
        const q = search.text.trim().toLowerCase()
        let list = countries
        if (tab === 1) list = favorites.map(code => countries.find(c => c.code === code)).filter(c => c)
        if (tab === 2) list = (backend.appConfig.recents || []).map(code => countries.find(c => c.code === code)).filter(c => c)
        if (feature) list = list.filter(c => c[feature])
        if (secureCore) list = list.filter(c => c.secureCore)
        if (q) list = list.filter(c => c.name.toLowerCase().includes(q) || c.code.toLowerCase() === q)
        return list
    }

    function serverList(code) {
        let list = code ? backend.servers(code) : []
        if (feature) list = list.filter(s => s[feature])
        if (secureCore) list = list.filter(s => s.secureCore)
        return list
    }

    // connect to a country, honouring the feature filter
    function connectTo(code) {
        if (filtering) backend.connectBest(code, feature, secureCore)
        else backend.connectCountry(code)
    }

    function profileText(p) {
        const parts = []
        if (p.country) {
            const c = countries.find(x => x.code === p.country)
            parts.push(c ? c.name : p.country)
        } else {
            parts.push(qsTr("Schnellstes Land"))
        }
        if (p.secureCore) parts.push("Secure Core")
        if (p.feature) parts.push(featureNames[p.feature])
        if (p.portForwarding === true) parts.push(qsTr("Port Forwarding"))
        if (p.netShield >= 0 && p.netShield !== undefined) parts.push([qsTr("NetShield aus"), qsTr("NetShield: Malware"), qsTr("NetShield: alles")][p.netShield])
        if (p.protocol) {
            const proto = (backend.settings.protocols || []).find(x => x.value === p.protocol)
            parts.push(proto ? proto.label : p.protocol)
        }
        return parts.join(" · ")
    }

    Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: Theme.line }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 12
        anchors.rightMargin: 13
        spacing: 8

        // ---------- country list page ----------
        ColumnLayout {
            visible: side.openCode === ""
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: 8

            TextField {
                id: search
                visible: side.tab !== 3
                Layout.fillWidth: true
                placeholderText: qsTr("Land suchen")
                placeholderTextColor: Theme.textFaint
                color: Theme.text
                leftPadding: 34
                font.pixelSize: 13
                background: Rectangle {
                    radius: Theme.radius
                    color: Theme.field
                    border.color: search.activeFocus ? Theme.accent : "transparent"
                    implicitHeight: 36
                }
                Icon { name: "edit-find"; size: 16; color: Theme.textMuted; x: 11; anchors.verticalCenter: parent.verticalCenter }
            }

            Rectangle {
                Layout.fillWidth: true
                implicitHeight: 32
                radius: Theme.radius
                color: Theme.field
                RowLayout {
                    anchors.fill: parent
                    anchors.margins: 3
                    spacing: 3
                    Repeater {
                        model: [qsTr("Länder"), qsTr("Favoriten"), qsTr("Zuletzt"), qsTr("Profile")]
                        delegate: Rectangle {
                            required property string modelData
                            required property int index
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            radius: 6
                            color: side.tab === index ? "#3a3a4a" : tabArea.containsMouse ? Theme.fieldHover : "transparent"
                            Text { anchors.centerIn: parent; text: parent.modelData; color: side.tab === parent.index ? "#ffffff" : Theme.textMuted; font.pixelSize: 12 }
                            MouseArea { id: tabArea; anchors.fill: parent; hoverEnabled: true; onClicked: side.tab = parent.index }
                        }
                    }
                }
            }

            // feature filter: P2P / Streaming / Tor and Secure Core
            Flow {
                visible: side.tab !== 3
                Layout.fillWidth: true
                spacing: 5
                component FilterChip: Rectangle {
                    id: fchip
                    property string label
                    property string iconName: ""
                    property bool selected
                    signal picked()
                    implicitWidth: fRow.implicitWidth + 16
                    implicitHeight: 26
                    radius: 13
                    color: selected ? Theme.accentSoft : fArea.containsMouse ? Theme.fieldHover : "transparent"
                    border.color: selected ? Theme.accent : Theme.cardBorder
                    Row {
                        id: fRow
                        anchors.centerIn: parent
                        spacing: 4
                        Icon { visible: fchip.iconName !== ""; name: fchip.iconName; size: 12; color: fchip.selected ? Theme.accentText : Theme.textMuted; anchors.verticalCenter: parent.verticalCenter }
                        Text { text: fchip.label; color: fchip.selected ? Theme.accentText : Theme.textMuted; font.pixelSize: 11; anchors.verticalCenter: parent.verticalCenter }
                    }
                    MouseArea { id: fArea; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: fchip.picked() }
                }
                FilterChip { label: qsTr("Alle"); selected: side.feature === ""; onPicked: side.feature = "" }
                FilterChip { label: "P2P"; selected: side.feature === "p2p"; onPicked: side.feature = side.feature === "p2p" ? "" : "p2p" }
                FilterChip { label: "Streaming"; selected: side.feature === "streaming"; onPicked: side.feature = side.feature === "streaming" ? "" : "streaming" }
                FilterChip { label: "Tor"; selected: side.feature === "tor"; onPicked: side.feature = side.feature === "tor" ? "" : "tor" }
                FilterChip { label: "Secure Core"; iconName: "security-high"; selected: side.secureCore; onPicked: side.secureCore = !side.secureCore }
            }

            Text {
                visible: side.tab !== 3
                text: side.tab === 0 ? (side.filtering ? qsTr("%1-Länder · %2").arg(side.filterLabel).arg(list.count) : qsTr("Alle Länder · %1").arg(side.countries.length))
                    : side.tab === 1 ? qsTr("Deine Favoriten") : qsTr("Zuletzt verbunden")
                color: Theme.textFaint
                font.pixelSize: 11
                Layout.topMargin: 2
                Layout.leftMargin: 2
            }

            // ---------- profiles ----------
            ListView {
                id: profileList
                visible: side.tab === 3
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                spacing: 6
                model: backend.profiles
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                header: Text {
                    width: profileList.width
                    text: qsTr("Ein Klick verbindet mit Ziel und Einstellungen des Profils.")
                    color: Theme.textFaint; font.pixelSize: 11; wrapMode: Text.WordWrap
                    bottomPadding: 8; leftPadding: 2
                }
                delegate: Rectangle {
                    id: prow
                    required property var modelData
                    width: ListView.view.width - 4
                    height: 58
                    radius: 9
                    readonly property bool hovered: prowHover.hovered
                    color: hovered ? Theme.rowHover : Theme.field
                    HoverHandler { id: prowHover }
                    MouseArea { id: pArea; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: backend.connectProfile(prow.modelData.id) }
                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 10
                        anchors.rightMargin: 8
                        spacing: 10
                        Rectangle {
                            width: 32; height: 32; radius: 8; color: Theme.accentSoft
                            Icon { anchors.centerIn: parent; name: prow.modelData.icon || "bookmarks"; size: 16; color: Theme.accentText }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 1
                            Text { text: prow.modelData.name; color: Theme.text; font.pixelSize: 13; elide: Text.ElideRight; Layout.fillWidth: true }
                            Text { text: side.profileText(prow.modelData); color: Theme.textFaint; font.pixelSize: 11; elide: Text.ElideRight; Layout.fillWidth: true }
                        }
                        AppButton {
                            opacity: prow.hovered ? 1 : 0
                            enabled: prow.hovered
                            kind: "ghost"; iconName: "document-edit"; implicitHeight: 28; leftPadding: 5; rightPadding: 5
                            onClicked: side.profileEditRequested(prow.modelData)
                            ToolTip.visible: hovered; ToolTip.text: qsTr("Profil bearbeiten")
                        }
                        // connect: a round play button, filled while the card is hovered
                        Rectangle {
                            implicitWidth: 28; implicitHeight: 28; radius: 14
                            color: prow.hovered ? Theme.accent : Theme.accentSoft
                            Behavior on color { ColorAnimation { duration: 120 } }
                            Icon { anchors.centerIn: parent; anchors.horizontalCenterOffset: 1; name: "media-playback-start"; size: 12; color: prow.hovered ? "#ffffff" : Theme.accentText }
                        }
                    }
                }
                footer: Column {
                    width: profileList.width - 4
                    spacing: 6
                    topPadding: 10
                    AppButton {
                        width: parent.width
                        kind: "secondary"; iconName: "list-add"; text: qsTr("Neues Profil"); implicitHeight: 36
                        onClicked: side.profileEditRequested(null)
                    }
                    Text {
                        text: qsTr("Serverlisten")
                        color: Theme.textMuted; font.pixelSize: 12
                        topPadding: 12; leftPadding: 2
                    }
                    Text {
                        visible: backend.serverLists.length === 0
                        width: parent.width
                        text: qsTr("Eigene Gruppen aus Ländern und Servern. Ein Klick verbindet mit dem besten Server der Liste.")
                        color: Theme.textFaint; font.pixelSize: 11; wrapMode: Text.WordWrap; leftPadding: 2
                    }
                    Repeater {
                        model: backend.serverLists
                        delegate: Rectangle {
                            id: lrow
                            required property var modelData
                            width: parent.width
                            height: 46
                            radius: 9
                            readonly property bool hovered: lrowHover.hovered
                            readonly property bool active: side.status.state !== "disconnected"
                                && modelData.entries.some(e => e === side.status.countryCode || e === side.status.server)
                            color: hovered ? Theme.rowHover : Theme.field
                            HoverHandler { id: lrowHover }
                            MouseArea { anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: backend.connectList(lrow.modelData.id) }
                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: 10
                                anchors.rightMargin: 8
                                spacing: 10
                                Icon { name: lrow.modelData.icon || "view-list-details"; size: 16; color: lrow.active ? Theme.greenText : Theme.accentText }
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 0
                                    Text { text: lrow.modelData.name; color: Theme.text; font.pixelSize: 13; elide: Text.ElideRight; Layout.fillWidth: true }
                                    Text { text: lrow.modelData.entries.join(", "); color: Theme.textFaint; font.pixelSize: 11; elide: Text.ElideRight; Layout.fillWidth: true }
                                }
                                AppButton {
                                    opacity: lrow.hovered ? 1 : 0
                                    enabled: lrow.hovered
                                    kind: "ghost"; iconName: "document-edit"; implicitHeight: 28; leftPadding: 5; rightPadding: 5
                                    onClicked: listDialog.edit(lrow.modelData)
                                    ToolTip.visible: hovered; ToolTip.text: qsTr("Liste bearbeiten")
                                }
                                Rectangle {
                                    implicitWidth: 26; implicitHeight: 26; radius: 13
                                    color: lrow.hovered ? Theme.accent : Theme.accentSoft
                                    Icon { anchors.centerIn: parent; anchors.horizontalCenterOffset: 1; name: "media-playback-start"; size: 11; color: lrow.hovered ? "#ffffff" : Theme.accentText }
                                }
                            }
                        }
                    }
                    AppButton {
                        width: parent.width
                        kind: "ghost"; iconName: "list-add"; text: qsTr("Neue Serverliste"); implicitHeight: 34
                        onClicked: listDialog.edit(null)
                    }
                }
            }

            ListView {
                id: list
                visible: side.tab !== 3
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                spacing: 1
                model: countryModel
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

                delegate: Rectangle {
                    id: row
                    required property var model
                    readonly property var modelData: model
                    readonly property bool active: side.status.state !== "disconnected" && side.status.countryCode === modelData.code
                    readonly property bool fav: side.favorites.indexOf(modelData.code) >= 0
                    width: ListView.view.width - 4
                    height: 44
                    radius: 7
                    // one hover state for the whole row: child MouseAreas (star, connect)
                    // can't take it away, so nothing toggles back and forth under the mouse
                    readonly property bool hovered: rowHover.hovered
                    color: active ? Theme.greenBg : hovered ? Theme.rowHover : "transparent"
                    HoverHandler { id: rowHover }

                    MouseArea {
                        id: rowArea
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            side.openCode = row.modelData.code
                            side.justOpened = true
                            justOpenedTimer.restart()
                        }
                    }

                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 8
                        anchors.rightMargin: 8
                        spacing: 9
                        CodeBadge { code: row.modelData.code; active: row.active }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 0
                            Text { text: row.modelData.name; color: row.modelData.locked ? Theme.textMuted : Theme.text; font.pixelSize: 13; elide: Text.ElideRight; Layout.fillWidth: true }
                            Text {
                                // with a measured ping, the ping replaces the number of cities
                                text: row.modelData.locked ? qsTr("Nur mit Plus")
                                    : side.pingCountries[row.modelData.code] !== undefined
                                      ? qsTr("%n Server · %1 ms", "", row.modelData.count).arg(Math.round(side.pingCountries[row.modelData.code]))
                                      : qsTr("%n Städte", "", row.modelData.cities) + " · " + qsTr("%n Server", "", row.modelData.count)
                                color: Theme.textFaint; font.pixelSize: 11
                                elide: Text.ElideRight; Layout.fillWidth: true
                            }
                        }
                        // star, connect button on hover, load otherwise
                        Icon {
                            // keeps its place when hidden, so the row's layout never shifts
                            opacity: row.fav || row.hovered ? 1 : 0
                            name: row.fav ? "starred" : "non-starred-symbolic"
                            color: row.fav ? Theme.amber : Theme.textMuted
                            size: 16
                            MouseArea { id: starArea; anchors.fill: parent; anchors.margins: -4; hoverEnabled: true; onClicked: backend.toggleFavorite(row.modelData.code) }
                        }
                        Item {
                            implicitWidth: 64
                            implicitHeight: 26
                            LoadBar {
                                anchors.right: parent.right
                                anchors.verticalCenter: parent.verticalCenter
                                load: row.modelData.load
                                visible: !row.hovered || row.modelData.locked
                            }
                            Rectangle {
                                anchors.fill: parent
                                radius: 6
                                visible: row.hovered && !row.modelData.locked
                                color: goArea.containsMouse ? Theme.accentHover : Theme.accent
                                Text { anchors.centerIn: parent; text: row.active ? qsTr("Aktiv") : qsTr("Verbinden"); color: "#fff"; font.pixelSize: 11 }
                                MouseArea { id: goArea; anchors.fill: parent; hoverEnabled: true; onClicked: side.connectTo(row.modelData.code) }
                            }
                        }
                    }
                }

                Text {
                    anchors.centerIn: parent
                    width: parent.width - 30
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.WordWrap
                    visible: list.count === 0
                    color: Theme.textMuted
                    font.pixelSize: 12
                    text: search.text ? qsTr("Kein Land gefunden.")
                        : side.filtering && side.tab === 0 ? qsTr("Kein Land hat Server mit dieser Kombination.")
                        : side.tab === 1 ? qsTr("Markiere Länder mit dem Stern, dann erscheinen sie hier.")
                        : side.tab === 2 ? qsTr("Hier stehen die Länder, mit denen du zuletzt verbunden warst.")
                        : qsTr("Serverliste wird geladen …")
                }
            }
        }

        // ---------- server page of one country ----------
        ColumnLayout {
            visible: side.openCode !== ""
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: 10

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                AppButton { kind: "ghost"; iconName: "go-previous"; implicitHeight: 32; leftPadding: 6; rightPadding: 6; onClicked: side.openCode = "" }
                CodeBadge { code: side.openCode; active: side.status.state !== "disconnected" && side.status.countryCode === side.openCode }
                Text { text: side.openCountry ? side.openCountry.name : ""; color: Theme.text; font.pixelSize: 16; elide: Text.ElideRight; Layout.fillWidth: true }
                Icon {
                    readonly property bool fav: side.favorites.indexOf(side.openCode) >= 0
                    name: fav ? "starred" : "non-starred-symbolic"
                    color: fav ? Theme.amber : Theme.textMuted
                    size: 18
                    MouseArea { anchors.fill: parent; anchors.margins: -5; onClicked: backend.toggleFavorite(side.openCode) }
                }
            }

            AppButton {
                Layout.fillWidth: true
                kind: "primary"
                iconName: "network-connect"
                text: side.filtering ? qsTr("Schnellsten %1-Server").arg(side.filterLabel)
                                     : qsTr("Schnellsten Server verbinden")
                enabled: side.openCountry && !side.openCountry.locked
                onClicked: side.connectTo(side.openCode)
            }

            ListView {
                id: serverList
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                spacing: 1
                model: serverModel
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                section.property: "city"
                section.delegate: Text {
                    required property string section
                    text: section
                    color: Theme.textFaint
                    font.pixelSize: 11
                    topPadding: 10
                    bottomPadding: 4
                    leftPadding: 4
                }

                delegate: Rectangle {
                    id: srow
                    required property var model
                    readonly property var modelData: model
                    readonly property bool active: side.status.state !== "disconnected" && side.status.server === modelData.name
                    readonly property bool usable: modelData.enabled && !modelData.locked
                    width: ListView.view.width - 4
                    height: 36
                    radius: 7
                    color: active ? Theme.greenBg : sArea.containsMouse && usable ? Theme.rowHover : "transparent"

                    MouseArea {
                        id: sArea
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: srow.usable ? Qt.PointingHandCursor : Qt.ArrowCursor
                        onClicked: if (srow.usable) backend.connectServer(srow.modelData.name)
                    }
                    ToolTip.visible: sArea.containsMouse && !srow.usable
                    ToolTip.text: srow.modelData.locked ? qsTr("Nur mit Plus") : qsTr("In Wartung")

                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 8
                        anchors.rightMargin: 8
                        spacing: 6
                        Text {
                            text: srow.modelData.name
                            color: srow.usable ? Theme.text : Theme.textFaint
                            font.pixelSize: 13
                            Layout.fillWidth: true
                            elide: Text.ElideRight
                        }
                        component Tag: Rectangle {
                            property string label
                            implicitWidth: tagText.implicitWidth + 10
                            implicitHeight: 17
                            radius: 4
                            color: "#2c2c3a"
                            Text { id: tagText; anchors.centerIn: parent; text: parent.label; color: Theme.textMuted; font.pixelSize: 10 }
                        }
                        Tag { visible: srow.modelData.p2p; label: "P2P" }
                        Tag { visible: srow.modelData.tor; label: "Tor" }
                        Tag { visible: srow.modelData.streaming; label: "Stream" }
                        Icon { visible: srow.modelData.locked; name: "lock"; size: 14; color: Theme.textFaint }
                        Icon { visible: srow.modelData.maintenance && !srow.modelData.locked; name: "tools"; size: 14; color: Theme.textFaint }
                        Text {
                            visible: srow.usable && side.pingServers[srow.modelData.name] !== undefined
                            text: Math.round(side.pingServers[srow.modelData.name] || 0) + " ms"
                            color: Theme.textFaint; font.pixelSize: 11
                        }
                        Text { visible: srow.usable; text: srow.modelData.load + " %"; color: Theme.textMuted; font.pixelSize: 11; Layout.preferredWidth: 32; horizontalAlignment: Text.AlignRight }
                        LoadBar { visible: srow.usable; load: srow.modelData.load; width: 28 }
                    }
                }
            }
        }

        // ---------- account footer ----------
        Rectangle { Layout.fillWidth: true; height: 1; color: Theme.line }
        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            Rectangle {
                width: 30; height: 30; radius: 15
                color: Theme.accentSoft
                Text { anchors.centerIn: parent; text: (backend.account.name || "?").charAt(0).toUpperCase(); color: Theme.accentText; font.pixelSize: 13 }
            }
            ColumnLayout {
                spacing: 0
                Layout.fillWidth: true
                Text { text: backend.account.name; color: Theme.text; font.pixelSize: 12; elide: Text.ElideRight; Layout.fillWidth: true }
                Text { text: backend.account.plan ? qsTr("Tarif %1").arg(backend.account.plan) : ""; color: Theme.textFaint; font.pixelSize: 11 }
            }
            AppButton { kind: "ghost"; iconName: "configure"; implicitHeight: 32; leftPadding: 7; rightPadding: 7; onClicked: side.settingsRequested(); ToolTip.visible: hovered; ToolTip.text: qsTr("Einstellungen") }
        }
    }

    // swallows clicks right after a country was opened (see justOpened)
    MouseArea {
        id: clickBlocker
        anchors.fill: parent
        z: 100
        enabled: side.justOpened
        acceptedButtons: Qt.AllButtons
    }
}
