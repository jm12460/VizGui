import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

Flickable {
    id: page
    signal openNowPlaying()
    property string sort: "added"
    contentHeight: column.implicitHeight
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.vertical: ScrollBar {}

    readonly property var sorted: {
        const items = library.movies.slice()
        const byTitle = (a, b) => a.title.localeCompare(b.title)
        if (sort === "title") return items.sort(byTitle)
        if (sort === "year") return items.sort((a, b) => (b.year || 0) - (a.year || 0) || byTitle(a, b))
        if (sort === "unwatched") return items.filter(m => m.progress < 0.95).sort(byTitle)
        return items   // library order: the server's "recently added" sort comes later
    }

    ColumnLayout {
        id: column
        width: page.width
        spacing: 24
        RowLayout {
            spacing: 16
            Text { text: "Movies"; color: Theme.text; font.family: Theme.font; font.pixelSize: 40; font.weight: Font.ExtraBold }
            Text { text: library.movies.length + (library.movies.length === 1 ? " movie" : " movies")
                   color: Theme.textDim; font.family: Theme.font; font.pixelSize: 14 }
        }
        Glass {
            radius: 22
            implicitHeight: 44
            implicitWidth: sorts.implicitWidth + 8
            RowLayout {
                id: sorts
                anchors.centerIn: parent
                spacing: 2
                Repeater {
                    model: [["added", "Library order"], ["title", "A–Z"], ["year", "Year"], ["unwatched", "Unwatched"]]
                    delegate: AbstractButton {
                        id: pill
                        required property var modelData
                        readonly property bool active: page.sort === modelData[0]
                        implicitHeight: 36
                        implicitWidth: label.implicitWidth + 28
                        hoverEnabled: true
                        Accessible.name: modelData[1]
                        onClicked: page.sort = modelData[0]
                        background: Rectangle { radius: 18; color: pill.active ? "white" : pill.hovered ? Theme.hover : "transparent" }
                        contentItem: Text { id: label; text: pill.modelData[1]; color: pill.active ? Theme.ground : Theme.textSoft
                                            font.family: Theme.font; font.pixelSize: 13; font.weight: Font.Bold
                                            horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                    }
                }
            }
        }
        Text {
            visible: library.movies.length === 0 && !library.loading
            text: "No movies yet. Add a movies folder in Settings."
            color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 15
        }
        GridLayout {
            Layout.fillWidth: true
            Layout.bottomMargin: 24
            id: movieGrid
            columns: Math.max(2, Math.floor((page.width + 14) / 154))
            readonly property real tileWidth: (page.width - (columns - 1) * columnSpacing) / columns
            columnSpacing: 14
            rowSpacing: 18
            Repeater {
                model: page.sorted
                delegate: AbstractButton {
                    id: tile
                    required property var modelData
                    Layout.preferredWidth: movieGrid.tileWidth
                    implicitHeight: posterItem.height + 28
                    hoverEnabled: true
                    Accessible.name: modelData.title
                    onClicked: { playback.play(modelData.path, modelData.resume); page.openNowPlaying() }
                    contentItem: ColumnLayout {
                        spacing: 8
                        Poster { id: posterItem; Layout.fillWidth: true; Layout.preferredHeight: width * 1.5
                                 source: tile.modelData.art; title: tile.modelData.title; progress: tile.modelData.progress
                                 border.color: tile.hovered ? Qt.rgba(1, 1, 1, 0.5) : "transparent"; border.width: 2 }
                        Text { text: tile.modelData.year ? String(tile.modelData.year) : ""; color: Theme.textDim
                               font.family: Theme.font; font.pixelSize: 12 }
                    }
                }
            }
        }
    }
}
