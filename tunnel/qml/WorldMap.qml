// SPDX-FileCopyrightText: 2026 marcel778 and contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Shapes
import QtQuick.Controls.Basic

// World map with a camera that glides to the connection. The encrypted tunnel
// (you -> [Secure Core entry ->] server) is drawn as a tube, the open last
// stretch to the website as a thin line. Requests run out and answers run back
// along the same way.
Item {
    id: root
    clip: true

    // inputs
    property var status: backend.status
    property var account: backend.account
    property var countries: backend.countries
    property string focusCode: ""          // country opened in the sidebar
    property real topInset: 0              // space covered by overlays
    property real bottomInset: 0
    property bool reduceMotion: backend.appConfig.reduceMotion === true
    property string feature: ""            // filters chosen in the sidebar
    property bool secureCore: false
    signal countryPicked(string code)

    // projection (Web-Mercator, same as tools/build_map.py)
    readonly property var info: backend.mapInfo()
    readonly property real mapW: info.width
    readonly property real mapH: info.height
    readonly property real yTop: mercY(info.topLat)

    function mercY(lat) {
        const r = Math.max(-85, Math.min(85, lat)) * Math.PI / 180
        return mapW / (2 * Math.PI) * Math.log(Math.tan(Math.PI / 4 + r / 2))
    }
    function project(lat, lon) { return Qt.point((lon + 180) / 360 * mapW, yTop - mercY(lat)) }

    // camera
    property real camX: mapW / 2
    property real camY: mapH / 2
    property real camZoom: 1
    property bool animateCam: false
    property bool userMoved: false
    readonly property real baseScale: Math.max(width, 1) / mapW
    readonly property real s: baseScale * camZoom
    readonly property real viewCenterY: topInset + (height - topInset - bottomInset) / 2
    readonly property int camDuration: reduceMotion ? 0 : 1200

    Behavior on camX { enabled: root.animateCam; NumberAnimation { duration: root.camDuration; easing.type: Easing.InOutCubic } }
    Behavior on camY { enabled: root.animateCam; NumberAnimation { duration: root.camDuration; easing.type: Easing.InOutCubic } }
    Behavior on camZoom { id: zoomMove; enabled: root.animateCam; NumberAnimation { duration: root.camDuration; easing.type: Easing.InOutCubic } }

    function toScreen(p) {
        return Qt.point(width / 2 + (p.x - camX) * s, viewCenterY + (p.y - camY) * s)
    }

    // connection geometry
    readonly property string connState: status.state
    readonly property bool hasTarget: connState !== "disconnected" && status.countryCode !== "" && (status.lat !== 0 || status.lon !== 0)
    readonly property bool connected: connState === "connected"
    readonly property point homeMap: project(account.homeLat, account.homeLon)
    readonly property point targetMap: hasTarget ? project(status.lat, status.lon) : homeMap
    // Secure Core: the traffic enters in CH/IS/SE first, then leaves in the target country
    readonly property bool hasVia: hasTarget && (status.entryCode || "") !== "" && (status.entryLat !== 0 || status.entryLon !== 0)
    readonly property point viaMap: hasVia ? project(status.entryLat, status.entryLon) : homeMap
    readonly property var routeMap: hasTarget ? (hasVia ? [homeMap, viaMap, targetMap] : [homeMap, targetMap]) : [homeMap]
    // The website has no real location: it sits a little behind the exit server,
    // where the last tunnel leg points, so the route reads as one way out.
    readonly property point webMap: {
        const pts = routeMap
        if (!hasTarget || pts.length < 2) return homeMap
        const n = routeNormals(pts)
        const last = pts.length - 2
        // map units, not pixels: without ctrlFor's minimum bend of 28 (meant as pixels)
        const c = ctrlFor(pts[last], pts[last + 1], n[last], 1, 0)
        let dx = targetMap.x - c.x, dy = targetMap.y - c.y
        let d = Math.hypot(dx, dy)
        if (d < 1e-6) { dx = 1; dy = 0; d = 1 }
        // lean upwards: below the map sit the legend, the zoom buttons and the bottom bar
        dx = dx / d; dy = dy / d - 0.6
        d = Math.max(Math.hypot(dx, dy), 1e-6)
        const leg = Math.hypot(targetMap.x - pts[last].x, targetMap.y - pts[last].y)
        const len = Math.min(Math.max(leg * 0.35, mapW * 0.012), mapW * 0.05)
        return Qt.point(targetMap.x + dx / d * len, Math.max(0, Math.min(mapH, targetMap.y + dy / d * len)))
    }
    readonly property point webPt: toScreen(webMap)
    readonly property point homePt: toScreen(homeMap)
    readonly property point viaPt: toScreen(viaMap)
    readonly property point targetPt: toScreen(targetMap)

    // Bend each leg sideways (perpendicular to the line). The first leg bends
    // upwards; later legs bend to the same side of the direction of travel, so a
    // Secure Core detour that comes back (DE -> SE -> DE) draws a loop instead of
    // running back over itself.
    function bendNormal(a, b, flip) {
        const dx = b.x - a.x, dy = b.y - a.y
        const d = Math.max(Math.hypot(dx, dy), 0.001)
        let nx = -dy / d, ny = dx / d
        if (flip === undefined) flip = ny > 0 || (Math.abs(ny) < 1e-6 && nx < 0)
        if (flip) { nx = -nx; ny = -ny }
        return { nx: nx, ny: ny, d: d, flip: flip }
    }
    function routeNormals(pts) {
        const out = []
        for (let i = 0; i + 1 < pts.length; i++)
            out.push(bendNormal(pts[i], pts[i + 1], i === 0 ? undefined : out[0].flip))
        return out
    }
    function ctrlFor(a, b, n, k, minBend) {
        const bend = Math.max(minBend === undefined ? 28 : minBend, n.d * 0.32) * k
        return Qt.point((a.x + b.x) / 2 + n.nx * bend, (a.y + b.y) / 2 + n.ny * bend)
    }
    function makeLegs(k) {
        const pts = hasVia ? [homePt, viaPt, targetPt] : [homePt, targetPt]
        const normals = routeNormals(pts)
        const out = []
        for (let i = 0; i + 1 < pts.length; i++) out.push({ a: pts[i], c: ctrlFor(pts[i], pts[i + 1], normals[i], k), b: pts[i + 1] })
        return out
    }
    readonly property var legs: makeLegs(1)       // the tunnel, you -> server
    readonly property var webLeg: ({ a: targetPt, c: Qt.point((targetPt.x + webPt.x) / 2, (targetPt.y + webPt.y) / 2), b: webPt })
    // the whole way, out and back
    readonly property var outLegs: legs.concat([webLeg])
    readonly property var backLegs: {
        const out = []
        for (let i = outLegs.length - 1; i >= 0; i--) out.push({ a: outLegs[i].b, c: outLegs[i].c, b: outLegs[i].a })
        return out
    }
    // t from 0 (start) to 1 (end), across all legs
    function quadOn(ls, t) {
        const n = ls.length
        const seg = Math.min(Math.floor(t * n), n - 1)
        const lt = t * n - seg
        const l = ls[seg], u = 1 - lt
        return Qt.point(u * u * l.a.x + 2 * u * lt * l.c.x + lt * lt * l.b.x,
                        u * u * l.a.y + 2 * u * lt * l.c.y + lt * lt * l.b.y)
    }
    function quad(t) { return quadOn(legs, t) }

    property real arcProgress: 0
    property real openProgress: 0
    property real packetPhase: 0
    readonly property int packetDuration: 7000    // one trip of a packet, ms
    readonly property var arcPoints: {
        const pts = []
        const n = 48 * legs.length
        for (let i = 0; i <= n; i++) pts.push(quad(arcProgress * i / n))
        return pts
    }
    readonly property var openPoints: {
        const pts = []
        for (let i = 0; i <= 12; i++) pts.push(quadOn([webLeg], openProgress * i / 12))
        return pts
    }
    // the open stretch to the website appears once the tunnel is up
    readonly property bool showOpen: hasTarget && connected && arcProgress >= 1
    onShowOpenChanged: {
        if (!showOpen) { drawOpen.stop(); openProgress = 0 }
        else if (reduceMotion) openProgress = 1
        else drawOpen.restart()
    }
    NumberAnimation {
        id: drawOpen
        target: root; property: "openProgress"
        from: 0; to: 1; duration: 500; easing.type: Easing.OutCubic
    }

    NumberAnimation {
        id: drawArc
        target: root; property: "arcProgress"
        from: 0; to: 1; duration: 1100; easing.type: Easing.InOutCubic
    }
    // tools/screenshot.py sets packetPhase itself to record the animation frame by frame
    property bool freezePackets: false
    // What moves all the time shares one clock with few steps a second. An animation takes a step
    // for each picture of the screen, and each step draws the whole window again: with 75 Hz, that
    // kept a quarter of a processor core busy for as long as the window was open. Beside or behind
    // the window somebody works with, the map stands still.
    property real clock: 0                        // ms
    Timer {
        id: ticker
        property real last: 0
        interval: 50
        repeat: true
        running: !root.reduceMotion && root.visible && backend.windowShown && root.Window.active
        onRunningChanged: last = Date.now()
        onTriggered: {
            const now = Date.now()
            // after a pause of the computer, or when its clock is set, go on from where it was
            const step = Math.max(0, Math.min(now - last, 200))
            last = now
            root.clock += step
            if (root.connected && !root.freezePackets)
                root.packetPhase = (root.packetPhase + step / root.packetDuration) % 1
        }
    }

    // ---------- camera targets ----------
    function fitTo(points, maxZoom, minZoom) {
        let minX = 1e9, minY = 1e9, maxX = -1e9, maxY = -1e9
        for (const p of points) {
            minX = Math.min(minX, p.x); maxX = Math.max(maxX, p.x)
            minY = Math.min(minY, p.y); maxY = Math.max(maxY, p.y)
        }
        const availW = Math.max(width - 140, 100)
        // 44 px more at the bottom keep the route clear of the legend and the zoom buttons
        const availH = Math.max(height - topInset - bottomInset - 134, 80)
        const bw = Math.max(maxX - minX, 1e-3) * baseScale
        const bh = Math.max(maxY - minY, 1e-3) * baseScale
        // the target zoom from here on: with animateCam, reading camZoom back
        // would give the value the animation is at right now
        const zoom = Math.max(minZoom === undefined ? 1.05 : minZoom, Math.min(maxZoom, availW / bw, availH / bh))
        camZoom = zoom
        camX = (minX + maxX) / 2
        camY = (minY + maxY) / 2 + 22 / (baseScale * zoom)
    }

    // A new connection wins over the country opened in the sidebar: picking a
    // server on a country page shows the whole route, not just that country.
    property bool followRoute: true
    readonly property string focusShown: followRoute ? "" : focusCode

    function updateCamera() {
        if (width <= 0 || height <= 0) return
        userMoved = false
        const focus = focusShown ? countries.find(c => c.code === focusShown) : null
        if (focus) {
            const pts = [project(focus.lat, focus.lon)]
            fitTo(pts, 7)
        } else if (hasTarget) {
            // the route plus the top of each arc, zoomed out as far as needed
            const pts = routeMap.slice()
            const normals = routeNormals(routeMap)
            for (let i = 0; i + 1 < routeMap.length; i++) {
                const a = routeMap[i], b = routeMap[i + 1], n = normals[i]
                pts.push(Qt.point((a.x + b.x) / 2 + n.nx * n.d * 0.17, (a.y + b.y) / 2 + n.ny * n.d * 0.17))
            }
            pts.push(webMap)
            fitTo(pts, 7.5, 0.3)
        } else {
            fitTo([homeMap], 4.6)
        }
    }

    property string lastState: ""
    property string lastServer: ""
    function onConnectionChanged() {
        const target = status.server
        const startsDrawing = (connState === "connecting" && (lastState !== "connecting" || target !== lastServer))
                           || (connState === "connected" && lastState !== "connecting" && lastState !== "connected")
        if (startsDrawing) {
            if (reduceMotion) arcProgress = 1
            else drawArc.restart()
        }
        if (connState !== "disconnected" && (target !== lastServer || lastState === "disconnected"))
            followRoute = true
        if (connState !== lastState || target !== lastServer) updateCamera()
        lastState = connState
        lastServer = target
    }

    Connections {
        target: backend
        function onStatusChanged() { root.onConnectionChanged() }
        function onAccountChanged() { if (!root.userMoved) root.updateCamera() }
    }
    onFocusCodeChanged: {
        followRoute = focusCode === ""
        updateCamera()
    }
    onWidthChanged: if (!userMoved) Qt.callLater(updateCamera)
    onHeightChanged: if (!userMoved) Qt.callLater(updateCamera)
    Component.onCompleted: {
        Theme.syncModel(dotModel, countries, "code")
        updateCamera()
        onConnectionChanged()
        animateCam = true
    }

    // ---------- drawing ----------
    Rectangle { anchors.fill: parent; color: Theme.sea }

    Item {
        id: world
        width: root.mapW
        height: root.mapH
        transform: Matrix4x4 {
            matrix: Qt.matrix4x4(root.s, 0, 0, root.width / 2 - root.camX * root.s,
                                 0, root.s, 0, root.viewCenterY - root.camY * root.s,
                                 0, 0, 1, 0,
                                 0, 0, 0, 1)
        }

        Repeater {
            model: backend.worldPaths()
            delegate: Shape {
                required property string modelData
                anchors.fill: parent
                asynchronous: true
                ShapePath {
                    fillColor: Theme.land
                    strokeColor: Theme.landBorder
                    strokeWidth: 0.3
                    joinStyle: ShapePath.RoundJoin
                    PathSvg { path: modelData }
                }
            }
        }

        // highlighted country (opened in the sidebar or connected)
        Shape {
            id: highlight
            anchors.fill: parent
            readonly property string code: root.focusShown || (root.hasTarget ? root.status.countryCode : "")
            opacity: code ? 1 : 0
            Behavior on opacity { NumberAnimation { duration: 400 } }
            ShapePath {
                fillColor: root.connected && !root.focusShown ? "#22483d" : "#353150"
                strokeColor: root.connected && !root.focusShown ? "#3c7a66" : "#5a54a0"
                strokeWidth: 0.35
                PathSvg { path: backend.countryPath(highlight.code) }
            }
        }
    }

    // country dots; the model is updated in place, so new server loads don't
    // rebuild every dot (and close the tooltip under the mouse)
    ListModel { id: dotModel }
    onCountriesChanged: Theme.syncModel(dotModel, countries, "code")
    Repeater {
        model: dotModel
        delegate: Item {
            id: dotItem
            required property var model
            readonly property var modelData: model
            readonly property point p: root.toScreen(root.project(modelData.lat, modelData.lon))
            readonly property bool isTarget: root.hasTarget && modelData.code === root.status.countryCode
            readonly property bool isFocus: modelData.code === root.focusCode
            readonly property bool usable: Theme.usable(modelData, root.feature, root.secureCore)
            x: p.x - width / 2
            y: p.y - height / 2
            width: 18
            height: 18
            // not under the overlays (status card, bottom bar) either
            readonly property bool isVia: root.hasVia && modelData.code === root.status.entryCode
            visible: !isTarget && !isVia && p.x > -20 && p.x < root.width + 20
                     && p.y > root.topInset - 6 && p.y < root.height - root.bottomInset + 6
            z: 2

            Rectangle {
                anchors.centerIn: parent
                width: dotArea.containsMouse || dotItem.isFocus ? 9 : 7
                height: width
                radius: width / 2
                color: dotItem.isFocus ? Theme.accent
                     : !dotItem.usable ? "#3d3d4c"
                     : dotArea.containsMouse ? Theme.accentText : Theme.dot
                border.color: Theme.sea
                border.width: 1.5
                Behavior on width { NumberAnimation { duration: 120 } }
            }
            MouseArea {
                id: dotArea
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                // with a filter on, a message says that no server fits
                onClicked: if (dotItem.usable || root.feature || root.secureCore) root.countryPicked(dotItem.modelData.code)
                onDoubleClicked: {}     // no clicked() for the second half, see Pressable
            }
            NameTip {
                visible: dotArea.containsMouse
                delay: 250
                readonly property var country: dotItem.modelData
                text: dotItem.usable && country.load >= 0 ? qsTr("%1 · Auslastung %2 % · Klick verbindet").arg(country.name).arg(country.load)
                    : country.name + " · " + (dotItem.usable ? qsTr("Verbinden") : country.maintenance ? qsTr("In Wartung")
                      : country.locked || !root.account.tier ? qsTr("Nur mit Plus") : qsTr("Kein passender Server"))
            }
        }
    }

    // the tunnel: a wide translucent tube with a thin line in the middle
    readonly property color tunnelColor: connected ? Theme.green
                                       : connState === "error" && !(status.reconnectAt > 0) ? Theme.red : Theme.amber
    Shape {
        id: arc
        anchors.fill: parent
        z: 3
        opacity: root.hasTarget ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: 350 } }
        ShapePath {
            fillColor: "transparent"
            strokeColor: Qt.rgba(root.tunnelColor.r, root.tunnelColor.g, root.tunnelColor.b, 0.22)
            strokeWidth: 12
            capStyle: ShapePath.RoundCap
            joinStyle: ShapePath.RoundJoin
            PathPolyline { path: root.arcPoints }
        }
        ShapePath {
            fillColor: "transparent"
            strokeColor: root.tunnelColor
            strokeWidth: 1.4
            capStyle: ShapePath.RoundCap
            joinStyle: ShapePath.RoundJoin
            PathPolyline { path: root.arcPoints }
        }
    }
    // a lock in the middle of each tunnel leg
    Repeater {
        // a count, not the legs: they change with every camera step
        model: root.connected && root.hasTarget && root.arcProgress >= 1 ? root.legs.length : 0
        delegate: Rectangle {
            required property int index
            readonly property point p: root.legs[index] ? root.quadOn([root.legs[index]], 0.5) : Qt.point(-99, -99)
            z: 4
            x: p.x - width / 2
            y: p.y - height / 2
            width: 20; height: 20; radius: 10
            color: Theme.sea
            border.color: Theme.green
            border.width: 1
            Icon { anchors.centerIn: parent; name: "object-locked-symbolic"; color: Theme.green; size: 12 }
        }
    }

    // the open stretch from the exit server to the website
    Shape {
        anchors.fill: parent
        z: 3
        visible: root.openProgress > 0
        ShapePath {
            fillColor: "transparent"
            strokeColor: Theme.textMuted
            strokeWidth: 1.4
            capStyle: ShapePath.RoundCap
            strokeStyle: ShapePath.DashLine
            dashPattern: [3, 3]
            PathPolyline { path: root.openPoints }
        }
    }
    Item {
        z: 5
        visible: root.openProgress > 0
        opacity: root.openProgress
        x: root.webPt.x
        y: root.webPt.y
        Rectangle {
            anchors.centerIn: parent
            width: 22; height: 22; radius: 11
            color: Theme.card
            border.color: Theme.textMuted
            border.width: 1
            Icon { anchors.centerIn: parent; name: "internet-web-browser-symbolic"; color: Theme.textMuted; size: 14 }
        }
        Text {
            x: 15; y: -7
            text: qsTr("Webseite")
            color: Theme.textMuted
            font.pixelSize: 11
            style: Text.Outline
            styleColor: Theme.sea
        }
    }

    // requests run out to the website, answers come back the same way
    Repeater {
        model: 3
        delegate: Rectangle {
            required property int index
            readonly property point p: root.quadOn(root.outLegs, (root.packetPhase + index / 3) % 1)
            z: 4
            visible: root.openProgress >= 1 && !root.reduceMotion
            x: p.x - width / 2
            y: p.y - height / 2
            width: 6; height: 6; radius: 3
            color: "#ffffff"
        }
    }
    Repeater {
        model: 3
        delegate: Rectangle {
            required property int index
            readonly property point p: root.quadOn(root.backLegs, (root.packetPhase + index / 3 + 1 / 6) % 1)
            z: 4
            visible: root.openProgress >= 1 && !root.reduceMotion
            x: p.x - width / 2
            y: p.y - height / 2
            width: 6; height: 6; radius: 3
            color: Theme.accentHover
        }
    }

    // your location
    Item {
        z: 5
        x: root.homePt.x
        y: root.homePt.y
        readonly property color c: root.connected ? Theme.accent : Theme.red
        PulseRing {
            anchors.centerIn: parent
            ringColor: parent.c
            visible: !root.connected
            animate: !root.reduceMotion
            clock: root.clock
        }
        Rectangle {
            anchors.centerIn: parent
            width: 11; height: 11; radius: 5.5
            color: parent.c
            border.color: Theme.sea
            border.width: 2
            Behavior on color { ColorAnimation { duration: 400 } }
        }
        Text {
            x: 10; y: -7
            text: qsTr("Du")
            color: Theme.text
            font.pixelSize: 12
            style: Text.Outline
            styleColor: Theme.sea
        }
    }

    // Secure Core entry server
    Item {
        z: 5
        visible: root.hasVia
        x: root.viaPt.x
        y: root.viaPt.y
        readonly property color c: root.connected ? Theme.green : Theme.amber
        Rectangle {
            anchors.centerIn: parent
            width: 9; height: 9; radius: 2
            rotation: 45
            color: parent.c
            border.color: Theme.sea
            border.width: 1.5
            scale: root.arcProgress >= 0.5 ? 1 : 0.4
            Behavior on scale { NumberAnimation { duration: 250; easing.type: Easing.OutBack } }
        }
        Text {
            textFormat: Text.PlainText
            x: 10; y: -7
            text: qsTr("Eingang · %1").arg(root.status.entryName || root.status.entryCode)
            color: Theme.textMuted
            font.pixelSize: 11
            style: Text.Outline
            styleColor: Theme.sea
        }
    }

    // server location
    Item {
        z: 5
        visible: root.hasTarget
        x: root.targetPt.x
        y: root.targetPt.y
        readonly property color c: root.connected ? Theme.green : Theme.amber
        PulseRing {
            anchors.centerIn: parent
            ringColor: parent.c
            visible: root.arcProgress >= 1
            animate: !root.reduceMotion
            clock: root.clock
            duration: root.connected ? 1800 : 1000
        }
        Rectangle {
            anchors.centerIn: parent
            width: 11; height: 11; radius: 5.5
            color: parent.c
            border.color: Theme.sea
            border.width: 2
            scale: root.arcProgress >= 1 ? 1 : 0.4
            Behavior on scale { NumberAnimation { duration: 250; easing.type: Easing.OutBack } }
        }
        Text {
            textFormat: Text.PlainText
            x: 10; y: -7
            text: root.hasVia ? qsTr("Ausgang · %1").arg(root.status.city || root.status.countryName)
                              : (root.status.city || root.status.countryName)
            color: Theme.text
            font.pixelSize: 12
            style: Text.Outline
            styleColor: Theme.sea
        }
    }

    // pan and zoom by hand
    DragHandler {
        id: drag
        target: null
        property real startX
        property real startY
        onActiveChanged: {
            if (active) {
                root.animateCam = false
                root.userMoved = true
                startX = root.camX
                startY = root.camY
            } else {
                root.animateCam = true
            }
        }
        onActiveTranslationChanged: {
            if (!active) return
            root.camX = startX - activeTranslation.x / root.s
            root.camY = Math.max(0, Math.min(root.mapH, startY - activeTranslation.y / root.s))
        }
    }
    // Zoom by hand, always allowed. The point under the mouse (or under the
    // pinch) stays where it is, so you can zoom straight into what you look at.
    readonly property real minZoom: 0.3
    readonly property real maxZoom: 14
    function zoomAt(factor, sx, sy, animated) {
        // quick steps add up: each starts where the one before is going to end
        const from = animated === true && userMoved ? zoomMove.targetValue || camZoom : camZoom
        const z = Math.max(minZoom, Math.min(maxZoom, from * factor))
        const cx = width / 2, cy = viewCenterY
        // map point under (sx, sy) before and after the zoom
        const wx = camX + (sx - cx) / s, wy = camY + (sy - cy) / s
        const s2 = baseScale * z
        animateCam = animated === true
        userMoved = true
        camZoom = z
        camX = wx - (sx - cx) / s2
        camY = Math.max(0, Math.min(mapH, wy - (sy - cy) / s2))
        animateCam = true
    }
    WheelHandler {
        id: wheel
        target: null
        acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
        onWheel: event => root.zoomAt(Math.pow(1.0018, event.angleDelta.y), wheel.point.position.x, wheel.point.position.y)
    }
    PinchHandler {
        id: pinch
        target: null
        property real lastScale: 1
        onActiveChanged: lastScale = 1
        onActiveScaleChanged: {
            if (!active) return
            root.zoomAt(activeScale / lastScale, centroid.position.x, centroid.position.y)
            lastScale = activeScale
        }
    }
    // with Ctrl, so typing in the country search never zooms the map
    Shortcut { sequences: ["Ctrl++", "Ctrl+="]; onActivated: root.zoomAt(1.5, root.width / 2, root.viewCenterY, true) }
    Shortcut { sequences: ["Ctrl+-"]; onActivated: root.zoomAt(1 / 1.5, root.width / 2, root.viewCenterY, true) }
    Shortcut { sequences: ["Ctrl+0"]; onActivated: root.updateCamera() }

    // legend: what the packets and the tube mean
    Rectangle {
        z: 6
        visible: root.openProgress > 0
        opacity: root.openProgress
        x: 14
        y: root.height - root.bottomInset - height - 12
        width: legendRow.implicitWidth + 20
        height: 32
        radius: 9
        color: Theme.card
        border.color: Theme.cardBorder
        // no hover and no click for a country dot underneath; dragging and the wheel still move the map
        MouseArea { anchors.fill: parent; hoverEnabled: true }
        Row {
            id: legendRow
            anchors.centerIn: parent
            spacing: 14
            Row {
                visible: !root.reduceMotion     // no packets are drawn then
                spacing: 6
                Rectangle { width: 6; height: 6; radius: 3; color: "#ffffff"; anchors.verticalCenter: parent.verticalCenter }
                Text { text: qsTr("Anfrage"); color: Theme.textMuted; font.pixelSize: 12 }
            }
            Row {
                visible: !root.reduceMotion     // no packets are drawn then
                spacing: 6
                Rectangle { width: 6; height: 6; radius: 3; color: Theme.accentHover; anchors.verticalCenter: parent.verticalCenter }
                Text { text: qsTr("Antwort"); color: Theme.textMuted; font.pixelSize: 12 }
            }
            Row {
                spacing: 6
                Rectangle {
                    width: 18; height: 8; radius: 4
                    color: Qt.rgba(Theme.green.r, Theme.green.g, Theme.green.b, 0.22)
                    anchors.verticalCenter: parent.verticalCenter
                    Rectangle { anchors.centerIn: parent; width: 18; height: 1.4; color: Theme.green }
                }
                Text { text: qsTr("verschlüsselt"); color: Theme.textMuted; font.pixelSize: 12 }
            }
            Row {
                spacing: 6
                Row {
                    spacing: 2
                    anchors.verticalCenter: parent.verticalCenter
                    Repeater { model: 3; Rectangle { width: 4; height: 1.4; color: Theme.textMuted } }
                }
                Text { text: qsTr("offen"); color: Theme.textMuted; font.pixelSize: 12 }
            }
        }
    }

    // zoom buttons and the way back to the automatic view. The area behind them is for the ones
    // that are switched off and let clicks through, as for the legend.
    MouseArea { z: 5; anchors.fill: zoomButtons; hoverEnabled: true }
    Row {
        id: zoomButtons
        z: 6
        spacing: 6
        anchors.right: parent.right
        anchors.rightMargin: 14
        y: root.height - root.bottomInset - height - 12
        AppButton {
            visible: root.userMoved
            kind: "secondary"
            iconName: "zoom-fit-best"
            text: qsTr("Zentrieren")
            implicitHeight: 32
            fontSize: 12
            onClicked: root.updateCamera()
            ToolTip.visible: hovered
            ToolTip.delay: 500
            ToolTip.text: qsTr("Automatische Ansicht (Strg+0)")
        }
        AppButton {
            kind: "secondary"
            iconName: "zoom-out"
            implicitHeight: 32
            implicitWidth: 32
            leftPadding: 8
            rightPadding: 8
            enabled: root.camZoom > root.minZoom + 0.001
            onClicked: root.zoomAt(1 / 1.5, root.width / 2, root.viewCenterY, true)
            onDoubleClicked: clicked()      // here every click counts
            ToolTip.visible: hovered
            ToolTip.delay: 500
            ToolTip.text: qsTr("Herauszoomen (Mausrad oder Strg+−)")
        }
        AppButton {
            kind: "secondary"
            iconName: "zoom-in"
            implicitHeight: 32
            implicitWidth: 32
            leftPadding: 8
            rightPadding: 8
            enabled: root.camZoom < root.maxZoom - 0.001
            onClicked: root.zoomAt(1.5, root.width / 2, root.viewCenterY, true)
            onDoubleClicked: clicked()
            ToolTip.visible: hovered
            ToolTip.delay: 500
            ToolTip.text: qsTr("Hineinzoomen (Mausrad oder Strg++)")
        }
    }
}
