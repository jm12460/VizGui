pragma Singleton
import QtQuick

// Colors, type and spacing from docs/design (Round 6 boards).
QtObject {
    // Set from Settings → Appearance; off means solid panels and no glow.
    property bool glass: typeof appState !== "undefined" ? appState.glass : true

    readonly property color ground: "#07080c"
    readonly property color text: "#ffffff"
    readonly property color textSoft: Qt.rgba(1, 1, 1, 0.85)
    readonly property color textDim: Qt.rgba(1, 1, 1, 0.72)
    readonly property color textFaint: Qt.rgba(1, 1, 1, 0.55)
    readonly property color panel: glass ? Qt.rgba(22/255, 26/255, 38/255, 0.55) : "#151925"
    readonly property color panelStrong: glass ? Qt.rgba(22/255, 26/255, 38/255, 0.72) : "#171b27"
    readonly property color panelMenu: glass ? Qt.rgba(23/255, 27/255, 39/255, 0.97) : "#171b27"
    readonly property color panelBorder: Qt.rgba(1, 1, 1, 0.10)
    readonly property color hover: Qt.rgba(1, 1, 1, 0.16)
    readonly property color subtle: Qt.rgba(1, 1, 1, 0.07)
    readonly property color accent: "#ff8a3d"
    readonly property color accentInk: "#1a0f06"
    readonly property color accentSoft: "#ffb27a"
    readonly property color ok: "#4ade80"
    readonly property color warn: "#fbbf24"
    readonly property color error: "#f87171"
    readonly property color info: "#93c5fd"

    function tone(name) {
        return name === "ok" ? ok : name === "warn" ? warn : name === "error" ? error
             : name === "info" ? info : Qt.rgba(1, 1, 1, 0.6)
    }

    // Glow colors behind the glass; a show's artwork can replace them later.
    property color glowA: "#c2410c"
    property color glowB: "#1d4ed8"
    property color glowC: "#0f766e"

    // First installed of these; Manrope is what the mockups use.
    readonly property string font: {
        const have = Qt.fontFamilies()
        for (const f of ["Manrope", "Inter", "Noto Sans", "Cantarell", "Ubuntu", "Segoe UI",
                         "SF Pro Text", "Helvetica Neue", "DejaVu Sans"])
            if (have.indexOf(f) >= 0) return f
        return Qt.application.font.family
    }
    readonly property string mono: "monospace"
    readonly property int radius: 22
    readonly property int gap: 24
}
