import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

// A movie's page, like a show's: poster, details and description, what the
// file is, and Play / Resume, Play from the start and Open folder.
Flickable {
    id: page
    signal back()
    signal openMovies()
    signal openNowPlaying()
    signal openFolder(int source, string folder)
    readonly property var movie: library.currentMovie
    contentHeight: column.implicitHeight
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.vertical: ScrollBar {}
    property int opened: -1
    onMovieChanged: if (!movie.loading && movie.opened !== opened) { opened = movie.opened === undefined ? -1 : movie.opened; contentY = 0 }

    function play(from) {
        playback.play(page.movie.path, from)
        page.openNowPlaying()
    }

    ColumnLayout {
        id: column
        width: page.width
        spacing: 24

        RowLayout {
            spacing: 12
            IconButton { glyph: "chevronLeft"; tip: "Back"; onClicked: page.back() }
            Text { textFormat: Text.PlainText;
                text: "Movies"
                color: crumb.containsMouse ? Theme.text : Theme.textDim
                font.family: Theme.font; font.pixelSize: 14
                MouseArea { id: crumb; anchors.fill: parent; hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor; onClicked: page.openMovies() }
            }
            Text { textFormat: Text.PlainText; text: "/"; color: Theme.textFaint; font.family: Theme.font; font.pixelSize: 14 }
            Text { textFormat: Text.PlainText; Layout.fillWidth: true; elide: Text.ElideRight; text: page.movie.title || ""; color: Theme.text; font.family: Theme.font; font.pixelSize: 14; font.weight: Font.Bold }
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 28
            Poster {
                Layout.alignment: Qt.AlignTop
                width: 220; height: 330
                radius: 16
                source: page.movie.art || ""
                title: page.movie.title || ""
                progress: page.movie.progress || 0
            }
            ColumnLayout {
                Layout.fillWidth: true
                Layout.alignment: Qt.AlignTop
                spacing: 12
                Text { textFormat: Text.PlainText;
                    Layout.fillWidth: true; elide: Text.ElideRight
                    text: ("Movie" + (page.movie.source ? " · " + page.movie.source : "")).toUpperCase()
                    color: Theme.textDim; font.family: Theme.font; font.pixelSize: 12
                    font.weight: Font.Bold; font.letterSpacing: 1.6
                }
                Text { textFormat: Text.PlainText;
                    Layout.fillWidth: true
                    text: page.movie.title || ""
                    wrapMode: Text.WordWrap
                    color: Theme.text; font.family: Theme.font; font.pixelSize: 54
                    font.weight: Font.ExtraBold; font.letterSpacing: -1.5
                }
                Text { textFormat: Text.PlainText;
                    Layout.fillWidth: true; elide: Text.ElideRight
                    text: [page.movie.year ? String(page.movie.year) : "", page.movie.length || "",
                           page.movie.state || ""].filter(s => s).join("   ·   ")
                    color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 14
                }
                Flow {
                    Layout.fillWidth: true
                    spacing: 6
                    visible: (page.movie.chips || []).length > 0
                    Repeater {
                        model: page.movie.chips || []
                        delegate: Rectangle {
                            required property string modelData
                            radius: 6
                            color: Qt.rgba(1, 1, 1, 0.08)
                            implicitWidth: chip.implicitWidth + 18
                            implicitHeight: 26
                            Text { textFormat: Text.PlainText; id: chip; anchors.centerIn: parent; text: parent.modelData; color: Theme.textSoft
                                   font.family: Theme.mono; font.pixelSize: 12 }
                        }
                    }
                }
                Text { textFormat: Text.PlainText;
                    Layout.fillWidth: true
                    Layout.maximumWidth: 680
                    visible: !!page.movie.overview || (!page.movie.loading && !page.movie.overview)
                    text: page.movie.overview
                          || "No description yet. With a TMDB key (Settings → Library), movies get their description and poster."
                    wrapMode: Text.WordWrap
                    color: page.movie.overview ? Theme.textSoft : Theme.textDim
                    font.family: Theme.font; font.pixelSize: 15; lineHeight: 1.3
                }
                Flow {                                // no room beside each other: the next line
                    id: buttons
                    Layout.fillWidth: true
                    Layout.topMargin: 6
                    spacing: 10
                    PillButton {
                        primary: true; glyph: "play"; pillHeight: 52
                        width: Math.min(implicitWidth, buttons.width)
                        enabled: !!page.movie.path
                        text: page.movie.resume ? "Resume" : "Play"
                        onClicked: { playback.goOn(page.movie.path, page.movie.resume || 0); page.openNowPlaying() }
                    }
                    PillButton {
                        visible: !!page.movie.resume
                        text: "Play from the start"; pillHeight: 52
                        onClicked: page.play(0)
                    }
                    PillButton {
                        glyph: "folder"; text: "Open folder"; pillHeight: 52
                        visible: page.movie.folderRel !== undefined && page.movie.folderRel !== null
                        onClicked: page.openFolder(page.movie.src, page.movie.folderRel)
                    }
                    PillButton { text: "Rename"; outlined: true; pillHeight: 52; visible: !renaming.visible
                                 onClicked: renaming.visible = true }
                    BusyIndicator { running: !!page.movie.loading; visible: running; implicitWidth: 30; implicitHeight: 30 }
                }
                RenameRow {
                    id: renaming
                    visible: false
                    Layout.fillWidth: true
                    kind: "movie"; key: page.movie.key || ""; title: page.movie.title || ""
                    year: page.movie.year || 0; custom: !!page.movie.custom
                    onDone: visible = false
                }
                Text { textFormat: Text.PlainText;
                    visible: !!page.movie.file
                    Layout.fillWidth: true
                    text: page.movie.file || ""
                    elide: Text.ElideMiddle
                    color: Theme.textFaint; font.family: Theme.mono; font.pixelSize: 12
                }
            }
        }
        Item { implicitHeight: 24 }
    }
}
