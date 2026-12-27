import QtQuick
import QtQuick.Layouts
import "."

// Now playing's controls, across the whole bottom of the window.
Rectangle {
    color: Theme.panel
    implicitHeight: column.implicitHeight + 34
    Rectangle { width: parent.width; height: 1; color: Theme.panelBorder }

    ColumnLayout {
        id: column
        anchors.fill: parent
        anchors.leftMargin: 32; anchors.rightMargin: 32
        anchors.topMargin: 16; anchors.bottomMargin: 18
        spacing: 14
        RowLayout {
            spacing: 8
            StatusDot { tone: playback.statusTone }
            Text { textFormat: Text.PlainText; text: playback.statusText; color: Theme.text; font.family: Theme.font; font.pixelSize: 13; font.weight: Font.Bold }
        }
        Transport { Layout.alignment: Qt.AlignHCenter; small: 56; big: 84 }
        RowLayout {
            Layout.fillWidth: true
            spacing: 14
            Text { textFormat: Text.PlainText; text: playback.positionText; color: Theme.textDim; font.family: Theme.font; font.pixelSize: 13 }
            SeekBar { Layout.fillWidth: true; value: playback.progress; thickness: 8; knob: true
                      seekable: playback.duration > 0; onSeek: f => playback.seekTo(f)
                      timeAt: f => playback.formatTime(Math.floor(f * playback.duration)) }
            Text { textFormat: Text.PlainText; text: playback.remainingText; color: Theme.textDim; font.family: Theme.font; font.pixelSize: 13 }
        }
        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            TrackMenu { glyph: "subtitles"; label: "Subtitles"; tracks: playback.subtitleTracks; allowOff: true
                        onPicked: i => playback.selectSubtitle(i) }
            TrackMenu { glyph: "audio"; label: "Audio"; tracks: playback.audioTracks
                        onPicked: i => playback.selectAudio(i) }
            TrackMenu { glyph: "menu"; label: "Chapters"
                        tracks: playback.chapters.map(c => ({ index: c.start, label: c.label }))
                        onPicked: start => playback.jumpTo(start) }
            PillButton { visible: playback.canRetry1080; text: "Retry at 1080p"; pillHeight: 40
                         onClicked: playback.retry1080() }
            PillButton { visible: playback.canResetQuality; text: playback.resetQualityLabel; outlined: true
                         pillHeight: 40; onClicked: playback.resetQuality() }
            Item { Layout.fillWidth: true }
            PillButton { text: "Stop"; glyph: "stop"; outlined: true; pillHeight: 40
                         enabled: playback.hasMedia && playback.canStop; onClicked: playback.transport("stop") }
        }
    }
}
