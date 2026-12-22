import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

Flickable {
    id: page
    signal openShow(string key)
    signal openMovie(string key)
    signal openNowPlaying()
    contentHeight: column.implicitHeight
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.vertical: ScrollBar {}

    readonly property var hero: library.continueItems.length ? library.continueItems[0] : null

    ColumnLayout {
        id: column
        width: page.width
        spacing: 24

        ColumnLayout {
            Layout.topMargin: 24
            spacing: 14
            Text {
                text: (library.greetingText.replace(".", "") + (page.hero ? " · up next" : "")).toUpperCase()
                color: Theme.textDim; font.family: Theme.font; font.pixelSize: 13
                font.weight: Font.Bold; font.letterSpacing: 1.8
            }
            Text {
                Layout.fillWidth: true
                text: page.hero ? page.hero.title : library.greetingText
                wrapMode: Text.WordWrap
                color: Theme.text; font.family: Theme.font; font.pixelSize: 72
                font.weight: Font.ExtraBold; font.letterSpacing: -2; lineHeight: 0.95
            }
            Text {
                visible: !!page.hero
                text: page.hero ? [page.hero.subtitle, page.hero.detail].filter(s => s).join(" · ") : ""
                color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 17
            }
            Text {
                visible: !page.hero && !library.loading
                text: library.shows.length || library.movies.length ? "Pick something below to start watching."
                      : "Your library is empty. Add a media folder in Settings."
                color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 17
            }
            RowLayout {
                visible: !!page.hero
                Layout.topMargin: 8
                spacing: 12
                PillButton { text: "Resume"; glyph: "play"; primary: true; pillHeight: 52
                             onClicked: { playback.play(page.hero.path, page.hero.resume); page.openNowPlaying() } }
                PillButton { visible: !!page.hero; pillHeight: 52
                             text: page.hero && page.hero.kind === "show" ? "All episodes" : "Details"
                             onClicked: page.hero.kind === "show" ? page.openShow(page.hero.key) : page.openMovie(page.hero.key) }
            }
        }

        Shelf {
            title: "Keep watching"
            items: library.continueItems
            landscape: true
        }
        Shelf {
            title: "Shows"
            items: library.shows
        }
        Shelf {
            title: "Movies"
            items: library.movies
        }
        Item { implicitHeight: 8 }
    }

    component Shelf: ColumnLayout {
        id: shelf
        property string title
        property var items: []
        property bool landscape: false
        visible: items.length > 0
        Layout.fillWidth: true
        spacing: 12
        Text { text: shelf.title; color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 16; font.weight: Font.Bold }
        ListView {
            Layout.fillWidth: true
            implicitHeight: shelf.landscape ? 176 : 250
            orientation: ListView.Horizontal
            spacing: 14
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            model: shelf.items
            delegate: AbstractButton {
                id: tile
                required property var modelData
                width: shelf.landscape ? 220 : 132
                height: ListView.view.height
                hoverEnabled: true
                Accessible.name: modelData.title
                onClicked: modelData.kind === "show" ? page.openShow(modelData.key) : page.openMovie(modelData.key)
                contentItem: ColumnLayout {
                    spacing: 8
                    Poster {
                        Layout.fillWidth: true
                        Layout.preferredHeight: shelf.landscape ? width * 9 / 16 : width * 3 / 2
                        source: tile.modelData.art
                        title: tile.modelData.title
                        progress: shelf.landscape ? tile.modelData.progress : 0
                        landscape: shelf.landscape
                        typesetTitle: false
                        border.color: tile.hovered ? Qt.rgba(1, 1, 1, 0.5) : "transparent"
                        border.width: 2
                    }
                    Text { Layout.fillWidth: true; text: tile.modelData.title; color: Theme.text; elide: Text.ElideRight
                           font.family: Theme.font; font.pixelSize: 14; font.weight: Font.Bold }
                    Text { Layout.fillWidth: true; elide: Text.ElideRight
                           text: shelf.landscape ? [tile.modelData.subtitle, tile.modelData.detail].filter(s => s).join(" · ")
                                                 : tile.modelData.meta || ""
                           color: Theme.textDim; font.family: Theme.font; font.pixelSize: 12 }
                    Item { Layout.fillHeight: true }
                }
            }
        }
    }
}
