// Island.qml — the Dynamic Island's body (the brain is island-core +
// the IslandFeed C++ priority stack this file renders).
//
// The design contract (docs/DESIGN-TOKENS.md §2.4 Table 5b,
// old/shell/src/qml/Island.qml): one ink capsule hanging flush from the
// panel's bottom edge, dead center — ink #101216 → #08090C, hairline
// white 14%, radius tracks height (r = h/2 capped 32). Geometry moves
// ride the Apple spring (mass 1 · stiffness 420 · damping 28 — about 4%
// overshoot, settled in ~450 ms); content crossfades 140 ms starting
// 90 ms into the move.
//
// This renderer runs INSIDE the X11 cutefish session: the window is a
// fixed 420×140 canvas docked at top-center (y = 26, one pixel under
// the 25 px statusbar), the capsule is drawn top-center within it and
// ShapeSync masks the canvas to the capsule every frame — no
// compositor needed on the software render path.
//
// VISIBILITY CONTRACT (user feedback 2026-12-28: "make it invisible for
// normal stage — only shows for controls like some audio or video is
// playing, or some notification come"): the window NEVER maps while the
// activity stack is empty. No idle mark, no welcome card — the island
// exists only while something is on the feed (media via the MPRIS
// watcher, notifications via the org.freedesktop.Notifications daemon
// this process owns, charging, or the org.aegis.Island API). The mask
// is applied BEFORE the first map, and ShapeSync.attach() stamps an
// EMPTY bounding shape on the still-hidden window — so even a mask
// failure can only ever render nothing, never the unmasked black
// canvas the user photographed across the top of the desktop.
import QtQuick
import QtQuick.Window

