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
    property string heading: "Movies"
    property string noun: "movie"
    property string emptyText: "No movies yet. Add a movies folder in Settings."
    property var items: []
    property string sort: "added"
    // -1: every source; otherwise a source's index (like the classic Library).
    property int source: -1
    readonly property var sources: library.sources
    // A source that's gone (removed in Settings) shows everything again.
    readonly property int activeSource: sources.some(s => s.index === source) ? source : -1
    readonly property var shown: activeSource < 0 ? items : items.filter(m => m.src === activeSource)
    contentHeight: column.implicitHeight
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.vertical: ScrollBar {}

    // Same orders as the classic library view (library.sort_items); ties
    // and items without the field fall back to title order.
    readonly property var sorted: {
        const items = page.shown.slice()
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
            Text { text: page.heading; color: Theme.text; font.family: Theme.font; font.pixelSize: 40; font.weight: Font.ExtraBold }
            Text { text: page.shown.length + " " + page.noun + (page.shown.length === 1 ? "" : "s")
                   color: Theme.textDim; font.family: Theme.font; font.pixelSize: 14 }
        }
        Flow {
        Layout.fillWidth: true
        spacing: 12
        Glass {
            radius: 22
            height: 44
            width: sorts.implicitWidth + 8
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
                        contentItem: Text { id: label; text: pill.modelData[1]; color: pill.active ? Theme.ground : Theme.textSoft
                                            font.family: Theme.font; font.pixelSize: 13; font.weight: Font.Bold
                                            horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                    }
                }
            }
        }
        Glass {
            visible: page.sources.length > 1
            radius: 22
            height: 44
            width: sourcePills.implicitWidth + 8
            RowLayout {
                id: sourcePills
                anchors.centerIn: parent
                spacing: 2
                Repeater {
                    model: [{ index: -1, name: "All sources" }].concat(page.sources)
                    delegate: AbstractButton {
                        id: sourcePill
                        required property var modelData
                        readonly property bool active: page.activeSource === modelData.index
                        implicitHeight: 36
                        implicitWidth: sourceLabel.implicitWidth + 28
                        hoverEnabled: true
                        Accessible.name: modelData.index < 0 ? "All sources" : "Source " + modelData.name
                        onClicked: page.source = modelData.index
                        background: Rectangle { radius: 18; color: sourcePill.active ? "white" : sourcePill.hovered ? Theme.hover : "transparent" }
                        contentItem: Text { id: sourceLabel; text: sourcePill.modelData.name
                                            color: sourcePill.active ? Theme.ground : Theme.textSoft
                                            font.family: Theme.font; font.pixelSize: 13; font.weight: Font.Bold
                                            horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                    }
                }
            }
        }
        }
        Text {
            visible: page.activeSource >= 0 && page.items.length > 0 && page.shown.length === 0
            text: "Nothing from this source here."
            color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 15
        }
        Text {
            visible: page.sort === "unwatched" && page.shown.length > 0 && page.sorted.length === 0
            text: "You've watched everything here."
            color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 15
        }
        Text {
            visible: page.items.length === 0 && !library.loading
            text: page.emptyText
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
                        Text { Layout.fillWidth: true; text: tile.modelData.title; color: Theme.text
                               elide: Text.ElideRight; font.family: Theme.font; font.pixelSize: 14; font.weight: Font.Bold }
                        Text { Layout.fillWidth: true; text: tile.modelData.meta || ""; color: Theme.textDim
                               wrapMode: Text.WordWrap; maximumLineCount: 2; elide: Text.ElideRight
                               font.family: Theme.font; font.pixelSize: 12 }
                    }
                }
            }
        }
    }
}
