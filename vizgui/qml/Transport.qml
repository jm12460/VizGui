import QtQuick
import QtQuick.Layouts
import "."

// Back · previous · play/pause · next · forward (· stop), centered. Buttons
// the playback target can't do (AirPlay can't pause or seek) are greyed out.
RowLayout {
    id: row
    property real small: 40
    property real big: 52
    property bool showStop: false
    spacing: Math.round(small / 5)

    IconButton { glyph: "back10"; tip: "Back"; size: row.small; enabled: playback.canSeek; onClicked: playback.transport("rewind") }
    IconButton { glyph: "prev"; tip: "Previous episode"; size: row.small + 4; onClicked: playback.transport("prev") }
    IconButton {
        glyph: playback.playing ? "pause" : "play"
        tip: playback.playing ? "Pause" : "Play"
        accent: true
        enabled: playback.canPause
        size: row.big
        iconSize: row.big * 0.4
        onClicked: playback.transport("playpause")
    }
    IconButton { glyph: "next"; tip: "Next episode"; size: row.small + 4; onClicked: playback.transport("next") }
    IconButton { glyph: "fwd30"; tip: "Forward"; size: row.small; enabled: playback.canSeek; onClicked: playback.transport("forward") }
    IconButton { visible: row.showStop; glyph: "stop"; tip: "Stop"; size: row.small; iconSize: row.small * 0.36
                 enabled: playback.hasMedia && playback.canStop; onClicked: playback.transport("stop") }
}
