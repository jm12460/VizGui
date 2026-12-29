import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

// The Shows and Movies tabs: a poster grid with sorting. Shows open their
// page; movies start playing.
Flickable {
    id: page
    signal openNowPlaying()
    signal openShow(string key)
    signal openMovie(string key)
    signal addFolder()
    property string heading: "Movies"
    property string noun: "movie"
    property string emptyText: "No movies yet. Add a movies folder in Settings."
    property var items: []
    property string sort: "added"
    contentHeight: column.implicitHeight
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.vertical: ScrollBar {}

    // Same orders as the classic library view (library.sort_items); ties
    // and items without the field fall back to title order.
    readonly property var sorted: {
        const items = page.items.slice()
        const byTitle = (a, b) => a.title.localeCompare(b.title, undefined, { numeric: true, sensitivity: "base" })
        items.sort(byTitle)
        if (sort === "added") return items.sort((a, b) => (b.added || 0) - (a.added || 0))
        if (sort === "watched") return items.sort((a, b) => (b.lastWatched || 0) - (a.lastWatched || 0))
        if (sort === "year") return items.sort((a, b) => (!a.year - !b.year) || (b.year || 0) - (a.year || 0))
        if (sort === "unwatched")
            return items.filter(m => m.kind === "show" ? m.state !== "done" : m.progress < 0.95)
        return items
    }
    readonly property bool anyYears: items.some(m => m.year)

    ColumnLayout {
        id: column
        width: page.width
        spacing: 24
        RowLayout {
            spacing: 16
            Text { textFormat: Text.PlainText; text: page.heading; color: Theme.text; font.family: Theme.font; font.pixelSize: 40; font.weight: Font.ExtraBold }
            Text { textFormat: Text.PlainText; text: page.items.length + " " + page.noun + (page.items.length === 1 ? "" : "s")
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
                    model: [["added", "Recently added"], ["title", "A–Z"], ["watched", "Recently watched"],
                            ["unwatched", "Unwatched"]].concat(page.anyYears ? [["year", "Year"]] : [])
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
                        contentItem: Text { textFormat: Text.PlainText; id: label; text: pill.modelData[1]; color: pill.active ? Theme.ground : Theme.textSoft
                                            font.family: Theme.font; font.pixelSize: 13; font.weight: Font.Bold
                                            horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                    }
                }
            }
        }
        Text { textFormat: Text.PlainText;
            visible: page.sort === "unwatched" && page.items.length > 0 && page.sorted.length === 0
            text: "You've watched everything here."
            color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 15
        }
        Text { textFormat: Text.PlainText;
            visible: page.items.length === 0 && !library.loading
            text: library.sourceFilter >= 0 ? "Nothing here from " + library.sourceLabel + ". Pick All sources at the top left."
                                            : page.emptyText
            color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 15
        }
        PillButton {
            visible: page.items.length === 0 && !library.loading && library.sourceFilter < 0
            text: "Add a folder"; glyph: "folder"; primary: true; pillHeight: 44
            onClicked: page.addFolder()
        }
        GridLayout {
            Layout.fillWidth: true
            Layout.bottomMargin: 24
            id: movieGrid
            columns: Math.max(2, Math.floor((page.width + 14) / 154))
            // Whole pixels, rounded down: the grid rounds each column up, and the last one was cut off.
            readonly property real tileWidth: Math.floor((page.width - (columns - 1) * columnSpacing) / columns)
            columnSpacing: 14
            rowSpacing: 18
            Repeater {
                model: page.sorted
                delegate: AbstractButton {
                    id: tile
                    required property var modelData
                    Layout.preferredWidth: movieGrid.tileWidth
                    implicitHeight: posterItem.height + 68
                    hoverEnabled: true
                    Accessible.name: modelData.title
                    onClicked: {
                        if (modelData.kind === "show") page.openShow(modelData.key)
                        else page.openMovie(modelData.key)
                    }
                    contentItem: ColumnLayout {
                        spacing: 8
                        Poster { id: posterItem; Layout.fillWidth: true; Layout.preferredHeight: width * 1.5
                                 source: tile.modelData.art || ""; title: tile.modelData.title || ""; progress: tile.modelData.progress || 0; typesetTitle: false
                                 border.color: tile.hovered ? Qt.rgba(1, 1, 1, 0.5) : "transparent"; border.width: 2 }
                        Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: tile.modelData.title; color: Theme.text
                               elide: Text.ElideRight; font.family: Theme.font; font.pixelSize: 14; font.weight: Font.Bold }
                        Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: tile.modelData.meta || ""; color: Theme.textDim
                               wrapMode: Text.WordWrap; maximumLineCount: 2; elide: Text.ElideRight
                               font.family: Theme.font; font.pixelSize: 12 }
                    }
                }
            }
        }
    }
}
