// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

// One bar per day, with the figures of the day under the mouse.
Item {
    id: chart
    property var days: []                 // [{ label, date, today, ... }]
    property string key                   // the figure the bars show
    property real least: 1                // the scale reaches at least to here
    property var describe: day => ""
    readonly property real most: Math.max(least, ...days.map(d => d[key]))
    Layout.fillWidth: true
    implicitHeight: 150
    Row {
        id: bars
        anchors.fill: parent
        anchors.bottomMargin: 20
        spacing: 6
        readonly property real barWidth: (width - spacing * (chart.days.length - 1)) / Math.max(1, chart.days.length)
        Repeater {
            model: chart.days.length      // the bars stay when only the figures change
            delegate: Item {
                id: bar
                required property int index
                readonly property var day: chart.days[index] || ({ label: "", date: "2000-01-01", today: false })
                readonly property real value: day[chart.key] || 0
                width: bars.barWidth
                height: bars.height
                Rectangle {
                    anchors.bottom: parent.bottom
                    width: parent.width
                    height: Math.max(bar.value > 0 ? 3 : 1, (parent.height - 4) * bar.value / chart.most)
                    radius: 3
                    color: barArea.containsMouse ? Theme.accentHover : bar.day.today ? Theme.accent : bar.value > 0 ? "#4a4688" : Theme.line
                }
                Text {
                    anchors.top: parent.bottom
                    anchors.topMargin: 4
                    anchors.horizontalCenter: parent.horizontalCenter
                    text: bar.day.label
                    color: bar.day.today ? Theme.text : Theme.textFaint
                    font.pixelSize: 10
                }
                MouseArea { id: barArea; anchors.fill: parent; hoverEnabled: true }
                ToolTip.visible: barArea.containsMouse
                ToolTip.text: barArea.containsMouse
                    ? new Date(day.date + "T12:00").toLocaleDateString(Qt.locale(Qt.uiLanguage), qsTr("d. MMM")) + "  " + chart.describe(day) : ""
            }
        }
    }
}
