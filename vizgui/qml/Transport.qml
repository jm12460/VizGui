import QtQuick
import QtQuick.Layouts
import "."

// Back 10 · previous · play/pause · next · forward 30, centered.
RowLayout {
    id: row
    property real small: 40
    property real big: 52
    spacing: Math.round(small / 5)

    IconButton { glyph: "back10"; tip: "Back"; size: row.small; onClicked: playback.transport("rewind") }
    IconButton { glyph: "prev"; tip: "Previous episode"; size: row.small + 4; onClicked: playback.transport("prev") }
    IconButton {
        glyph: playback.playing ? "pause" : "play"
        tip: playback.playing ? "Pause" : "Play"
        accent: true
        size: row.big
        iconSize: row.big * 0.4
        onClicked: playback.transport("playpause")
    }
    IconButton { glyph: "next"; tip: "Next episode"; size: row.small + 4; onClicked: playback.transport("next") }
    IconButton { glyph: "fwd30"; tip: "Forward"; size: row.small; onClicked: playback.transport("forward") }
}
