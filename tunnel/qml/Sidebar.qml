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
    // choosing the server or country in use again would only cut the connection
    readonly property bool busyOrUp: up || status.state === "connecting"
    // the marked row says how the connection is, in the colours of the status card
    readonly property bool up: status.state === "connected"
    readonly property bool failed: status.state === "error" && !(status.reconnectAt > 0)
    readonly property color activeColor: up ? Theme.greenBg : failed ? Theme.redBg : Theme.amberBg
    readonly property color activeText: up ? Theme.greenText : failed ? Theme.redText : Theme.amberText

    // the countries of the tab, and those of them with a server for the filters
    readonly property var listed: tab === 1 ? withCodes(favorites) : tab === 2 ? withCodes(backend.appConfig.recents || []) : countries
    readonly property var fitting: filtering ? listed.filter(usable) : listed
    // the name of what the big button looks for, and whether there is one at all
    readonly property string fastestText: filtering ? qsTr("Schnellsten %1-Server").arg(filterLabel) : ""
    readonly property bool canConnect: !filtering || countries.some(usable)

    // The lists show ListModels that are updated in place (Theme.syncModel), so
    // new server loads don't reset them and throw the user back to the top.
    readonly property var filteredCountries: found()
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

    function usable(country) { return Theme.usable(country, feature, secureCore) }
    function withCodes(codes) { return codes.map(code => countries.find(c => c.code === code)).filter(c => c) }

    // "osterreich" finds Österreich and "grossbritannien" Großbritannien: in capitals, ß is SS
    function fold(text) { return text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toUpperCase() }
    function found() {
        const q = fold(search.text.trim())
        return q ? fitting.filter(c => fold(c.name).includes(q) || c.code === q) : fitting
    }

    function serverList(code) {
        let list = code ? JSON.parse(backend.servers(code)) : []
        if (feature) list = list.filter(s => s[feature])
        if (secureCore) list = list.filter(s => s.secureCore)
        return list
    }

    // Connects to a country, or to the fastest server anywhere (""). With a filter on, only to
    // a server that fits it: the big buttons and the map come through here too.
    function connectTo(code) {
        if (filtering) backend.connectBest(code, feature, secureCore)
        else if (code) backend.connectCountry(code)
        else backend.quickConnect()
    }

    // Between the country list and a country's server page. The keyboard goes along.
    function openPage(code, byKeyboard) {
        openCode = code
        if (byKeyboard) (usable(openCountry) ? fastestButton : backButton).forceActiveFocus(Qt.TabFocusReason)
    }
    function closePage(byKeyboard) {
        openCode = ""
        if (byKeyboard) list.enter()
    }

    function profileText(p) {
        const parts = []
        if (p.country) {
            const c = countries.find(x => x.code === p.country)
            parts.push(c ? c.name : backend.countryName(p.country))
        } else {
            parts.push(qsTr("Schnellstes Land"))
        }
        if (p.secureCore) parts.push("Secure Core")
        if (p.feature) parts.push(featureNames[p.feature])
        if (p.portForwarding === true) parts.push(qsTr("Port Forwarding"))
        if (p.netShield >= 0 && p.netShield !== undefined) parts.push([qsTr("NetShield aus"), qsTr("NetShield: Malware"), qsTr("NetShield: alles")][p.netShield])
        if (p.protocol) {
            const proto = (backend.settings.protocols || []).find(x => x.value === p.protocol)
            parts.push(proto ? proto.label : backend.protocolName(p.protocol))
        }
        return parts.join(" · ")
    }

    // in the middle of a list that has no rows
    component EmptyNote: Text {
        anchors.centerIn: parent
        width: parent.width - 30
        horizontalAlignment: Text.AlignHCenter
        wrapMode: Text.WordWrap
        color: Theme.textMuted
        font.pixelSize: 12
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
                enabled: visible        // else text typed on another page would go into it
                Layout.fillWidth: true
                placeholderText: qsTr("Land suchen")
                Accessible.name: placeholderText
                Keys.onDownPressed: list.enter()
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
                        delegate: PageTab {
                            id: tabButton
                            required property string modelData
                            required property int index
                            selected: side.tab === index
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            radius: 6
                            text: modelData
                            background: Rectangle { radius: tabButton.radius; color: tabButton.selected ? "#3a3a4a" : tabButton.hovered ? Theme.fieldHover : "transparent" }
                            Text { anchors.centerIn: parent; text: tabButton.text; color: tabButton.selected ? "#ffffff" : Theme.textMuted; font.pixelSize: 12 }
                            onClicked: side.tab = index
                        }
                    }
                }
            }

            // feature filter: P2P / Streaming / Tor and Secure Core
            Flow {
                visible: side.tab !== 3
                Layout.fillWidth: true
                spacing: 5
                component FilterChip: Pressable {
                    id: fchip
                    property string iconName: ""
                    property bool selected
                    implicitWidth: fRow.implicitWidth + 16
                    implicitHeight: 26
                    radius: 13
                    background: Rectangle {
                        radius: fchip.radius
                        color: fchip.selected ? Theme.accentSoft : fchip.hovered ? Theme.fieldHover : "transparent"
                        border.color: fchip.selected ? Theme.accent : Theme.cardBorder
                    }
                    Accessible.checkable: true
                    Accessible.checked: selected
                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                    Row {
                        id: fRow
                        anchors.centerIn: parent
                        spacing: 4
                        Icon { visible: fchip.iconName !== ""; name: fchip.iconName; size: 12; color: fchip.selected ? Theme.accentText : Theme.textMuted; anchors.verticalCenter: parent.verticalCenter }
                        Text { text: fchip.text; color: fchip.selected ? Theme.accentText : Theme.textMuted; font.pixelSize: 11; anchors.verticalCenter: parent.verticalCenter }
                    }
                }
                FilterChip { text: qsTr("Alle"); selected: side.feature === ""; onClicked: side.feature = "" }
                FilterChip { text: "P2P"; selected: side.feature === "p2p"; onClicked: side.feature = side.feature === "p2p" ? "" : "p2p" }
                FilterChip { text: "Streaming"; selected: side.feature === "streaming"; onClicked: side.feature = side.feature === "streaming" ? "" : "streaming" }
                FilterChip { text: "Tor"; selected: side.feature === "tor"; onClicked: side.feature = side.feature === "tor" ? "" : "tor" }
                FilterChip { text: "Secure Core"; iconName: "security-high"; selected: side.secureCore; onClicked: side.secureCore = !side.secureCore }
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
            RowList {
                id: profileList
                visible: side.tab === 3
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: 6
                model: backend.profiles
                header: Text {
                    width: profileList.width
                    text: qsTr("Ein Klick verbindet mit Ziel und Einstellungen des Profils.")
                    color: Theme.textFaint; font.pixelSize: 11; wrapMode: Text.WordWrap
                    bottomPadding: 8; leftPadding: 2
                }
                delegate: ListEntry {
                    id: prow
                    required property var modelData
                    width: ListView.view.width - 4
                    height: Math.max(58, about.implicitHeight + 16)
                    radius: 9
                    text: modelData.name
                    Accessible.description: side.profileText(modelData)
                    color: lit ? Theme.rowHover : Theme.field
                    onClicked: { rest(); backend.connectProfile(modelData.id) }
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
                            id: about
                            Layout.fillWidth: true
                            spacing: 1
                            Text { textFormat: Text.PlainText; text: prow.text; color: Theme.text; font.pixelSize: 13; elide: Text.ElideRight; Layout.fillWidth: true }
                            Text { textFormat: Text.PlainText; text: side.profileText(prow.modelData); color: Theme.textFaint; font.pixelSize: 11; wrapMode: Text.WordWrap; Layout.fillWidth: true }
                        }
                        AppButton {
                            opacity: prow.lit ? 1 : 0
                            enabled: prow.lit
                            focusPolicy: Qt.TabFocus
                            kind: "ghost"; iconName: "document-edit"; implicitHeight: 28; leftPadding: 5; rightPadding: 5
                            onClicked: side.profileEditRequested(prow.modelData)
                            ToolTip.visible: hovered; ToolTip.text: qsTr("Profil bearbeiten")
                        }
                        // connect: a round play button, filled while the card is hovered
                        Rectangle {
                            implicitWidth: 28; implicitHeight: 28; radius: 14
                            color: prow.lit ? Theme.accent : Theme.accentSoft
                            Behavior on color { ColorAnimation { duration: 120 } }
                            Icon { anchors.centerIn: parent; anchors.horizontalCenterOffset: 1; name: "media-playback-start"; size: 12; color: prow.lit ? "#ffffff" : Theme.accentText }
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
                        delegate: ListEntry {
                            id: lrow
                            required property var modelData
                            width: parent.width
                            height: 46
                            radius: 9
                            text: modelData.name
                            Accessible.description: modelData.entries.join(", ")
                            readonly property bool active: side.status.state !== "disconnected"
                                && modelData.entries.some(e => e === side.status.countryCode || e === side.status.server)
                            color: lit ? Theme.rowHover : Theme.field
                            onClicked: { rest(); backend.connectList(modelData.id) }
                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: 10
                                anchors.rightMargin: 8
                                spacing: 10
                                Icon { name: lrow.modelData.icon || "view-list-details"; size: 16; color: lrow.active ? side.activeText : Theme.accentText }
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 0
                                    Text { textFormat: Text.PlainText; text: lrow.text; color: Theme.text; font.pixelSize: 13; elide: Text.ElideRight; Layout.fillWidth: true }
                                    Text { textFormat: Text.PlainText; text: lrow.modelData.entries.join(", "); color: Theme.textFaint; font.pixelSize: 11; elide: Text.ElideRight; Layout.fillWidth: true }
                                }
                                AppButton {
                                    opacity: lrow.lit || activeFocus ? 1 : 0
                                    enabled: opacity > 0
                                    focusPolicy: Qt.TabFocus
                                    kind: "ghost"; iconName: "document-edit"; implicitHeight: 28; leftPadding: 5; rightPadding: 5
                                    onClicked: listDialog.edit(lrow.modelData)
                                    ToolTip.visible: hovered; ToolTip.text: qsTr("Liste bearbeiten")
                                }
                                Rectangle {
                                    implicitWidth: 26; implicitHeight: 26; radius: 13
                                    color: lrow.lit ? Theme.accent : Theme.accentSoft
                                    Icon { anchors.centerIn: parent; anchors.horizontalCenterOffset: 1; name: "media-playback-start"; size: 11; color: lrow.lit ? "#ffffff" : Theme.accentText }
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

            RowList {
                id: list
                visible: side.tab !== 3
                Layout.fillWidth: true
                Layout.fillHeight: true
                model: countryModel

                delegate: ListEntry {
                    id: row
                    required property var model
                    readonly property var modelData: model
                    readonly property bool active: side.status.state !== "disconnected" && side.status.countryCode === modelData.code
                    // with a filter on, the button looks for a server that fits it
                    readonly property bool usable: side.usable(modelData)
                    readonly property bool inUse: active && side.busyOrUp && !side.filtering
                    width: ListView.view.width - 4
                    height: 44
                    text: modelData.name
                    Accessible.description: summary.text
                    color: active ? side.activeColor : lit ? Theme.rowHover : "transparent"
                    onClicked: side.openPage(modelData.code, marked)

                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 8
                        anchors.rightMargin: 8
                        spacing: 9
                        CodeBadge { code: row.modelData.code; active: row.active && side.up }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 0
                            Text { textFormat: Text.PlainText; text: row.text; color: row.usable ? Theme.text : Theme.textMuted; font.pixelSize: 13; elide: Text.ElideRight; Layout.fillWidth: true }
                            Text {
                                id: summary
                                // with a measured ping, the ping replaces the number of cities
                                // || 0: a row that is about to go is translated without its data
                                text: !row.usable ? (row.modelData.maintenance ? qsTr("In Wartung") : qsTr("Nur mit Plus"))
                                    : side.pingCountries[row.modelData.code] !== undefined
                                      ? qsTr("%n Server · %1 ms", "", row.modelData.count || 0).arg(Math.round(side.pingCountries[row.modelData.code]))
                                      : qsTr("%n Städte", "", row.modelData.cities || 0) + " · " + qsTr("%n Server", "", row.modelData.count || 0)
                                color: Theme.textFaint; font.pixelSize: 11
                                elide: Text.ElideRight; Layout.fillWidth: true
                            }
                        }
                        // star, connect button on hover, load otherwise
                        Star {
                            Layout.margins: -4      // as wide as its icon
                            // keeps its place when hidden, so the row's layout never shifts
                            opacity: fav || row.lit ? 1 : 0
                            tabStop: row.lit
                            country: row.modelData
                        }
                        Item {
                            implicitWidth: 64
                            implicitHeight: 26
                            LoadBar {
                                anchors.right: parent.right
                                anchors.verticalCenter: parent.verticalCenter
                                load: row.modelData.load
                                visible: !row.lit || !row.usable
                            }
                            Pressable {
                                id: goButton
                                anchors.fill: parent
                                radius: 6
                                visible: row.lit && row.usable
                                text: row.inUse ? qsTr("Aktiv") : qsTr("Verbinden")
                                background: Rectangle { radius: goButton.radius; color: goButton.hovered ? Theme.accentHover : Theme.accent }
                                Text { anchors.centerIn: parent; text: goButton.text; color: "#fff"; font.pixelSize: 11 }
                                onClicked: if (!row.inUse) side.connectTo(row.modelData.code)
                            }
                        }
                    }
                }

                EmptyNote {
                    visible: list.count === 0
                    text: side.listed.length > 0 && side.fitting.length === 0
                          ? (backend.account.tier > 0 ? qsTr("Kein Land hat Server mit dieser Kombination.") : qsTr("Nur mit Plus"))
                        : search.text ? qsTr("Kein Land gefunden.")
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
            Keys.onEscapePressed: side.closePage(true)

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                AppButton { id: backButton; kind: "ghost"; iconName: "go-previous"; Accessible.name: qsTr("Zurück"); implicitHeight: 32; leftPadding: 6; rightPadding: 6; onClicked: side.closePage(marked) }
                CodeBadge { code: side.openCode; active: side.up && side.status.countryCode === side.openCode }
                Text { textFormat: Text.PlainText; text: side.openCountry ? side.openCountry.name : ""; color: Theme.text; font.pixelSize: 16; elide: Text.ElideRight; Layout.fillWidth: true }
                Star { Layout.margins: -4; size: 18; country: side.openCountry || ({}) }
            }

            AppButton {
                id: fastestButton
                Layout.fillWidth: true
                kind: "primary"
                iconName: "network-connect"
                text: side.fastestText || qsTr("Schnellsten Server verbinden")
                enabled: side.openCountry && side.usable(side.openCountry)
                // it stays where it is while the VPN connects, unlike the big button of the main view
                onClicked: { rest(); side.connectTo(side.openCode) }
            }

            RowList {
                id: serverList
                Layout.fillWidth: true
                Layout.fillHeight: true
                model: serverModel
                section.property: "city"
                section.delegate: Text {
                    textFormat: Text.PlainText
                    required property string section
                    text: section
                    color: Theme.textFaint
                    font.pixelSize: 11
                    topPadding: 10
                    bottomPadding: 4
                    leftPadding: 4
                }

                delegate: ListEntry {
                    id: srow
                    required property var model
                    readonly property var modelData: model
                    readonly property bool active: side.status.state !== "disconnected" && side.status.server === modelData.name
                    readonly property bool usable: modelData.enabled && !modelData.locked
                    width: ListView.view.width - 4
                    height: 36
                    text: modelData.name
                    Accessible.description: usable ? modelData.load + " %" : ToolTip.text
                    color: active ? side.activeColor : lit && usable ? Theme.rowHover : "transparent"
                    cursorShape: usable ? Qt.PointingHandCursor : Qt.ArrowCursor
                    onClicked: if (usable && !(active && side.busyOrUp)) backend.connectServer(modelData.name)
                    ToolTip.visible: (hovered || marked) && !usable
                    ToolTip.text: modelData.locked ? qsTr("Nur mit Plus") : qsTr("In Wartung")

                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 8
                        anchors.rightMargin: 8
                        spacing: 6
                        Text {
                            textFormat: Text.PlainText
                            text: srow.text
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
                        Text { textFormat: Text.PlainText; visible: srow.usable; text: srow.modelData.load + " %"; color: Theme.textMuted; font.pixelSize: 11; Layout.preferredWidth: 32; horizontalAlignment: Text.AlignRight }
                        LoadBar { visible: srow.usable; load: srow.modelData.load; width: 28 }
                    }
                }

                // the servers can change while the page is open
                EmptyNote {
                    visible: serverList.count === 0
                    text: side.filtering ? qsTr("Kein Server in diesem Land passt zum Filter.") : qsTr("Dieses Land hat zurzeit keine Server.")
                }
            }
        }

        // ---------- account footer ----------
        Divider {}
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
                Text { textFormat: Text.PlainText; text: backend.account.name; color: Theme.text; font.pixelSize: 12; elide: Text.ElideRight; Layout.fillWidth: true }
                Text { textFormat: Text.PlainText; text: backend.account.plan ? qsTr("Tarif %1").arg(backend.account.plan) : ""; color: Theme.textFaint; font.pixelSize: 11 }
            }
            AppButton { kind: "ghost"; iconName: "configure"; implicitHeight: 32; leftPadding: 7; rightPadding: 7; onClicked: side.settingsRequested(); ToolTip.visible: hovered; ToolTip.text: qsTr("Einstellungen") }
        }
    }

    component Star: IconButton {
        property var country
        readonly property bool fav: side.favorites.indexOf(country.code) >= 0
        iconName: fav ? "starred" : "non-starred-symbolic"
        color: fav ? Theme.amber : Theme.textMuted
        Accessible.name: qsTr("%1 als Favorit").arg(country.name)
        Accessible.checkable: true
        Accessible.checked: fav
        onClicked: backend.toggleFavorite(country.code)
    }
}
