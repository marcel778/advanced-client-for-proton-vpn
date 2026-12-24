// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Layouts

// Overlay card at the top of the map: protection state and live numbers.
Rectangle {
    id: card
    property var status: backend.status
    property var account: backend.account
    property var settings: backend.settings
    property var traffic: backend.traffic
    property real now: Date.now()

    readonly property string st: status.state
    readonly property bool connected: st === "connected"
    // automatic reconnection: waiting for the next attempt, or attempting
    readonly property bool waitingRetry: st === "error" && status.reconnectAt > 0
    readonly property bool reconnecting: waitingRetry || (st === "connecting" && status.reconnectAttempt > 0)
    readonly property bool busy: st === "connecting" || st === "disconnecting" || waitingRetry
    readonly property bool paused: st === "disconnected" && status.pausedUntil > 0
    // the permanent kill switch blocks everything as long as there is no VPN
    readonly property bool blocked: (st === "disconnected" || st === "error") && settings.killSwitchInForce === 2
    readonly property string error: st === "error" ? status.error || qsTr("Die Verbindung ist fehlgeschlagen.")
                                  : st === "disconnected" ? status.error : ""

    signal detailsRequested()

    radius: Theme.radiusLarge
    color: Theme.card
    border.color: Theme.cardBorder
    border.width: 1
    implicitHeight: content.implicitHeight + 26

    // The card lies on top of the map: keep clicks, hover and the wheel from
    // reaching the country dots underneath (a click there would connect).
    MouseArea { anchors.fill: parent; hoverEnabled: true; acceptedButtons: Qt.AllButtons; onWheel: wheel => wheel.accepted = true }

    Timer {
        interval: 1000
        repeat: true
        running: card.connected || card.waitingRetry || card.paused
        triggeredOnStart: true
        onTriggered: card.now = Date.now()
    }

    function protocolLabel() {
        if (status.protocol) return status.protocol
        const list = settings.protocols || []
        const hit = list.find(p => p.value === settings.protocol)
        return hit ? hit.label : (settings.protocol || "–")
    }

    ColumnLayout {
        id: content
        anchors.fill: parent
        anchors.margins: 13
        anchors.leftMargin: 16
        anchors.rightMargin: 16
        spacing: 8

        RowLayout {
            spacing: 8
            Rectangle {
                id: pill
                implicitHeight: 24
                implicitWidth: pillRow.implicitWidth + 20
                radius: 12
                readonly property bool green: backend.coverage === "full"
                readonly property bool amber: card.connected || card.busy || card.paused
                color: green ? Theme.greenBg : amber ? Theme.amberBg : Theme.redBg
                Behavior on color { ColorAnimation { duration: 300 } }
                Row {
                    id: pillRow
                    anchors.centerIn: parent
                    spacing: 6
                    readonly property color fg: pill.green ? Theme.greenText : pill.amber ? Theme.amberText : Theme.redText
                    Icon {
                        name: pill.green ? "security-high" : card.paused ? "media-playback-pause" : pill.amber ? "security-medium" : "security-low"
                        color: pillRow.fg
                        size: 15
                        anchors.verticalCenter: parent.verticalCenter
                    }
                    Text {
                        text: backend.coverage === "diverted" ? qsTr("Nicht vollständig geschützt")
                            : backend.coverage === "chosen" ? qsTr("Nur ausgewählte Apps geschützt")
                            : card.connected ? qsTr("Geschützt")
                            : card.paused ? qsTr("Pausiert")
                            : card.waitingRetry ? qsTr("Verbindung unterbrochen")
                            : card.reconnecting ? qsTr("Verbinde erneut … (Versuch %1)").arg(card.status.reconnectAttempt)
                            : card.st === "connecting" ? qsTr("Verbinde …")
                            : card.st === "disconnecting" ? qsTr("Trenne …")
                            : card.st === "error" ? qsTr("Verbindung fehlgeschlagen") : qsTr("Nicht geschützt")
                        color: pillRow.fg
                        font.pixelSize: 12
                        anchors.verticalCenter: parent.verticalCenter
                    }
                }
            }
            Item { Layout.fillWidth: true }
            Text {
                visible: (card.connected && card.status.since > 0) || card.waitingRetry || card.paused
                text: card.waitingRetry
                      ? qsTr("Neuer Versuch in %1 s").arg(Math.max(1, Math.ceil((card.status.reconnectAt - card.now) / 1000)))
                      : card.paused ? qsTr("verbindet wieder in %1").arg(Theme.formatDuration(Math.max(0, card.status.pausedUntil - card.now)))
                      : qsTr("seit %1").arg(Theme.formatDuration(card.now - card.status.since))
                color: Theme.textMuted
                font.pixelSize: 12
                font.features: { "tnum": 1 }
            }
            AppButton {
                visible: card.connected
                kind: "ghost"; iconName: "view-statistics"; text: qsTr("Details"); implicitHeight: 26; fontSize: 12
                leftPadding: 8; rightPadding: 8
                onClicked: card.detailsRequested()
            }
        }

        Text {
            textFormat: Text.PlainText
            Layout.fillWidth: true
            // messages end with what to do: the card grows instead of cutting them off
            wrapMode: Text.WordWrap
            maximumLineCount: 4
            elide: Text.ElideRight
            font.pixelSize: text.length > 90 ? 16 : 21     // why the app gave up takes a few lines
            color: Theme.text
            text: {
                if (card.error) return card.error
                if (card.blocked) return qsTr("Internet durch den Kill Switch gesperrt, bis das VPN verbindet")
                if (card.paused) return qsTr("VPN pausiert bis %1, deine echte IP-Adresse ist sichtbar").arg(new Date(card.status.pausedUntil).toLocaleTimeString(Qt.locale(Qt.uiLanguage), "HH:mm"))
                if (card.st === "disconnected") return qsTr("Deine echte IP-Adresse ist sichtbar")
                const parts = [card.status.countryName, card.status.city, card.status.server].filter(x => x)
                return parts.join(" · ")
            }
        }

        Warn {
            visible: backend.coverage === "diverted"
            text: qsTr("Ein Teil deines Verkehrs läuft am VPN vorbei, weil dein Netz eigene Wege vorgibt. Nutze ein anderes Netz, etwa den Hotspot deines Handys.")
        }
        Warn {
            visible: card.status.staleDns
            text: qsTr("Webseiten öffnen sich womöglich nicht: Der NetworkManager deines Systems hält den DNS-Server einer beendeten VPN-Verbindung fest. Starte den Rechner neu oder gib im Terminal ein: sudo systemctl restart NetworkManager")
        }
        Note {       // whether anything gets out after an error
            visible: card.error !== ""
            text: card.blocked ? qsTr("Internet durch den Kill Switch gesperrt, bis das VPN verbindet")
                : card.st === "error" && card.status.blocked
                  ? qsTr("Das Internet ist gesperrt, bis das VPN wieder verbindet oder du trennst.")
                : card.st === "error" && card.status.noNames
                  ? qsTr("Dein Verkehr läuft jetzt ohne VPN. Webseiten öffnen sich meist erst, wenn das VPN wieder verbindet oder du trennst.")
                  : qsTr("Dein Verkehr läuft jetzt ohne VPN.")
        }

        GridLayout {
            Layout.fillWidth: true
            columns: 4
            columnSpacing: 12
            rowSpacing: 8

            component Stat: ColumnLayout {
                id: stat
                property string label
                property string value
                property string iconName: ""
                property bool copyable: false
                spacing: 1
                Layout.fillWidth: true
                Layout.preferredWidth: 1
                Layout.alignment: Qt.AlignTop
                Row {
                    spacing: 4
                    Icon { visible: parent.parent.iconName !== ""; name: parent.parent.iconName; size: 12; color: Theme.textMuted; anchors.verticalCenter: parent.verticalCenter }
                    Text { text: parent.parent.label; color: Theme.textMuted; font.pixelSize: 11 }
                }
                CopyValue {
                    value: stat.value
                    label: stat.label
                    copyable: stat.copyable
                    onCopied: backend.showMessage(qsTr("%1 %2 kopiert.").arg(stat.label).arg(stat.value))
                }
            }

            // disconnected
            Stat { visible: !card.connected; label: card.busy ? qsTr("Server") : qsTr("IP-Adresse"); value: card.busy ? card.status.server : card.account.homeIp }
            Stat { visible: !card.connected; label: card.busy ? qsTr("Auslastung") : qsTr("Standort"); value: card.busy ? (card.status.load >= 0 ? card.status.load + " %" : "") : card.account.homeCountry }
            Stat { visible: !card.connected; label: card.busy ? qsTr("Ziel") : qsTr("Anbieter"); value: card.busy ? card.status.countryName : card.account.homeIsp }
            Stat { visible: !card.connected; label: qsTr("Protokoll"); value: card.protocolLabel() }

            // connected
            Stat {
                readonly property bool tor: (card.status.features || []).indexOf("tor") >= 0
                visible: card.connected
                label: card.status.ipFromServer ? qsTr("IP laut Server") : qsTr("Neue IP")
                value: tor ? qsTr("Tor-Ausgang, wechselt") : card.status.ip
                copyable: !tor
            }
            Stat { visible: card.connected; label: qsTr("Auslastung"); value: card.status.load >= 0 ? card.status.load + " %" : "" }
            Stat { visible: card.connected; label: qsTr("Protokoll"); value: card.protocolLabel() }
            Stat {
                visible: card.connected
                label: card.status.forwardedPort ? qsTr("Weitergeleiteter Port") : qsTr("Funktionen")
                copyable: card.status.forwardedPort > 0
                value: card.status.forwardedPort ? String(card.status.forwardedPort)
                     : (card.status.features || []).map(f => ({p2p: "P2P", tor: "Tor", secureCore: "Secure Core", streaming: "Streaming"})[f]).join(", ")
            }
            Stat { visible: card.connected; label: qsTr("Download"); iconName: "arrow-down"; value: Theme.formatRate(card.traffic.rx || 0) }
            Stat { visible: card.connected; label: qsTr("Upload"); iconName: "arrow-up"; value: Theme.formatRate(card.traffic.tx || 0) }
            Stat { visible: card.connected; label: qsTr("Empfangen"); value: card.traffic.rxTotal ? Theme.formatBytes(card.traffic.rxTotal) : "" }
            Stat { visible: card.connected; label: qsTr("Gesendet"); value: card.traffic.txTotal ? Theme.formatBytes(card.traffic.txTotal) : "" }
        }
    }
}
