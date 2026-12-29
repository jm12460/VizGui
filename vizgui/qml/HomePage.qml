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
            Text { textFormat: Text.PlainText;
                text: (library.greetingText.replace(".", "") + (page.hero ? " · up next" : "")).toUpperCase()
                color: Theme.textDim; font.family: Theme.font; font.pixelSize: 13
                font.weight: Font.Bold; font.letterSpacing: 1.8
            }
            Text { textFormat: Text.PlainText;
                Layout.fillWidth: true
                text: page.hero ? page.hero.title : library.greetingText
                wrapMode: Text.WordWrap
                color: Theme.text; font.family: Theme.font; font.pixelSize: 72
                font.weight: Font.ExtraBold; font.letterSpacing: -2; lineHeight: 0.95
            }
            Text { textFormat: Text.PlainText;
                visible: !!page.hero
                Layout.fillWidth: true; wrapMode: Text.WordWrap
                text: page.hero ? [page.hero.subtitle, page.hero.detail].filter(s => s).join(" · ") : ""
                color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 17
            }
            Text { textFormat: Text.PlainText;
                visible: !page.hero && !library.loading
                Layout.fillWidth: true; wrapMode: Text.WordWrap
                text: library.shows.length || library.movies.length ? "Pick something below to start watching."
                      : "Your library is empty. Add a media folder in Settings."
                color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 17
            }
            RowLayout {
                visible: !!page.hero
                Layout.topMargin: 8
                spacing: 12
                PillButton { text: "Resume"; glyph: "play"; primary: true; pillHeight: 52
                             onClicked: { playback.goOn(page.hero.path, page.hero.resume); page.openNowPlaying() } }
                PillButton { visible: !!page.hero; pillHeight: 52
                             text: page.hero && page.hero.kind === "show" ? "All episodes" : "Details"
                             onClicked: page.hero.kind === "show" ? page.openShow(page.hero.key) : page.openMovie(page.hero.key) }
            }
        }

        Shelf {
            title: "Keep watching"
            items: library.continueItems
            landscape: true
            managed: true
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

    component Arrow: IconButton {
        property var list
        property int way: 1
        visible: way < 0 ? list.contentX > 1 : list.contentX < list.most - 1
        onClicked: list.turn(way)
        Rectangle { z: -1; anchors.fill: parent; radius: width / 2; color: Theme.panelMenu; border.color: Theme.panelBorder }
    }

    component Shelf: ColumnLayout {
        id: shelf
        property string title
        property var items: []
        property bool landscape: false
        property bool managed: false
        visible: items.length > 0
        Layout.fillWidth: true
        spacing: 12
        RowLayout {
            spacing: 14
            Text { textFormat: Text.PlainText; text: shelf.title; color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 16; font.weight: Font.Bold }
            Text { textFormat: Text.PlainText;
                visible: shelf.managed
                text: "Manage"
                color: manageArea.containsMouse ? Theme.text : Theme.accentSoft
                font.family: Theme.font; font.pixelSize: 13; font.weight: Font.Bold
                MouseArea { id: manageArea; anchors.fill: parent; hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor; onClicked: { recent.load(); recentPopup.open() } }
            }
        }
        Item {
            Layout.fillWidth: true
            implicitHeight: (shelf.landscape ? 176 : 250) + 10
            ListView {
                id: row
                anchors.fill: parent
                anchors.bottomMargin: 10
                readonly property real most: Math.max(0, contentWidth - width)
                // Nearly a full row further, so one tile stays as a landmark.
                function turn(way) {
                    glide.to = Math.max(0, Math.min(most, contentX + way * Math.max(width - 180, 180)))
                    glide.restart()
                }
                NumberAnimation { id: glide; target: row; property: "contentX"; duration: 260; easing.type: Easing.OutCubic }
                onMovementStarted: glide.stop()
                ScrollBar.horizontal: ScrollBar {
                    parent: row.parent
                    anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
                    policy: row.most > 1 ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
                    onPressedChanged: glide.stop()
                }
                // The plain wheel scrolls the page; with Shift, the row under the mouse.
                WheelHandler {
                    acceptedModifiers: Qt.ShiftModifier
                    onWheel: (event) => {
                        const by = event.angleDelta.x || event.angleDelta.y
                        glide.stop()
                        row.contentX = Math.max(0, Math.min(row.most, row.contentX - by))
                    }
                }
                orientation: ListView.Horizontal
                spacing: 14
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                model: shelf.items.length       // (a changed list keeps its place in the row)
                delegate: AbstractButton {
                    id: tile
                    required property int index
                    readonly property var modelData: shelf.items[index] || ({ title: "", art: "", progress: 0 })
                    onActiveFocusChanged: if (activeFocus) { glide.stop(); row.positionViewAtIndex(index, ListView.Contain) }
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
                        Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: tile.modelData.title; color: Theme.text; elide: Text.ElideRight
                               font.family: Theme.font; font.pixelSize: 14; font.weight: Font.Bold }
                        Text { textFormat: Text.PlainText; Layout.fillWidth: true; elide: Text.ElideRight
                               text: shelf.landscape ? [tile.modelData.subtitle, tile.modelData.detail].filter(s => s).join(" · ")
                                                     : tile.modelData.meta || ""
                               color: Theme.textDim; font.family: Theme.font; font.pixelSize: 12 }
                        Item { Layout.fillHeight: true }
                    }
                }
            }
            Arrow { list: row; way: -1; x: 6; y: shelf.landscape ? 40 : 77; glyph: "chevronLeft"; tip: "Back" }
            Arrow { list: row; way: 1; x: parent.width - width - 6; y: shelf.landscape ? 40 : 77; glyph: "chevronRight"; tip: "More " + shelf.title.toLowerCase() }
        }
    }

    Popup {
        id: recentPopup
        property bool confirmClear: false
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(620, parent ? parent.width - 64 : 620)
        height: Math.min(560, parent ? parent.height - 120 : 560)
        modal: true
        focus: true
        padding: 20
        onClosed: confirmClear = false
        background: Glass { strong: true; radius: 22 }
        contentItem: ColumnLayout {
            spacing: 12
            RowLayout {
                Text { textFormat: Text.PlainText; text: "Recently watched"; color: Theme.text; font.family: Theme.font; font.pixelSize: 18; font.weight: Font.ExtraBold }
                Item { Layout.fillWidth: true }
                PillButton {
                    visible: recent.items.length > 0
                    text: recentPopup.confirmClear ? "Forget all of it?" : "Clear all"; outlined: !recentPopup.confirmClear
                    pillHeight: 36
                    onClicked: recentPopup.confirmClear ? (recent.clearAll(), recentPopup.confirmClear = false)
                                                       : (recentPopup.confirmClear = true)
                }
                IconButton { glyph: "close"; tip: "Close"; flat: true; onClicked: recentPopup.close() }
            }
            Text { textFormat: Text.PlainText; Layout.fillWidth: true; wrapMode: Text.WordWrap; color: Theme.textDim; font.family: Theme.font; font.pixelSize: 13
                   text: "Forgetting something removes its saved position, so it leaves Keep watching. The files stay." }
            ListView {
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                spacing: 6
                model: recent.items
                delegate: RowLayout {
                    required property var modelData
                    width: ListView.view.width
                    spacing: 12
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: modelData.title; elide: Text.ElideRight; color: Theme.text
                               font.family: Theme.font; font.pixelSize: 14; font.weight: Font.Bold }
                        Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: modelData.detail; color: Theme.textDim
                               font.family: Theme.font; font.pixelSize: 12 }
                    }
                    PillButton { text: "Forget"; outlined: true; pillHeight: 36; onClicked: recent.forget(modelData.path) }
                }
                Text { textFormat: Text.PlainText; anchors.centerIn: parent; visible: recent.items.length === 0; text: "Nothing watched recently."
                       color: Theme.textDim; font.family: Theme.font; font.pixelSize: 13 }
            }
        }
    }
}