Window {
    id: islandRoot

    // KWin's alt+F4 must never destroy a shell surface (the old
    // Island.qml lesson: dock → island → panel cascade)
    onClosing: (close) => { close.accepted = false }

    // visible is flipped by Component.onCompleted AFTER ShapeSync.attach
    // has stamped _NET_WM_WINDOW_TYPE_DOCK on the still-unmapped window —
    // kwin classifies the window at map time and only a dock lands in
    // the dock layer, above the launcher overlay
    visible: false
    flags: Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
    color: "transparent" // the canvas itself is XShape-masked away
    width: 420
    height: 140
    x: (screen ? (screen.width - 420) / 2 : 430)
    y: 26 // flush under the 25 px cutefish statusbar

    onScreenChanged: {
        if (screen) x = (screen.width - 420) / 2
    }

    // ── live activity feed (org.aegis.Island, ranked by C++) ──────
    readonly property var acts: IslandFeed.activities
    readonly property var primary: acts.length > 0 ? acts[0] : null
    readonly property var secondary: acts.length > 1 ? acts[1] : null
    readonly property var pd: primary ? primary.data : ({})
    readonly property var sd: secondary ? secondary.data : ({})

    function stateFor(kind) {
        if (kind === "media") return "nowPlaying"
        if (kind === "notification") return "generic" // title + subtitle row
        return kind
    }

    readonly property string stateName:
        acts.length === 0 ? "idle"
        : (acts.length === 1 ? stateFor(primary.kind) : "split")

    // one geometry record per state (§2.4 Table 5b, island-core):
    // Now Playing 356×96 r32 · Call 300×64 r32 · Notification (generic
    // record) 300×56 r28 · Aegis ID / Timer 200×56 r28 · Charging
    // 216×32 r16 · Generic 300×56 r28 · idle 104×32 r16 (UNREACHABLE —
    // the window is unmapped whenever the stack is empty) · split =
    // lobe1 + 8 + lobe2 at idle height
    function lobeWidth(kind) {
        if (kind === "media") return 132
        if (kind === "call") return 150
        if (kind === "aegisId") return 128
        return 108
    }

    function islandRadius(h) { return Math.min(h / 2, 32) }

    readonly property var geo:
        stateName === "split" ? {
            w: lobeWidth(primary.kind) + 8 + lobeWidth(secondary.kind),
            h: 32, r: 16
        } : stateName === "idle" ? { w: 104, h: 32, r: 16 }
        : stateName === "nowPlaying" ? { w: 356, h: 96, r: 32 }
        : stateName === "call" ? { w: 300, h: 64, r: 32 }
        : stateName === "aegisId" ? { w: 200, h: 56, r: 28 }
        : stateName === "timer" ? { w: 200, h: 56, r: 28 }
        : stateName === "charging" ? { w: 216, h: 32, r: 16 }
        : { w: 300, h: 56, r: 28 } // generic

    // ── the springs (island-core: mass 1 · stiffness 420 · damping 28,
    //    semi-implicit Euler, dt clamped 50 ms — the W66 lesson) ──────
    property real wv: 104
    property real wvel: 0
    property real wt: geo.w
    property real hv: 32
    property real hvel: 0
    property real ht: geo.h

    onGeoChanged: {
        wt = geo.w
        ht = geo.h
    }

    // kwin may resize a managed dock-type window behind our back; the
    // mask coordinates are expressed against the CURRENT canvas size, so
    // any size change must re-mask or the capsule drifts off-center
    onWidthChanged: applyMask()
    onHeightChanged: applyMask()

    // Timer, NOT FrameAnimation: FrameAnimation landed in Qt 6.5 and the
    // jammy stack is Qt 6.2 — run 52265105085 died at t58 with
    // "qrc:/qml/Island.qml:97:5: FrameAnimation is not a type", the QML
    // never loaded, rootObjects() came back empty and the island exited
    // -1 before the bus registration: NO island on the live desktop at
    // all. A 16 ms Timer drives the same spring loop (Qt 6.2 has had
    // Timer since Qt 5); dt comes from a wall-clock diff, clamped to the
    // same 50 ms the island-core contract specifies.
    Timer {
        id: morph
        interval: 16
        repeat: true
        property real lastMs: 0
        running:
            Math.abs(islandRoot.wv - islandRoot.wt) > 0.1
            || Math.abs(islandRoot.hv - islandRoot.ht) > 0.1
        // the settled frame's mask (the animation stops before the last
        // snap lands in onTriggered)
        onRunningChanged: {
            if (running) morph.lastMs = Date.now()
            else islandRoot.applyMask()
        }
        onTriggered: {
            const dt = Math.min((Date.now() - morph.lastMs) / 1000.0, 0.05)
            morph.lastMs = Date.now()
            const K = 420, C = 28
            islandRoot.wvel += (-(K * (islandRoot.wv - islandRoot.wt)
                                   + C * islandRoot.wvel)) * dt
            islandRoot.wv += islandRoot.wvel * dt
            islandRoot.hvel += (-(K * (islandRoot.hv - islandRoot.ht)
                                  + C * islandRoot.hvel)) * dt
            islandRoot.hv += islandRoot.hvel * dt
            if (Math.abs(islandRoot.wv - islandRoot.wt) < 0.1
                    && Math.abs(islandRoot.wvel) < 0.1) {
                islandRoot.wv = islandRoot.wt
                islandRoot.wvel = 0
            }
            if (Math.abs(islandRoot.hv - islandRoot.ht) < 0.1
                    && Math.abs(islandRoot.hvel) < 0.1) {
                islandRoot.hv = islandRoot.ht
                islandRoot.hvel = 0
            }
            applyMask()
        }
    }

    function applyMask() {
        ShapeSync.mask(islandRoot.width, islandRoot.height,
                       Math.round((islandRoot.width - islandRoot.wv) / 2),
                       0,
                       Math.round(islandRoot.wv),
                       Math.round(islandRoot.hv),
                       Math.round(islandRoot.islandRadius(islandRoot.hv)))
    }

    // the settled frame's mask is applied from onRunningChanged above

    // the visibility contract: the island EXISTS on screen only while an
    // activity is on the feed. The mask lands before the window ever
    // maps (applyMask on the still-hidden window), so the first frame a
    // viewer sees is already the capsule — never the raw canvas.
    function syncVisible() {
        if (acts.length > 0) {
            if (!islandRoot.visible) {
                applyMask()
                islandRoot.visible = true
            }
        } else if (islandRoot.visible) {
            islandRoot.visible = false
        }
    }

    Connections {
        target: IslandFeed
        function onActivitiesChanged() { islandRoot.syncVisible() }
    }

    Component.onCompleted: {
        ShapeSync.attach(islandRoot)
        applyMask()
        islandRoot.syncVisible() // empty feed → stays UNMAPPED (no idle chrome)
    }

    // ── shell-owned charging: published on the AC 0→1 transition,
    //    retired 6 s after (the Live Activity API contract) ──────────
    property bool lastAc: false
    Timer {
        interval: 2000
        running: true
        repeat: true
        onTriggered: {
            const ac = Power.acOnline()
            if (ac && !islandRoot.lastAc) {
                const pct = Power.batteryPercent()
                IslandFeed.publish("shell-charging", "charging", {
                    percent: pct >= 0 ? pct + "%" : ""
                })
                chargeTimer.restart()
            } else if (!ac && islandRoot.lastAc) {
                IslandFeed.end("shell-charging")
            }
            islandRoot.lastAc = ac
        }
    }
    Timer {
        id: chargeTimer
        interval: 6000
        onTriggered: IslandFeed.end("shell-charging")
    }

    // shared crossfade choreography — 140 ms starting 90 ms into the move
    component CrossfadeAnim: SequentialAnimation {
        PauseAnimation { duration: 90 }
        NumberAnimation {
            duration: 140
            easing.type: Easing.OutCubic
        }
    }

    // ── the capsule ─────────────────────────────────────────────────
    Rectangle {
        id: capsule
        x: (parent.width - width) / 2
        y: 0
        width: islandRoot.wv
        height: islandRoot.hv
        radius: islandRoot.islandRadius(height)
        border.color: Qt.rgba(1, 1, 1, 0.14)
        border.width: 1
        gradient: Gradient {
            GradientStop { position: 0; color: "#101216" }
            GradientStop { position: 1; color: "#08090C" }
        }
        antialiasing: true

        // ── idle: the real Aegis mark, 14 px, centered ──────────────
        Item {
            anchors.fill: parent
            opacity: islandRoot.stateName === "idle" ? 1 : 0
            visible: opacity > 0
            Behavior on opacity { CrossfadeAnim { } }
            Image {
                anchors.centerIn: parent
                source: "qrc:/icons/aegis-mark-glyph.png"
                width: 14
                height: 14
                fillMode: Image.PreserveAspectFit
                mipmap: true
                smooth: true
                sourceSize: Qt.size(32, 32)
            }
        }

        // ── aegisId: mark + message ─────────────────────────────────
        Row {
            anchors.centerIn: parent
            spacing: 8
            opacity: islandRoot.stateName === "aegisId" ? 1 : 0
            visible: opacity > 0
            Behavior on opacity { CrossfadeAnim { } }
            Image {
                source: "qrc:/icons/aegis-mark-glyph.png"
                width: 16; height: 16
                fillMode: Image.PreserveAspectFit
                mipmap: true
                sourceSize: Qt.size(32, 32)
                anchors.verticalCenter: parent.verticalCenter
            }
            Text {
                text: islandRoot.pd.message || "Identity verified"
                color: "#FFFFFF"
                font.pixelSize: 13
                font.weight: Font.DemiBold
                anchors.verticalCenter: parent.verticalCenter
                width: Math.min(implicitWidth, 150)
                elide: Text.ElideRight
            }
        }

        // ── timer: label + remaining ────────────────────────────────
        Row {
            anchors.centerIn: parent
            spacing: 8
            opacity: islandRoot.stateName === "timer" ? 1 : 0
            visible: opacity > 0
            Behavior on opacity { CrossfadeAnim { } }
            Text {
                text: islandRoot.pd.label || "Timer"
                color: Qt.rgba(1, 1, 1, 0.55)
                font.pixelSize: 12
                anchors.verticalCenter: parent.verticalCenter
                width: Math.min(implicitWidth, 90)
                elide: Text.ElideRight
            }
            Text {
                text: islandRoot.pd.remaining || "0:00"
                color: "#FFFFFF"
                font.pixelSize: 15
                font.weight: Font.DemiBold
                anchors.verticalCenter: parent.verticalCenter
            }
        }

        // ── charging: bolt + percent — 216×32 r16, idle-height row ──
        Row {
            anchors.centerIn: parent
            spacing: 8
            opacity: islandRoot.stateName === "charging" ? 1 : 0
            visible: opacity > 0
            Behavior on opacity { CrossfadeAnim { } }
            Canvas {
                width: 8; height: 12
                anchors.verticalCenter: parent.verticalCenter
                onPaint: {
                    const ctx = getContext("2d")
                    ctx.strokeStyle = "#FFFFFF"
                    ctx.fillStyle = "#FFFFFF"
                    ctx.lineWidth = 1.4
                    ctx.beginPath()
                    ctx.moveTo(5, 0); ctx.lineTo(1, 7); ctx.lineTo(4, 7)
                    ctx.lineTo(3, 12); ctx.lineTo(7, 5); ctx.lineTo(4, 5)
                    ctx.closePath()
                    ctx.fill()
                }
            }
            Text {
                text: "Charging"
                  + (islandRoot.pd.percent
                     && islandRoot.pd.percent !== "" ? " " + islandRoot.pd.percent : "")
                color: "#FFFFFF"
                font.pixelSize: 12
                font.weight: Font.DemiBold
                anchors.verticalCenter: parent.verticalCenter
            }
        }

        // ── call: initials disc + caller + the green answer dot ─────
        Row {
            anchors.centerIn: parent
            spacing: 10
            opacity: islandRoot.stateName === "call" ? 1 : 0
            visible: opacity > 0
            Behavior on opacity { CrossfadeAnim { } }
            Rectangle {
                width: 36; height: 36; radius: 18
                color: Qt.rgba(1, 1, 1, 0.10)
                anchors.verticalCenter: parent.verticalCenter
                Text {
                    anchors.centerIn: parent
                    text: islandRoot.pd.initials
                          || String(islandRoot.pd.caller || "A")[0].toUpperCase()
                    color: "#FFFFFF"
                    font.pixelSize: 14
                    font.weight: Font.DemiBold
                }
            }
            Text {
                text: islandRoot.pd.caller || "Incoming call"
                color: "#FFFFFF"
                font.pixelSize: 13
                font.weight: Font.DemiBold
                anchors.verticalCenter: parent.verticalCenter
                width: Math.min(implicitWidth, 160)
                elide: Text.ElideRight
            }
            Rectangle {
                width: 6; height: 6; radius: 3
                color: "#4ADE80"
                anchors.verticalCenter: parent.verticalCenter
            }
        }

        // ── generic: title + subtitle (the welcome row) ─────────────
        Column {
            anchors.centerIn: parent
            spacing: 3
            opacity: islandRoot.stateName === "generic" ? 1 : 0
            visible: opacity > 0
            Behavior on opacity { CrossfadeAnim { } }
            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                text: islandRoot.pd.title || "AEGIS OS"
                color: "#FFFFFF"
                font.pixelSize: 13
                font.weight: Font.DemiBold
                width: Math.min(implicitWidth, 260)
                elide: Text.ElideRight
                horizontalAlignment: Text.AlignHCenter
            }
            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                text: islandRoot.pd.subtitle || ""
                color: Qt.rgba(1, 1, 1, 0.55)
                font.pixelSize: 11
                visible: text !== ""
                width: Math.min(implicitWidth, 260)
                elide: Text.ElideRight
                horizontalAlignment: Text.AlignHCenter
            }
        }

        // ── Now Playing — the expanded card (356×96 r32): artwork
        //    LEFT with the ambient color bleed, title/artist stack,
        //    5-bar visualizer RIGHT ──────────────────────────────────
        Item {
            anchors.fill: parent
            opacity: islandRoot.stateName === "nowPlaying" ? 1 : 0
            visible: opacity > 0
            Behavior on opacity { CrossfadeAnim { } }

            Rectangle {
                x: 10
                y: (parent.height - 84) / 2
                width: 84; height: 84; radius: 28
                opacity: 0.35
                gradient: Gradient {
                    GradientStop {
                        position: 0
                        // Aegis ink — the palette is black & white; the
                        // ambient bleed defaults to the mark plate's
                        // greys unless a player ships its own colors
                        color: islandRoot.pd.artColor1 || "#3A3D44"
                    }
                    GradientStop {
                        position: 1
                        color: islandRoot.pd.artColor2 || "#101216"
                    }
                }
            }
            Rectangle {
                x: 16
                y: (parent.height - 64) / 2
                width: 64; height: 64; radius: 12
                gradient: Gradient {
                    GradientStop {
                        position: 0
                        color: islandRoot.pd.artColor1 || "#3A3D44"
                    }
                    GradientStop {
                        position: 1
                        color: islandRoot.pd.artColor2 || "#101216"
                    }
                }
            }
            Column {
                x: 96
                anchors.verticalCenter: parent.verticalCenter
                spacing: 5
                Text {
                    text: islandRoot.pd.title || "Now Playing"
                    color: "#FFFFFF"
                    elide: Text.ElideRight
                    width: Math.min(implicitWidth, 170)
                    font.pixelSize: 14
                    font.weight: Font.DemiBold
                }
                Text {
                    text: islandRoot.pd.artist || ""
                    color: Qt.rgba(1, 1, 1, 0.55)
                    elide: Text.ElideRight
                    width: Math.min(implicitWidth, 170)
                    visible: text !== ""
                    font.pixelSize: 11
                }
            }
            Row {
                anchors.right: parent.right
                anchors.rightMargin: 20
                anchors.verticalCenter: parent.verticalCenter
                spacing: 4
                Repeater {
                    model: 5
                    delegate: Rectangle {
                        required property int index
                        width: 3.5
                        height: [10, 17, 8, 14, 11][index]
                        radius: 1.75
                        color: "#FFFFFF"
                        opacity: 0.85
                        anchors.bottom: parent.bottom
                        SequentialAnimation on scale {
                            loops: Animation.Infinite
                            NumberAnimation {
                                from: 0.4; to: 1.0
                                duration: 380 + index * 90
                                easing.type: Easing.InOutQuad
                            }
                            NumberAnimation {
                                from: 1.0; to: 0.4
                                duration: 380 + index * 90
                                easing.type: Easing.InOutQuad
                            }
                        }
                    }
                }
            }
        }

        // ── split: two lobes 8 px apart, breathing as one wave ──────
        Row {
            anchors.centerIn: parent
            spacing: 8
            opacity: islandRoot.stateName === "split" ? 1 : 0
            visible: opacity > 0
            Behavior on opacity { CrossfadeAnim { } }

            // lobe 1 — the higher-ranked activity, compact mark + text
            Row {
                spacing: 6
                anchors.verticalCenter: parent.verticalCenter
                Image {
                    source: "qrc:/icons/aegis-mark-glyph.png"
                    width: 12; height: 12
                    fillMode: Image.PreserveAspectFit
                    mipmap: true
                    sourceSize: Qt.size(24, 24)
                    anchors.verticalCenter: parent.verticalCenter
                    visible: islandRoot.primary
                             && islandRoot.primary.kind !== "charging"
                             && islandRoot.primary.kind !== "call"
                }
                Text {
                    text: {
                        if (!islandRoot.primary) return ""
                        const d = islandRoot.pd
                        const k = islandRoot.primary.kind
                        if (k === "call") return d.caller || "Call"
                        if (k === "timer") return d.remaining || "0:00"
                        if (k === "charging")
                            return "Charging" + (d.percent ? " " + d.percent : "")
                        return d.title || d.message || "…"
                    }
                    color: "#FFFFFF"
                    font.pixelSize: 12
                    font.weight: Font.DemiBold
                    width: Math.min(implicitWidth,
                                    islandRoot.lobeWidth(islandRoot.primary
                                                         ? islandRoot.primary.kind
                                                         : "generic") - 24)
                    elide: Text.ElideRight
                    anchors.verticalCenter: parent.verticalCenter
                }
            }
            // the 8 px gap IS the split; lobe 2 — the second activity
            Row {
                spacing: 6
                anchors.verticalCenter: parent.verticalCenter
                Text {
                    text: {
                        if (!islandRoot.secondary) return ""
                        const d = islandRoot.sd
                        const k = islandRoot.secondary.kind
                        if (k === "call") return d.caller || "Call"
                        if (k === "timer") return d.remaining || "0:00"
                        if (k === "charging")
                            return "Charging" + (d.percent ? " " + d.percent : "")
                        return d.title || d.message || "…"
                    }
                    color: Qt.rgba(1, 1, 1, 0.85)
                    font.pixelSize: 12
                    width: Math.min(implicitWidth,
                                    islandRoot.lobeWidth(islandRoot.secondary
                                                         ? islandRoot.secondary.kind
                                                         : "generic") - 24)
                    elide: Text.ElideRight
                    anchors.verticalCenter: parent.verticalCenter
                }
            }
        }
    }
}
