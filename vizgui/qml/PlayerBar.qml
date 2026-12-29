import QtQuick
import QtQuick.Layouts
import "."

// Full-width bar at the bottom of every screen except Now playing.
Rectangle {
    id: bar
    signal openNowPlaying()
    color: Theme.panel
    implicitHeight: content.implicitHeight + 24
    Rectangle { width: parent.width; height: 1; color: Theme.panelBorder }

    RowLayout {
        id: content
        anchors.fill: parent
        anchors.leftMargin: 32; anchors.rightMargin: 32
        anchors.topMargin: 12; anchors.bottomMargin: 12
        spacing: 24

        MouseArea {
            Layout.fillWidth: true
            Layout.preferredWidth: 240
            Layout.minimumWidth: 160
            implicitHeight: 52
            cursorShape: Qt.PointingHandCursor
            onClicked: bar.openNowPlaying()
            Accessible.role: Accessible.Button
            Accessible.name: "Open now playing"
            RowLayout {
                anchors.fill: parent
                spacing: 12
                NowArt { width: 52; height: 52; radius: 14 }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    Text { textFormat: Text.PlainText;
                        Layout.fillWidth: true
                        text: playback.hasMedia ? (playback.showTitle || playback.line) : playback.nothingText
                        color: Theme.text; font.family: Theme.font; font.pixelSize: 14; font.weight: Font.ExtraBold
                        elide: Text.ElideRight
                    }
                    Text { textFormat: Text.PlainText;
                        Layout.fillWidth: true
                        visible: text !== ""
                        text: [playback.episodeLabel, playback.episodeTitle].filter(s => s).join(" · ")
                        color: Theme.textDim; font.family: Theme.font; font.pixelSize: 13
                        elide: Text.ElideRight
                    }
                }
            }
        }

        ColumnLayout {
            Layout.fillWidth: true
            Layout.preferredWidth: 420
            Layout.maximumWidth: 640
            spacing: 6
            Transport { Layout.alignment: Qt.AlignHCenter }
            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                TimeText { text: playback.positionText; alignRight: true
                           longest: playback.duration > 0 ? playback.formatTime(playback.duration) : "" }
                SeekBar {
                    Layout.fillWidth: true
                    value: playback.progress
                    seekable: playback.duration > 0
                    now: playback.positionText
                    timeAt: f => playback.formatTime(Math.floor(f * playback.duration))
                    onSeek: f => playback.seekTo(f)
                }
                TimeText { text: playback.remainingText
                           longest: playback.duration > 0 ? "−" + playback.formatTime(playback.duration) : "" }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            Layout.preferredWidth: 240
            spacing: 10
            Item { Layout.fillWidth: true }
            StatusDot { tone: playback.statusTone }
            Text { textFormat: Text.PlainText;
                visible: bar.width >= 840                 // (below that, no room for more than "Pl…")
                Layout.fillWidth: true                    // shortened before the button is pushed out
                Layout.maximumWidth: Math.min(260, implicitWidth)
                text: playback.statusText
                color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 13; font.weight: Font.DemiBold
                elide: Text.ElideRight
            }
            IconButton { glyph: "expand"; tip: "Open now playing"; onClicked: bar.openNowPlaying() }
        }
    }
}
