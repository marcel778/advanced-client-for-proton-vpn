// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later
pragma Singleton
import QtQuick
import QtQuick.Controls.Basic

QtObject {
    // surfaces
    readonly property color window: "#1c1c24"
    readonly property color sidebar: "#21212b"
    readonly property color sea: "#14141b"
    readonly property color land: "#272734"
    readonly property color landBorder: "#191920"
    readonly property color card: "#1f1f29"
    readonly property color cardBorder: "#34343f"
    readonly property color field: "#2a2a36"
    readonly property color fieldHover: "#32323f"
    readonly property color line: "#2f2f3a"
    readonly property color rowHover: "#2a2a36"
    readonly property color rowSelected: "#2f2c4a"

    // text
    readonly property color text: "#e6e6ee"
    readonly property color textMuted: "#8a8a9c"
    readonly property color textFaint: "#6e6e80"

    // accent (violet)
    readonly property color accent: "#6d64d8"
    readonly property color accentHover: "#7d75e0"
    readonly property color accentText: "#c9c6f5"
    readonly property color accentSoft: "#34344a"

    // states
    readonly property color green: "#5DCAA5"
    readonly property color greenBg: "#1d3a31"
    readonly property color greenText: "#9FE1CB"
    readonly property color amber: "#EF9F27"
    readonly property color amberBg: "#3a3320"
    readonly property color amberText: "#FAC775"
    readonly property color red: "#E24B4A"
    readonly property color redBg: "#3a2424"
    readonly property color redButton: "#4a2626"
    readonly property color redButtonHover: "#5a2c2c"
    readonly property color redText: "#F09595"
    readonly property color dot: "#5a5a72"

    readonly property int radius: 8
    readonly property int radiusLarge: 12

    // True during the second press of a double click (set in Main.qml). It must not close the
    // dialog or menu that the first one has opened.
    property bool secondPress: false
    readonly property int closePolicy: secondPress ? Popup.CloseOnEscape : Popup.CloseOnEscape | Popup.CloseOnPressOutside

    // Brings a ListModel in line with an array of objects. If the entries are
    // the same ones in the same order (compared by `key`), only their values
    // are updated: the view keeps its delegates, scroll position and hover.
    // Assigning a new array as a view's model would rebuild everything.
    function syncModel(model, items, key) {
        items = items || []
        let same = model.count === items.length
        for (let i = 0; same && i < items.length; i++)
            same = model.get(i)[key] === items[i][key]
        if (same) {
            for (let i = 0; i < items.length; i++) model.set(i, items[i])
        } else {
            model.clear()
            for (let i = 0; i < items.length; i++) model.append(items[i])
        }
    }

    // Whether a country has a server that works now and fits the filters (see filters.py)
    function usable(country, feature, secureCore) {
        if (!feature && !secureCore) return !country.locked
        return country[secureCore ? "secureCore" + (feature ? "_" + feature : "") : feature] === true
    }

    // Scrolls a Flickable so that an item in it is in view: keyboard focus can go to one
    // that is not. Not for a mouse click, the item would move away under the pointer.
    function reveal(flick, item) {
        let parent = item
        while (parent && parent !== flick.contentItem) parent = parent.parent
        if (!parent || item.byKeyboard === false || item.visualFocus === false) return
        const top = item.mapToItem(flick.contentItem, 0, 0).y - 12
        const bottom = top + item.height + 24
        if (top < flick.contentY) flick.contentY = Math.max(flick.originY, top)
        else if (bottom > flick.contentY + flick.height)
            flick.contentY = Math.min(flick.originY + flick.contentHeight, bottom) - flick.height
    }

    function loadColor(load) {
        if (load < 0) return textFaint
        if (load < 50) return green
        if (load < 75) return amber
        return red
    }

    function formatRate(bytesPerSecond) {
        const loc = Qt.locale(Qt.uiLanguage)
        if (bytesPerSecond >= 1048576) return qsTr("%1 MB/s").arg((bytesPerSecond / 1048576).toLocaleString(loc, 'f', 1))
        if (bytesPerSecond >= 1024) return qsTr("%1 KB/s").arg(Math.round(bytesPerSecond / 1024))
        return qsTr("%1 B/s").arg(Math.round(bytesPerSecond))
    }

    function formatBytes(bytes) {
        const loc = Qt.locale(Qt.uiLanguage)
        if (bytes >= 1073741824) return qsTr("%1 GB").arg((bytes / 1073741824).toLocaleString(loc, 'f', 2))
        if (bytes >= 1048576) return qsTr("%1 MB").arg((bytes / 1048576).toLocaleString(loc, 'f', 1))
        return qsTr("%1 KB").arg(Math.round(bytes / 1024))
    }

    function formatDuration(ms) {
        const s = Math.max(0, Math.floor(ms / 1000))
        const pad = n => (n < 10 ? "0" : "") + n
        return pad(Math.floor(s / 3600)) + ":" + pad(Math.floor(s / 60) % 60) + ":" + pad(s % 60)
    }

    // "2 h 14 min", "45 min", "unter 1 min"
    function formatSpan(seconds) {
        const m = Math.floor(seconds / 60)
        if (m < 1) return seconds > 0 ? qsTr("unter 1 min") : qsTr("%1 min").arg(0)
        if (m < 60) return qsTr("%1 min").arg(m)
        const h = Math.floor(m / 60)
        return m % 60 ? qsTr("%1 h %2 min").arg(h).arg(m % 60) : qsTr("%1 h").arg(h)
    }

    function formatCount(n) {
        return Number(n || 0).toLocaleString(Qt.locale(Qt.uiLanguage), 'f', 0)
    }
}
