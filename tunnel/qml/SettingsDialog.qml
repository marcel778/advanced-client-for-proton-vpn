// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

// Settings: categories on the left, switches with a one-line explanation on the right.
Popup {
    id: dlg
    modal: true
    focus: true
    padding: 0
    closePolicy: Theme.closePolicy
    width: Math.min(parent.width - 80, 800)
    height: Math.min(parent.height - 60, 600)
    anchors.centerIn: parent

    // pages by key; the main window opens them with openPage("leak") and the like
    readonly property var pages: [
        { key: "connection", label: qsTr("Verbindung"), icon: "network-connect" },
        { key: "servers", label: qsTr("Server und Ping"), icon: "computer" },
        { key: "automation", label: qsTr("Automatik"), icon: "chronometer" },
        { key: "netshield", label: "NetShield", icon: "security-high" },
        { key: "split", label: qsTr("Split Tunneling"), icon: "split" },
        { key: "networks", label: qsTr("Netzwerke"), icon: "network-wireless" },
        { key: "leak", label: qsTr("Leakage-Test"), icon: "security-medium" },
        { key: "speed", label: qsTr("Geschwindigkeit"), icon: "speedometer" },
        { key: "history", label: qsTr("Verlauf"), icon: "view-statistics" },
        { key: "app", label: qsTr("App"), icon: "window" },
        { key: "diagnostics", label: qsTr("Diagnose"), icon: "view-list-text" },
        { key: "account", label: qsTr("Konto"), icon: "user-identity" }
    ]
    signal logoutRequested()
    property string page: "connection"
    readonly property int pageIndex: Math.max(0, pages.findIndex(p => p.key === page))
    readonly property var s: backend.settings
    readonly property var app: backend.appConfig
    readonly property var sys: backend.system
    readonly property bool free: (backend.account.tier || 0) === 0
    readonly property string plusOnly: free ? " " + qsTr("Nur mit Plus") + "." : ""      // after a switch's hint

    function openPage(key) { if (key) page = key; open() }

    Overlay.modal: Rectangle { color: "#99000000" }
    enter: Transition { NumberAnimation { property: "opacity"; from: 0; to: 1; duration: 150 } }
    exit: Transition { NumberAnimation { property: "opacity"; from: 1; to: 0; duration: 120 } }

    background: Rectangle { radius: 14; color: Theme.window; border.color: Theme.cardBorder }

    RowLayout {
        anchors.fill: parent
        spacing: 0
        focus: true
        // the keyboard's way to the parts of a page that hold no control
        Keys.onPressed: event => {
            const by = ({ [Qt.Key_Up]: -40, [Qt.Key_Down]: 40, [Qt.Key_PageUp]: 40 - stack.height, [Qt.Key_PageDown]: stack.height - 40 })[event.key]
            event.accepted = by !== undefined
            if (by) stack.children[stack.currentIndex].scroll(by)
        }

        Rectangle {
            Layout.preferredWidth: 200
            Layout.fillHeight: true
            color: Theme.sidebar
            radius: 14
            Rectangle { anchors.right: parent.right; width: 14; height: parent.height; color: Theme.sidebar }
            Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: Theme.line }

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 12
                spacing: 2
                Text { text: qsTr("Einstellungen"); color: Theme.text; font.pixelSize: 16; Layout.margins: 8; Layout.bottomMargin: 6 }
                Repeater {
                    model: dlg.pages
                    delegate: PageTab {
                        id: nav
                        required property var modelData
                        required property int index
                        selected: dlg.pageIndex === index
                        Layout.fillWidth: true
                        implicitHeight: 31
                        radius: 7
                        text: modelData.label
                        background: Rectangle { radius: nav.radius; color: nav.selected ? Theme.rowSelected : nav.hovered ? Theme.rowHover : "transparent" }
                        Keys.onUpPressed: step(-1)
                        Keys.onDownPressed: step(1)
                        onClicked: dlg.page = modelData.key
                        Row {
                            anchors.verticalCenter: parent.verticalCenter
                            x: 10
                            spacing: 9
                            Icon { name: nav.modelData.icon; size: 16; color: nav.selected ? "#fff" : Theme.textMuted; anchors.verticalCenter: parent.verticalCenter }
                            Text { text: nav.text; color: nav.selected ? "#fff" : Theme.text; font.pixelSize: 13; anchors.verticalCenter: parent.verticalCenter }
                        }
                    }
                }
                Item { Layout.fillHeight: true }
                Text {
                    objectName: "versionText"
                    text: qsTr("Version %1").arg(backend.version)
                    color: Theme.textMuted; font.pixelSize: 11; Layout.leftMargin: 10
                }
            }
        }

        StackLayout {
            id: stack
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.margins: 24
            Layout.rightMargin: 12
            Layout.topMargin: 52
            Layout.bottomMargin: 12
            currentIndex: dlg.pageIndex

            // ---------- Verbindung ----------
            SettingsPage {
                objectName: "connectionPage"
                SettingRow {
                    id: killSwitchRow
                    // Proton prepares the block only while connecting: switched on later, it would cut off the VPN too
                    readonly property bool canSwitchOn: (dlg.s.killSwitch || 0) > 0 || backend.status.state === "disconnected"
                    title: "Kill Switch"
                    hint: qsTr("Blockiert das Internet, wenn das VPN abbricht. „Dauerhaft“ blockiert auch ohne VPN-Verbindung.")
                          + (canSwitchOn ? "" : " " + qsTr("Einschalten geht nur ohne VPN-Verbindung: Trenne zuerst."))
                    Row {
                        spacing: 4
                        Choice { label: qsTr("Aus"); selected: (dlg.s.killSwitch || 0) === 0; onPicked: backend.setSetting("killSwitch", 0) }
                        Choice { label: qsTr("An"); selected: dlg.s.killSwitch === 1; enabled: killSwitchRow.canSwitchOn; onPicked: backend.setSetting("killSwitch", 1) }
                        Choice { label: qsTr("Dauerhaft"); selected: dlg.s.killSwitch === 2; enabled: killSwitchRow.canSwitchOn; onPicked: backend.setSetting("killSwitch", 2) }
                    }
                }
                Divider {}
                SettingRow {
                    title: qsTr("Automatisch wiederverbinden")
                    hint: qsTr("Bricht die Verbindung ab, verbindet die App neu, sobald wieder Netz da ist.")
                    ToggleSwitch { checked: dlg.app.autoReconnect !== false; onToggled: backend.setAppConfig("autoReconnect", checked) }
                }
                Divider {}
                SettingRow {
                    id: protocolRow
                    readonly property var current: (dlg.s.protocols || []).find(p => p.value === dlg.s.protocol) || ({})
                    title: qsTr("Protokoll")
                    hint: (current.hint || qsTr("WireGuard ist meist am schnellsten."))
                          + (current.beta ? " " + qsTr("Beta: kommt aus Protons Zusatzpaket %1.").arg(dlg.s.protunPackage || "") : "")
                    DarkCombo {
                        objectName: "protocolCombo"
                        width: 240
                        model: dlg.s.protocols || []
                        currentIndex: (dlg.s.protocols || []).findIndex(p => p.value === dlg.s.protocol)
                        onActivated: backend.setSetting("protocol", currentValue)
                    }
                }
                Divider {}
                // Without a subscription, a paid setting left over from before can only go back to Proton's default.
                SettingRow {
                    title: "VPN Accelerator"
                    hint: qsTr("Schneller bei weit entfernten Servern.") + (dlg.free ? " " + qsTr("Ausschalten geht nur mit Plus.") : "")
                    ToggleSwitch { checked: dlg.s.vpnAccelerator === true; enabled: !dlg.free || dlg.s.vpnAccelerator === false; onToggled: backend.setSetting("vpnAccelerator", checked) }
                }
                Divider {}
                SettingRow {
                    title: qsTr("Port Forwarding")
                    hint: qsTr("Für Torrents und Spiele. Funktioniert nur auf P2P-Servern.") + dlg.plusOnly
                    ToggleSwitch { checked: dlg.s.portForwarding === true; enabled: !dlg.free || dlg.s.portForwarding === true; onToggled: backend.setSetting("portForwarding", checked) }
                }
                Divider {}
                SettingRow {
                    title: qsTr("Moderate NAT")
                    hint: qsTr("Hilft bei Online-Spielen und Videoanrufen.") + dlg.plusOnly
                    ToggleSwitch { checked: dlg.s.moderateNat === true; enabled: !dlg.free || dlg.s.moderateNat === true; onToggled: backend.setSetting("moderateNat", checked) }
                }
                Divider {}

                // ---------- eigener DNS ----------
                SettingRow {
                    id: dnsRow
                    readonly property var dns: dlg.s.customDns || ({})
                    readonly property var saved: dns.servers || []
                    // The list as last sent, until the service reports it back: a
                    // second click in between builds on it and loses nothing.
                    property var pending: null
                    readonly property var servers: pending !== null ? pending : saved
                    // the tunnel asks IPv4 servers first, and Proton's if the list has none
                    readonly property int first: servers.findIndex(ip => ip.indexOf(":") < 0)
                    onSavedChanged: if (pending !== null && JSON.stringify(saved) === JSON.stringify(pending)) pending = null
                    function send(list) {
                        pending = list
                        pendingTimer.restart()
                        backend.setSetting("customDnsServers", list)
                    }
                    // saving failed (the service then reports the old list): show what is saved
                    Timer { id: pendingTimer; interval: 8000; onTriggered: dnsRow.pending = null }
                    title: qsTr("Eigener DNS-Server")
                    hint: qsTr("Fragt Adressen bei deinen DNS-Servern statt bei Proton an. Schaltet NetShield aus, weil NetShield Protons DNS braucht.")
                    ToggleSwitch {
                        objectName: "dnsToggle"
                        checked: dnsRow.dns.enabled === true
                        enabled: dnsRow.first >= 0 || checked
                        onToggled: backend.setSetting("customDnsEnabled", checked)
                    }
                }
                Note {
                    visible: dnsRow.first < 0
                    text: dnsRow.servers.length === 0
                          ? qsTr("Füge zuerst mindestens einen DNS-Server hinzu.")
                          : qsTr("Füge auch eine IPv4-Adresse hinzu, sonst fragt der Tunnel weiter Protons DNS-Server.")
                }
                Repeater {
                    model: dnsRow.servers
                    delegate: ListRow {
                        required property string modelData
                        required property int index
                        text: modelData
                        sub: (backend.language, backend.dnsServerHint(modelData)) || (index === dnsRow.first ? qsTr("Wird zuerst gefragt") : "")
                        iconName: "globe"
                        onRemoved: dnsRow.send(dnsRow.servers.filter(x => x !== modelData))
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    TextBox {
                        id: dnsField
                        Layout.fillWidth: true
                        placeholderText: qsTr("z. B. 9.9.9.9")
                        onAccepted: addDns.clicked()
                        onTextChanged: dnsError.text = ""
                    }
                    AppButton {
                        id: addDns
                        kind: "secondary"; text: qsTr("Hinzufügen"); implicitHeight: 34
                        onClicked: {
                            const ip = dnsField.text.trim()
                            const err = backend.checkDnsServer(ip)
                            if (err) { dnsError.text = err; return }
                            const list = dnsRow.servers.slice()
                            if (list.indexOf(ip) < 0) list.push(ip)
                            dnsRow.send(list)
                            dnsField.text = ""
                        }
                    }
                }
                Note {
                    id: dnsError
                    visible: text !== ""
                    color: Theme.redText
                    Connections { target: backend; function onLanguageChanged() { dnsError.text = "" } }
                }
                Note {
                    visible: dnsRow.servers.length > 0
                    text: backend.status.state === "connected"
                          ? qsTr("Änderungen gelten ab der nächsten Verbindung.")
                          : qsTr("Gilt für jede Verbindung, bis du es wieder ausschaltest.")
                }
            }

            ServersPage {}

            AutomationPage {}

            // ---------- NetShield ----------
            SettingsPage {
                id: shieldPage
                objectName: "shieldPage"
                property string period: "session"
                property bool byCount
                property int shownNames: 10
                readonly property var log: backend.netshieldLog
                readonly property bool counting: dlg.app.netshieldStats === true
                readonly property bool recorded: ((log.total || {}).sum || 0) > 0
                readonly property var figures: period !== "session" ? log[period]
                    : counting && backend.netshield.available === true ? backend.netshield : null
                readonly property int namesCount: backend.blockedNames.count
                property var names: []
                readonly property var kindNames: ({ ads: qsTr("Werbung"), trackers: qsTr("Tracker"), malware: qsTr("Malware") })
                function listNames() { names = namesCount > 0 ? backend.listBlockedNames(byCount, shownNames) : [] }
                onVisibleChanged: listNames()
                onByCountChanged: listNames()
                onShownNamesChanged: listNames()
                Connections {
                    target: backend
                    enabled: shieldPage.visible
                    function onBlockedNamesChanged() { shieldPage.listNames() }
                }
                readonly property string namesNote: ({
                    asking: qsTr("Linux fragt gerade nach dem Administratorpasswort …"),
                    refused: qsTr("Ohne Administratorpasswort kann die App nicht mitlesen."),
                    lost: qsTr("Das Mitlesen wurde unterbrochen."),
                    unsupported: qsTr("Auf diesem System geht das nicht: Dafür muss systemd-resolved die Namen auflösen, in einer neueren Version."),
                    off: qsTr("Das Mitlesen beginnt mit der nächsten Verbindung."),
                    running: backend.status.state !== "connected" || (dlg.s.netShield || 0) === 0
                             ? qsTr("Blockiert wird nur mit VPN und eingeschaltetem NetShield.")
                             : namesCount === 0 ? qsTr("Läuft. Noch nichts blockiert.") : ""
                })[backend.blockedNames.state] || ""
                // "today" is another day after midnight, also in a window that was left open
                Timer {
                    interval: 60000; repeat: true; triggeredOnStart: true
                    running: shieldPage.visible && backend.windowShown
                    onTriggered: backend.netshieldLogChanged()
                }
                SettingRow {
                    title: "NetShield"
                    hint: qsTr("Blockiert schädliche Seiten, auf Wunsch auch Werbung und Tracker. Wirkt nur bei aktiver Verbindung.")
                }
                Row {
                    spacing: 4
                    Choice { label: qsTr("Aus"); selected: (dlg.s.netShield || 0) === 0; onPicked: backend.setSetting("netShield", 0) }
                    Choice { label: qsTr("Malware"); selected: dlg.s.netShield === 1; enabled: !dlg.free; onPicked: backend.setSetting("netShield", 1) }
                    Choice { label: qsTr("Malware, Werbung und Tracker"); selected: dlg.s.netShield === 2; enabled: !dlg.free; onPicked: backend.setSetting("netShield", 2) }
                }
                Warn { visible: dlg.free; text: qsTr("NetShield ist im kostenlosen Tarif nicht enthalten.") }
                Note {
                    visible: (dlg.s.customDns || {}).enabled === true
                    text: qsTr("Eigener DNS ist aktiv. Schaltest du NetShield ein, geht eigener DNS aus.")
                }
                Divider {}
                SettingRow {
                    title: qsTr("Blockierte Anfragen zählen")
                    hint: qsTr("Fragt den verbundenen VPN-Server alle 30 Sekunden nach seinen NetShield-Zahlen. Experimentell: Protons Linux-App zeigt diese Zahlen nicht an.")
                    ToggleSwitch { checked: dlg.app.netshieldStats === true; onToggled: backend.setNetshieldStats(checked) }
                }
                Row {
                    visible: shieldPage.counting || shieldPage.recorded
                    spacing: 4
                    Repeater {
                        model: [["session", qsTr("Diese Verbindung")], ["today", qsTr("Heute")],
                                ["week", qsTr("7 Tage")], ["total", qsTr("Insgesamt")]]
                        delegate: Choice {
                            required property var modelData
                            label: modelData[1]
                            selected: shieldPage.period === modelData[0]
                            onPicked: shieldPage.period = modelData[0]
                        }
                    }
                }
                RowLayout {
                    visible: shieldPage.figures !== null
                    Layout.fillWidth: true
                    spacing: 10
                    readonly property var figures: shieldPage.figures || ({})
                    Tile { label: qsTr("Werbung"); value: Theme.formatCount(parent.figures.ads) }
                    Tile { label: qsTr("Tracker"); value: Theme.formatCount(parent.figures.trackers) }
                    Tile { label: qsTr("Malware"); value: Theme.formatCount(parent.figures.malware); valueColor: (parent.figures.malware || 0) > 0 ? Theme.redText : Theme.text }
                }
                Note {
                    visible: shieldPage.figures !== null
                    text: (shieldPage.period === "session" ? qsTr("Seit Verbindungsbeginn.") + " "
                           : shieldPage.period === "total" && shieldPage.log.since > 0
                             ? qsTr("Seit %1.").arg(new Date(shieldPage.log.since).toLocaleDateString(Qt.locale(Qt.uiLanguage), qsTr("d. MMMM yyyy"))) + " " : "")
                          + qsTr("Geschätzt %1 weniger Daten geladen (Protons Durchschnittswerte).").arg(Theme.formatBytes((shieldPage.figures || {}).savedBytes || 0))
                }
                Note {
                    visible: shieldPage.counting && shieldPage.period === "session" && shieldPage.figures === null
                    text: backend.status.state !== "connected" ? qsTr("Die Zahlen erscheinen, sobald du verbunden bist.")
                        : (dlg.s.netShield || 0) === 0 ? qsTr("NetShield ist aus, es gibt nichts zu zählen.")
                        : backend.netshield.error || qsTr("Zahlen werden abgerufen …")
                }
                RowLayout {
                    visible: shieldPage.recorded
                    Layout.fillWidth: true
                    Heading { text: qsTr("Blockiert pro Tag"); Layout.fillWidth: true }
                    AppButton {
                        kind: "ghost"; iconName: "edit-clear-history"; text: qsTr("Zahlen löschen"); implicitHeight: 30
                        ToolTip.visible: hovered; ToolTip.text: qsTr("Löscht die Zahlen aller Tage. Das Zählen geht weiter.")
                        onClicked: backend.clearNetshieldNumbers()
                    }
                }
                DayBars {
                    objectName: "shieldBars"
                    visible: shieldPage.recorded
                    implicitHeight: 110
                    days: shieldPage.log.days || []
                    key: "sum"
                    least: 10
                    describe: day => qsTr("%1 Werbung, %2 Tracker, %3 Malware")
                        .arg(Theme.formatCount(day.ads)).arg(Theme.formatCount(day.trackers)).arg(Theme.formatCount(day.malware))
                }

                Divider {}
                SettingRow {
                    title: qsTr("Blockierte Adressen auflisten")
                    hint: qsTr("Liest auf diesem Rechner mit, welche Namen Programme nachschlagen, und merkt sich nur die blockierten. Dafür fragt Linux nach dem Administratorpasswort, auch nach jedem Start der App. Die Liste verrät, welche Seiten du besuchst. Sie bleibt auf diesem Rechner.")
                    ToggleSwitch { checked: dlg.app.netshieldNames === true; onToggled: backend.setNetshieldNames(checked) }
                }
                RowLayout {
                    visible: dlg.app.netshieldNames === true && shieldPage.namesNote !== ""
                    Layout.fillWidth: true
                    spacing: 10
                    Note { objectName: "namesNote"; text: shieldPage.namesNote }
                    AppButton {
                        visible: ["refused", "lost", "off"].includes(backend.blockedNames.state)
                        text: qsTr("Mitlesen starten"); implicitHeight: 30
                        onClicked: backend.setNetshieldNames(true)
                    }
                }
                RowLayout {
                    visible: shieldPage.namesCount > 0
                    Layout.fillWidth: true
                    spacing: 4
                    Choice { label: qsTr("Neueste"); selected: !shieldPage.byCount; onPicked: shieldPage.byCount = false }
                    Choice { label: qsTr("Häufigste"); selected: shieldPage.byCount; onPicked: shieldPage.byCount = true }
                    Item { Layout.fillWidth: true }
                    AppButton {
                        kind: "ghost"; iconName: "edit-clear-history"; text: qsTr("Liste löschen"); implicitHeight: 30
                        onClicked: backend.clearBlockedNames()
                    }
                }
                ColumnLayout {
                    visible: shieldPage.namesCount > 0
                    Layout.fillWidth: true
                    spacing: 4
                    Repeater {
                        // a number: the rows stay when only their contents change
                        model: shieldPage.names.length
                        delegate: Rectangle {
                            id: nrow
                            required property int index
                            readonly property var entry: shieldPage.names[index] || ({ name: "", count: 0, time: 0, kind: "" })
                            Layout.fillWidth: true
                            implicitHeight: 32
                            radius: 7
                            color: Theme.field
                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: 10
                                anchors.rightMargin: 12
                                spacing: 10
                                Text { textFormat: Text.PlainText; text: nrow.entry.name; color: Theme.text; font.pixelSize: 13; elide: Text.ElideLeft; Layout.fillWidth: true }
                                Text { text: shieldPage.kindNames[nrow.entry.kind] || ""; color: Theme.textMuted; font.pixelSize: 12 }
                                Text { text: qsTr("%1 ×").arg(Theme.formatCount(nrow.entry.count)); color: Theme.text; font.pixelSize: 12 }
                                Text {
                                    text: new Date(nrow.entry.time).toLocaleString(Qt.locale(Qt.uiLanguage), qsTr("ddd d. MMM, HH:mm"))
                                    color: Theme.textMuted; font.pixelSize: 12; horizontalAlignment: Text.AlignRight; Layout.preferredWidth: 120
                                }
                            }
                        }
                    }
                }
                AppButton {
                    visible: shieldPage.namesCount > shieldPage.shownNames
                    kind: "ghost"; text: qsTr("Mehr zeigen"); implicitHeight: 30
                    onClicked: shieldPage.shownNames += 50
                }
                Note {
                    visible: shieldPage.namesCount > 0
                    text: qsTr("Die App merkt sich die letzten %1 Adressen. Die Art bestimmt Proton: Auch große Werbenetze stehen dort auf der Malware-Liste. Es fehlt, was ein Programm über eigenes verschlüsseltes DNS nachschlägt.").arg(500)
                }
            }

            // ---------- Split Tunneling ----------
            SettingsPage {
                id: splitPage
                readonly property var st: backend.splitTunneling
                // Proton's service leaves programs that are running where they are, whatever changes meanwhile
                readonly property bool unlocked: st.available === true && backend.status.state === "disconnected"
                onUnlockedChanged: if (!unlocked) appPicker.close()
                property var allApps: []
                function appInfo(path) { return allApps.find(a => a.path === path) }
                Component.onCompleted: allApps = backend.installedApps()

                SettingRow {
                    title: qsTr("Split Tunneling")
                    hint: qsTr("Bestimmte Apps am VPN vorbei schicken, oder nur sie hindurch.")
                    ToggleSwitch {
                        checked: splitPage.st.enabled === true
                        enabled: splitPage.unlocked
                        onToggled: backend.setSplitTunneling({ enabled: checked })
                    }
                }
                Warn {
                    visible: splitPage.st.available !== true
                    text: dlg.free ? qsTr("Split Tunneling gibt es nur in den bezahlten Tarifen.")
                                   : qsTr("Protons Split-Tunneling-Dienst ist auf diesem System nicht verfügbar.")
                }
                Note {
                    visible: splitPage.st.available === true
                    text: (splitPage.unlocked ? "" : qsTr("Ändern geht nur ohne VPN-Verbindung: Trenne zuerst.") + " ")
                          + qsTr("Starte Apps, die beim Verbinden schon offen sind, danach neu.")
                }
                Warn {
                    visible: splitPage.st.enabled === true && (dlg.s.killSwitch || 0) > 0
                    text: qsTr("Split Tunneling wirkt nicht, solange der Kill Switch an ist.")
                }
                Warn {
                    visible: splitPage.st.enabled === true && protocolRow.current.splits === false
                    text: qsTr("Split Tunneling wirkt nicht mit %1. Nimm WireGuard (UDP).").arg(protocolRow.current.label || "")
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 14
                    enabled: splitPage.unlocked && splitPage.st.enabled === true
                    opacity: enabled ? 1 : 0.7       // the buttons in it are dimmed themselves

                    SettingRow {
                        title: qsTr("Modus")
                        hint: splitPage.st.mode === "include" ? qsTr("Nur die Apps unten nutzen das VPN.")
                                                              : qsTr("Die Apps unten umgehen das VPN.")
                        Choice { label: qsTr("Ausnehmen"); selected: splitPage.st.mode !== "include"; onPicked: backend.setSplitTunneling({ mode: "exclude" }) }
                        Choice { label: qsTr("Nur diese"); selected: splitPage.st.mode === "include"; onPicked: backend.setSplitTunneling({ mode: "include" }) }
                    }
                    Divider {}
                    RowLayout {
                        Layout.fillWidth: true
                        Heading { text: qsTr("Apps"); Layout.fillWidth: true }
                        AppButton { kind: "secondary"; iconName: "list-add"; text: qsTr("App hinzufügen"); implicitHeight: 32; onClicked: appPicker.open() }
                    }
                    Note { visible: (splitPage.st.apps || []).length === 0; text: qsTr("Noch keine App ausgewählt.") }
                    Repeater {
                        model: splitPage.st.apps || []
                        delegate: ListRow {
                            required property string modelData
                            readonly property var info: splitPage.appInfo(modelData)
                            text: info ? info.name : modelData.split("/").pop()
                            sub: modelData
                            iconSource: info && info.icon ? "image://appicon/" + info.icon : ""
                            iconName: info && info.icon ? "" : "application-x-executable"
                            onRemoved: backend.setSplitTunneling({ apps: splitPage.st.apps.filter(a => a !== modelData) })
                        }
                    }
                }

                Popup {
                    id: appPicker
                    parent: Overlay.overlay
                    anchors.centerIn: parent
                    modal: true
                    closePolicy: Theme.closePolicy
                    width: 420
                    height: Math.min(dlg.height - 40, 520)
                    padding: 14
                    onOpened: { splitPage.allApps = backend.installedApps(); appSearch.text = ""; appSearch.forceActiveFocus() }
                    background: Rectangle { radius: 12; color: Theme.window; border.color: Theme.cardBorder }
                    contentItem: ColumnLayout {
                        spacing: 10
                        Text { text: qsTr("App auswählen"); color: Theme.text; font.pixelSize: 15 }
                        TextBox {
                            id: appSearch
                            Layout.fillWidth: true
                            placeholderText: qsTr("Suchen")
                            Keys.onDownPressed: appList.enter()
                        }
                        RowList {
                            id: appList
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            model: splitPage.allApps.filter(a => a.name.toLowerCase().includes(appSearch.text.toLowerCase()))
                            delegate: ListEntry {
                                id: arow
                                required property var modelData
                                readonly property bool chosen: (splitPage.st.apps || []).indexOf(modelData.path) >= 0
                                width: ListView.view.width - 6
                                height: 38
                                text: modelData.name
                                color: chosen ? Theme.rowSelected : hovered ? Theme.rowHover : "transparent"
                                Accessible.checkable: true
                                Accessible.checked: chosen
                                onClicked: {
                                    const apps = (splitPage.st.apps || []).slice()
                                    const i = apps.indexOf(modelData.path)
                                    if (i >= 0) apps.splice(i, 1); else apps.push(modelData.path)
                                    backend.setSplitTunneling({ apps: apps })
                                }
                                RowLayout {
                                    anchors.fill: parent
                                    anchors.leftMargin: 8
                                    anchors.rightMargin: 8
                                    spacing: 9
                                    Image { source: arow.modelData.icon ? "image://appicon/" + arow.modelData.icon : ""; sourceSize: Qt.size(40, 40); Layout.preferredWidth: 22; Layout.preferredHeight: 22 }
                                    Text { textFormat: Text.PlainText; text: arow.modelData.name; color: Theme.text; font.pixelSize: 13; elide: Text.ElideRight; Layout.fillWidth: true }
                                    Text { visible: arow.chosen; text: "✓"; color: Theme.greenText; font.pixelSize: 15; font.bold: true }
                                }
                            }
                        }
                        AppButton { Layout.alignment: Qt.AlignRight; kind: "primary"; text: qsTr("Fertig"); implicitHeight: 34; onClicked: appPicker.close() }
                    }
                }
            }

            // ---------- Netzwerke: WLAN-Schutz und Regeln ----------
            SettingsPage {
                id: wifiPage
                readonly property var w: backend.wifi
                readonly property var net: w.network || ({})

                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: 62
                    radius: 10
                    color: wifiPage.w.risky ? Theme.amberBg : Theme.card
                    border.color: wifiPage.w.risky ? "#6b5220" : Theme.cardBorder
                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 14
                        anchors.rightMargin: 12
                        spacing: 12
                        Icon {
                            name: wifiPage.w.ssid ? "network-wireless" : wifiPage.net.kind === "mobile" ? "phone"
                                : wifiPage.net.kind === "ethernet" ? "network-wired" : "network-wireless-disconnected"
                            size: 22; color: wifiPage.w.risky ? Theme.amberText : Theme.textMuted
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 2
                            Text {
                                text: wifiPage.w.ssid ? qsTr("WLAN „%1“").arg(wifiPage.w.ssid)
                                    : wifiPage.net.kind === "mobile" ? qsTr("Handy-Tethering „%1“").arg(wifiPage.net.name)
                                    : wifiPage.net.kind === "ethernet" ? qsTr("Kabel „%1“").arg(wifiPage.net.name) : qsTr("Kein Netz")
                                textFormat: Text.PlainText     // the SSID is the network operator's choice
                                color: Theme.text; font.pixelSize: 14; elide: Text.ElideRight; Layout.fillWidth: true
                            }
                            Text {
                                textFormat: Text.PlainText
                                text: !wifiPage.w.ssid ? (wifiPage.net.kind ? qsTr("Kein WLAN, der WLAN-Schutz ist hier nicht zuständig.")
                                                                             : qsTr("Du bist gerade mit keinem Netz verbunden."))
                                      + (wifiPage.w.rule && wifiPage.w.rule.id ? " " + qsTr("Eine Regel unten gilt.") : "")
                                    : (wifiPage.w.open ? qsTr("Offen, unverschlüsselt") : qsTr("Verschlüsselt (%1)").arg(wifiPage.w.security))
                                      + (wifiPage.w.rule && wifiPage.w.rule.id ? " · " + qsTr("eine Regel gilt")
                                         : wifiPage.w.trusted ? " · " + qsTr("vertrauenswürdig") : wifiPage.w.risky ? " · " + qsTr("gilt als unsicher") : "")
                                color: wifiPage.w.risky ? Theme.amberText : Theme.textMuted
                                font.pixelSize: 12
                            }
                        }
                        AppButton {
                            visible: wifiPage.w.ssid !== "" && !wifiPage.w.trusted
                            kind: "secondary"; text: qsTr("Vertrauen"); implicitHeight: 32
                            onClicked: backend.trustCurrentNetwork()
                        }
                    }
                }
                Heading { text: qsTr("WLAN-Schutz") }
                SettingRow {
                    title: qsTr("In unsicheren WLANs")
                    hint: qsTr("Was die App tut, wenn du ohne VPN in ein unsicheres WLAN kommst.")
                    Choice { label: qsTr("Nichts"); selected: dlg.app.wifiMode === "off"; onPicked: backend.setAppConfig("wifiMode", "off") }
                    Choice { label: qsTr("Warnen"); selected: dlg.app.wifiMode === "notify"; onPicked: backend.setAppConfig("wifiMode", "notify") }
                    Choice { label: qsTr("VPN verbinden"); selected: dlg.app.wifiMode === "connect"; onPicked: backend.setAppConfig("wifiMode", "connect") }
                }
                Divider {}
                SettingRow {
                    title: qsTr("Als unsicher gilt")
                    hint: dlg.app.wifiScope === "untrusted" ? qsTr("Jedes WLAN, dem du nicht ausdrücklich vertraust.") : qsTr("Nur WLANs ohne Passwort, wie in Cafés und Hotels.")
                    Choice { label: qsTr("Offene WLANs"); selected: dlg.app.wifiScope !== "untrusted"; onPicked: backend.setAppConfig("wifiScope", "open") }
                    Choice { label: qsTr("Alle unbekannten"); selected: dlg.app.wifiScope === "untrusted"; onPicked: backend.setAppConfig("wifiScope", "untrusted") }
                }
                Divider {}
                Heading { text: qsTr("Vertrauenswürdige WLANs") }
                Note { visible: (dlg.app.trustedNetworks || []).length === 0; text: qsTr("Noch keine. Vertraue deinem WLAN zu Hause, dann meldet sich die App dort nie.") }
                Repeater {
                    model: dlg.app.trustedNetworks || []
                    delegate: ListRow {
                        required property string modelData
                        text: modelData
                        iconName: "network-wireless"
                        onRemoved: backend.untrustNetwork(modelData)
                    }
                }
                Divider {}
                NetworkRules {}
            }

            // ---------- Leakage-Test ----------
            SettingsPage {
                id: leakPage
                objectName: "leakPage"
                readonly property var lt: backend.leakTest
                Note { text: qsTr("Prüft, ob deine echte IP-Adresse, DNS-Anfragen, IPv6-Verkehr oder WebRTC am Tunnel vorbei nach draußen gelangen, welchen DNS-Server der Tunnel nutzt, ob dein Netz Verkehr umleitet und ob der Kill Switch greift. Für WebRTC fragt die App wie ein Browser einen STUN-Server von Cloudflare oder Google.") }
                RowLayout {
                    spacing: 12
                    AppButton {
                        kind: "primary"; iconName: "media-playback-start"; implicitHeight: 36
                        text: leakPage.lt.running ? qsTr("Prüfe …") : leakPage.lt.time ? qsTr("Erneut prüfen") : qsTr("Test starten")
                        busy: leakPage.lt.running === true
                        enabled: !leakPage.lt.running
                        onClicked: backend.runLeakTest()
                    }
                    Text {
                        visible: leakPage.lt.time > 0 && !leakPage.lt.running
                        text: qsTr("Zuletzt geprüft %1").arg(new Date(leakPage.lt.time).toLocaleTimeString(Qt.locale(Qt.uiLanguage), qsTr("HH:mm")))
                        color: Theme.textFaint; font.pixelSize: 12
                    }
                }
                Warn {
                    visible: backend.status.state !== "connected"
                    text: qsTr("Du bist nicht verbunden. Der Test zeigt, was ohne VPN nach außen dringt.")
                }
                Repeater {
                    model: leakPage.lt.checks || []
                    delegate: Rectangle {
                        id: crow
                        required property var modelData
                        readonly property color tone: modelData.result === "ok" ? Theme.green : modelData.result === "fail" ? Theme.red
                                                    : modelData.result === "warn" ? Theme.amber
                                                    : modelData.result === "info" ? Theme.accentText : Theme.textFaint
                        Layout.fillWidth: true
                        implicitHeight: Math.max(58, checkCol.implicitHeight + 20)
                        radius: 10
                        color: Theme.card
                        border.color: Theme.cardBorder
                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 14
                            anchors.rightMargin: 14
                            spacing: 12
                            Rectangle {
                                width: 28; height: 28; radius: 14
                                color: Qt.rgba(crow.tone.r, crow.tone.g, crow.tone.b, 0.18)
                                Text {
                                    anchors.centerIn: parent
                                    color: crow.tone
                                    font.pixelSize: 15
                                    font.bold: true
                                    text: ({ ok: "✓", skip: "–", info: "i" })[crow.modelData.result] || "!"
                                }
                            }
                            ColumnLayout {
                                id: checkCol
                                Layout.fillWidth: true
                                spacing: 2
                                Text { text: crow.modelData.title; color: Theme.text; font.pixelSize: 14 }
                                Text { textFormat: Text.PlainText; text: crow.modelData.detail; color: Theme.textMuted; font.pixelSize: 12; wrapMode: Text.WordWrap; Layout.fillWidth: true }
                                AppButton {
                                    visible: (crow.modelData.url || "") !== ""
                                    Layout.topMargin: 4
                                    kind: "secondary"; iconName: "internet-web-browser-symbolic"; implicitHeight: 28
                                    text: qsTr("Im Browser prüfen")
                                    onClicked: Qt.openUrlExternally(crow.modelData.url)
                                }
                            }
                            Text {
                                text: ({ ok: qsTr("Dicht"), fail: qsTr("Leck"), warn: qsTr("Prüfen"), skip: qsTr("Übersprungen"), info: qsTr("Hinweis") })[crow.modelData.result]
                                color: crow.tone; font.pixelSize: 12
                            }
                        }
                    }
                }
                Note { visible: text !== ""; text: leakPage.lt.error || ""; color: Theme.redText }
            }

            SpeedPage {}

            // ---------- Verlauf ----------
            SettingsPage {
                id: histPage
                objectName: "historyPage"
                readonly property var days: st.days || []
                readonly property var st: backend.stats
                // the figures depend on today's date, also in a window that was closed or left open for days
                Timer {
                    interval: 60000; repeat: true; triggeredOnStart: true
                    running: histPage.visible && backend.windowShown
                    onTriggered: backend.statsChanged()
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    Tile { label: qsTr("Geschützt, letzte 7 Tage"); value: Theme.formatSpan(histPage.st.weekSeconds || 0) }
                    Tile { label: qsTr("Daten, letzte 7 Tage"); value: Theme.formatBytes(histPage.st.weekBytes || 0) }
                    Tile {
                        label: qsTr("Meistgenutztes Land")
                        value: histPage.st.topCountry ? (backend.countries.find(c => c.code === histPage.st.topCountry) || { name: histPage.st.topCountry }).name : "–"
                    }
                }

                Heading { text: qsTr("Verbundene Zeit pro Tag") }
                DayBars {
                    days: histPage.days
                    key: "seconds"
                    least: 3600
                    describe: day => Theme.formatSpan(day.seconds) + " · " + Theme.formatBytes(day.bytes)
                }

                RowLayout {
                    Layout.fillWidth: true
                    Heading { text: qsTr("Letzte Verbindungen"); Layout.fillWidth: true }
                    AppButton {
                        visible: (histPage.st.sessions || 0) > 0 || (backend.speedTest.results || []).length > 0 || (dlg.app.recents || []).length > 0
                        kind: "ghost"; iconName: "edit-clear-history"; text: qsTr("Verlauf löschen"); implicitHeight: 30
                        ToolTip.visible: hovered; ToolTip.text: qsTr("Löscht Verbindungen, Geschwindigkeitstests und die Liste „Zuletzt“. „Beim Start verbinden“ nimmt dann den schnellsten Server, bis du wieder verbunden warst.")
                        onClicked: backend.clearHistory()
                    }
                }
                Note { visible: (histPage.st.recent || []).length === 0; text: qsTr("Noch keine Verbindungen aufgezeichnet.") }
                Repeater {
                    model: histPage.st.recent || []
                    delegate: Rectangle {
                        id: hrow
                        required property var modelData
                        Layout.fillWidth: true
                        implicitHeight: 40
                        radius: 7
                        color: Theme.field
                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 10
                            anchors.rightMargin: 12
                            spacing: 10
                            CodeBadge { code: hrow.modelData.country; active: hrow.modelData.running }
                            Text { textFormat: Text.PlainText; text: hrow.modelData.server; color: Theme.text; font.pixelSize: 13; Layout.preferredWidth: 110; elide: Text.ElideRight }
                            Text {
                                text: new Date(hrow.modelData.start).toLocaleString(Qt.locale(Qt.uiLanguage), qsTr("ddd d. MMM, HH:mm"))
                                color: Theme.textMuted; font.pixelSize: 12; Layout.fillWidth: true; elide: Text.ElideRight
                            }
                            Text { text: hrow.modelData.running ? qsTr("läuft") : Theme.formatSpan(hrow.modelData.seconds); color: hrow.modelData.running ? Theme.greenText : Theme.text; font.pixelSize: 12 }
                            Text { text: Theme.formatBytes(hrow.modelData.bytes); color: Theme.textMuted; font.pixelSize: 12; Layout.preferredWidth: 70; horizontalAlignment: Text.AlignRight }
                        }
                    }
                }
                RowLayout {
                    visible: (backend.speedTest.results || []).length > 0
                    Layout.fillWidth: true
                    Heading { text: qsTr("Geschwindigkeitstests"); Layout.fillWidth: true }
                    AppButton { kind: "ghost"; text: qsTr("Alle zeigen"); implicitHeight: 30; onClicked: dlg.page = "speed" }
                }
                Repeater {
                    model: (backend.speedTest.results || []).slice(0, 3)
                    delegate: Rectangle {
                        id: srow
                        required property var modelData
                        Layout.fillWidth: true
                        implicitHeight: 34
                        radius: 7
                        color: Theme.field
                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 10
                            anchors.rightMargin: 12
                            spacing: 10
                            Text { textFormat: Text.PlainText; text: srow.modelData.vpn ? srow.modelData.server : qsTr("Ohne VPN"); color: Theme.text; font.pixelSize: 13; Layout.preferredWidth: 110; elide: Text.ElideRight }
                            Text { text: new Date(srow.modelData.time).toLocaleString(Qt.locale(Qt.uiLanguage), qsTr("ddd d. MMM, HH:mm")); color: Theme.textMuted; font.pixelSize: 12; Layout.fillWidth: true }
                            Text {
                                text: "↓ " + Math.round(srow.modelData.down) + "  ↑ " + Math.round(srow.modelData.up) + " Mbit/s · " + Math.round(srow.modelData.ping) + " ms"
                                color: Theme.text; font.pixelSize: 12
                            }
                        }
                    }
                }
                Note { text: qsTr("Der Verlauf bleibt auf diesem Rechner und wird nirgends hingeschickt.") }
            }

            // ---------- App ----------
            SettingsPage {
                SettingRow {
                    // the English word too, so a wrongly picked language can be undone
                    title: qsTr("Sprache") + (backend.language !== "en" ? " · Language" : "")
                    hint: qsTr("Sprache der Oberfläche. Gilt sofort und beim nächsten Start.")
                    DarkCombo {
                        model: backend.languages.map(l => ({ label: l.name, value: l.code }))
                        currentIndex: backend.languages.findIndex(l => l.code === backend.language)
                        onActivated: backend.setLanguage(currentValue)
                    }
                }
                Divider {}
                SettingRow {
                    title: qsTr("Beim Start verbinden")
                    hint: qsTr("Verbindet mit dem zuletzt genutzten Land, sonst mit dem schnellsten Server.")
                    ToggleSwitch { checked: dlg.app.connectOnStart === true; onToggled: backend.setAppConfig("connectOnStart", checked) }
                }
                Divider {}
                SettingRow {
                    title: qsTr("Mit KDE starten")
                    hint: qsTr("Startet die App beim Anmelden unsichtbar im Systembereich.")
                    ToggleSwitch { checked: dlg.sys.autostart === true; onToggled: backend.setAutostart(checked) }
                }
                Divider {}
                SettingRow {
                    title: qsTr("Im Anwendungsmenü")
                    hint: qsTr("Eintrag „Advanced Client for Proton VPN“ unter Internet.")
                    ToggleSwitch { checked: dlg.sys.menuEntry === true; onToggled: backend.setMenuEntry(checked) }
                }
                Divider {}
                SettingRow {
                    title: qsTr("In KRunner")
                    hint: qsTr("Tippe „vpn“, „vpn schweiz“ oder „vpn pause 30“ in KRunner (Alt+Leertaste). Braucht die laufende App.")
                    ToggleSwitch { checked: dlg.sys.krunner === true; onToggled: backend.setKrunner(checked) }
                }
                Divider {}
                SettingRow {
                    title: qsTr("Befehl apvc im Terminal")
                    hint: qsTr("Legt %1 an: „apvc connect de“, „apvc pause 15“, „apvc status --short“ für ein Plasma-Widget.").arg(dlg.sys.cliPath)
                    ToggleSwitch { checked: dlg.sys.cli === true; onToggled: backend.setCli(checked) }
                }
                Note {
                    visible: dlg.sys.cli === true && dlg.sys.cliInPath !== true
                    text: qsTr("Das Terminal kennt den Befehl meist erst, wenn du dich neu angemeldet hast.")
                }
                Warn {
                    visible: dlg.sys.dbus !== true
                    text: qsTr("Die D-Bus-Schnittstelle ist nicht aktiv. Läuft die App ein zweites Mal?")
                }
                Divider {}
                SettingRow {
                    title: qsTr("Tastenkürzel")
                    hint: qsTr("Verbindet oder trennt von überall. Klick auf das Kürzel, um ein anderes zu wählen.")
                    Pressable {
                        id: keyBox
                        property bool recording: false
                        takesKeys: recording
                        width: Math.max(110, keyText.implicitWidth + 24)
                        height: 30
                        radius: 7
                        text: recording ? qsTr("Tasten drücken …") : dlg.sys.shortcutText || "–"
                        Accessible.name: qsTr("Tastenkürzel") + ": " + text
                        background: Rectangle {
                            radius: keyBox.radius
                            color: keyBox.recording ? Theme.accentSoft : keyBox.hovered ? Theme.fieldHover : Theme.field
                            border.color: keyBox.recording ? Theme.accent : "transparent"
                        }
                        Text { id: keyText; anchors.centerIn: parent; text: keyBox.text; color: Theme.text; font.pixelSize: 12 }
                        onClicked: { recording = true; if (!activeFocus) forceActiveFocus(Qt.MouseFocusReason) }
                        Keys.onPressed: event => {
                            if (!recording) return
                            event.accepted = true
                            if (event.isAutoRepeat) return       // the Return that started this is still held
                            if (event.key === Qt.Key_Escape) { recording = false; return }
                            const isModifier = [Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt, Qt.Key_Meta, Qt.Key_AltGr, Qt.Key_Super_L, Qt.Key_Super_R].indexOf(event.key) >= 0
                            if (isModifier) return
                            backend.setShortcutKey(event.key, event.modifiers)
                            recording = false
                        }
                        onActiveFocusChanged: if (!activeFocus) recording = false
                    }
                    ToggleSwitch { checked: dlg.sys.shortcutEnabled === true; onToggled: backend.setShortcutEnabled(checked); anchors.verticalCenter: parent.verticalCenter }
                }
                Note { visible: text !== ""; text: dlg.sys.shortcutError || ""; color: Theme.redText }
                Divider {}
                SettingRow {
                    title: qsTr("In den Systembereich schließen")
                    hint: qsTr("Das Fenster schließt sich, die App läuft im Systembereich weiter.")
                    ToggleSwitch { checked: dlg.app.closeToTray === true; onToggled: backend.setAppConfig("closeToTray", checked) }
                }
                Divider {}
                SettingRow {
                    title: qsTr("Weniger Animationen")
                    hint: qsTr("Karte und Verbindungslinie springen direkt, statt zu gleiten.")
                    ToggleSwitch { checked: dlg.app.reduceMotion === true; onToggled: backend.setAppConfig("reduceMotion", checked) }
                }
                Note {
                    visible: dlg.sys.autostart === true || dlg.sys.menuEntry === true
                    text: qsTr("Autostart und Menüeintrag starten %1. Verschiebst du den Ordner, starte die App danach einmal von dort: Sie berichtigt beides.").arg(dlg.sys.runScript)
                    font.pixelSize: 11
                    color: Theme.textFaint
                }
            }

            DiagnosticsPage {}

            // ---------- Konto ----------
            SettingsPage {
                SettingRow { title: qsTr("Angemeldet als"); hint: backend.account.name || "–" }
                Divider {}
                SettingRow { title: qsTr("Tarif"); hint: backend.account.plan || "–" }
                Divider {}
                SettingRow {
                    title: qsTr("Abmelden")
                    hint: qsTr("Trennt die VPN-Verbindung und meldet dich ab, auch in der offiziellen Proton-App.")
                    AppButton { kind: "danger"; text: qsTr("Abmelden"); implicitHeight: 34; onClicked: { dlg.close(); dlg.logoutRequested() } }
                }
                Item { implicitHeight: 40 }
                Text {
                    text: qsTr("Freie Software unter der GPL 3.0 oder neuer. Kein offizielles Produkt der Proton AG, nicht mit ihr verbunden. Proton und Proton VPN sind Marken der Proton AG. Nutzt Protons Linux-Bibliotheken (GPL 3.0). Karte: Natural Earth, world-atlas.")
                    color: Theme.textFaint; font.pixelSize: 11
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }
            }
        }
    }

    AppButton {
        anchors.top: parent.top
        anchors.right: parent.right
        anchors.margins: 10
        kind: "ghost"
        iconName: "window-close"
        Accessible.name: qsTr("Schließen")
        implicitHeight: 32
        leftPadding: 7
        rightPadding: 7
        onClicked: dlg.close()
    }
}
