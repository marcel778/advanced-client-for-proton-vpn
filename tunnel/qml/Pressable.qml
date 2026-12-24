// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls.Basic

// Base of everything that can be pressed: with the mouse, with Space or Enter, by a
// screen reader. Shows a frame while the keyboard is on it.
AbstractButton {
    id: control
    property real radius: Theme.radius
    // Whether the keyboard brought the focus here; coming back from a dialog or another
    // window changes nothing about it
    property bool byKeyboard: false
    // A click brought it: then Space and Enter do nothing. They may be meant for something
    // else, and would press the button once more.
    property bool byMouse: false
    readonly property bool marked: activeFocus && byKeyboard

    // false for all but one item of a group that is one stop for Tab
    property bool tabStop: true
    // true while the item takes every key itself
    property bool takesKeys: false
    signal reached()       // by an arrow key, from a neighbour

    // Moves the focus to a neighbour in the same row or column.
    function step(by) {
        const group = parent.children.filter(c => c instanceof Pressable && c.visible && c.enabled)
        const next = group[group.indexOf(control) + by]
        if (!next) return
        next.forceActiveFocus(Qt.TabFocusReason)
        next.reached()
    }
    function noteReason() {
        const mouse = focusReason === Qt.MouseFocusReason
        if (mouse || [Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason].includes(focusReason)
                || ListView.view && focusReason === Qt.OtherFocusReason) {       // a row gets no focus from a click
            byMouse = mouse
            byKeyboard = !mouse
        }
    }
    // As after a click: Space and Enter do nothing until the keyboard comes here again.
    function rest() {
        byMouse = true
        byKeyboard = false
    }
    function leaves(event) { return takesKeys || (event.modifiers & ~Qt.KeypadModifier) !== 0 }
    function pressKey(event) {
        if (leaves(event)) event.accepted = false
        else if (!byMouse && !event.isAutoRepeat) click()
    }
    function stepKey(event, by) {
        if (leaves(event) || ListView.view) event.accepted = false
        else step(by)
    }

    hoverEnabled: true
    focusPolicy: Qt.TabFocus       // a mouse click leaves the keyboard where it is
    activeFocusOnTab: tabStop || activeFocus       // Qt refuses to change it for the item in focus
    Accessible.name: text || ToolTip.text

    // The second half of a double click never counts: what it hits may only have come
    // up with the first. With a handler here Qt sends no clicked() for it.
    onDoubleClicked: {}
    // a hidden item would keep the keyboard and still react to Space
    onVisibleChanged: if (!visible) focus = false
    onFocusReasonChanged: noteReason()
    onActiveFocusChanged: if (activeFocus) noteReason()
    // what is not accepted here goes to the button itself, which would count a held key many times
    Keys.onSpacePressed: event => event.accepted = !takesKeys && (byMouse || event.isAutoRepeat)
    Keys.onReturnPressed: event => pressKey(event)
    Keys.onEnterPressed: event => pressKey(event)
    Keys.onLeftPressed: event => stepKey(event, -1)
    Keys.onRightPressed: event => stepKey(event, 1)

    FocusFrame { visible: control.marked; radius: control.radius }
}
