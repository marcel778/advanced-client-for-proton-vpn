// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls.Basic

// Tooltip for texts with names in them: plain text, see Note.qml.
ToolTip {
    id: tip
    contentItem: Text {
        text: tip.text; textFormat: Text.PlainText
        font: tip.font; color: tip.palette.toolTipText; wrapMode: Text.Wrap
    }
}
