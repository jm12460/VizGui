import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

// One box for everything: shows and movies by title, episodes and other
// files by name, folders to open in Files. Every word must match.
Flickable {
    id: page
    signal openShow(string key)
    signal openMovie(string key)
    signal openFolder(int source, string folder)
    signal openNowPlaying()
    contentHeight: column.implicitHeight
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.vertical: ScrollBar {}
    onVisibleChanged: if (visible) {
        if (box.text !== search.query) box.text = search.query
        box.forceActiveFocus()
    }

    Timer { id: debounce; interval: 300; onTriggered: search.search(box.text) }

    component Heading: Text { textFormat: Text.PlainText;
        property int count: 0
        property string label
        text: label + "  " + count
        color: Theme.text; font.family: Theme.font; font.pixelSize: 16; font.weight: Font.ExtraBold
    }
    component Hit: AbstractButton {
        id: hit
        property string glyph: "play"
        property string title
        property string detail
        property string tint: ""
        Layout.fillWidth: true
        implicitHeight: 60
        hoverEnabled: true
        Accessible.name: title
        background: Glass { radius: 14; border.color: hit.hovered ? Qt.rgba(1, 1, 1, 0.3) : Theme.panelBorder }
        contentItem: RowLayout {
            spacing: 14
            Rectangle {
                Layout.leftMargin: 8
                width: 72; height: 42; radius: 8
                color: hit.tint || Theme.subtle
                Icon { anchors.centerIn: parent; name: hit.glyph; size: 18; color: Theme.textSoft }
            }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 2
                Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: hit.title; elide: Text.ElideRight; color: Theme.text
                       font.family: Theme.font; font.pixelSize: 15; font.weight: Font.Bold }
                Text { textFormat: Text.PlainText; Layout.fillWidth: true; visible: text !== ""; text: hit.detail; elide: Text.ElideMiddle
                       color: Theme.textDim; font.family: Theme.font; font.pixelSize: 12 }
            }
        }
    }

    ColumnLayout {
        id: column
        width: page.width
        spacing: 22

        Glass {
            Layout.fillWidth: true
            implicitHeight: 64
            radius: 32
            border.color: box.activeFocus ? Qt.rgba(1, 0.54, 0.24, 0.55) : Theme.panelBorder
            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 22; anchors.rightMargin: 18
                spacing: 14
                Icon { name: "search"; size: 22 }
                TextField {
                    id: box
                    Layout.fillWidth: true
                    placeholderText: "Search shows, episodes, movies and files"
                    placeholderTextColor: Theme.textDim
                    color: Theme.text
                    font.family: Theme.font; font.pixelSize: 22; font.weight: Font.Bold
                    background: Item {}
                    Accessible.name: "Search everything"
                    onTextChanged: debounce.restart()
                    onAccepted: { debounce.stop(); search.search(text) }
                    Keys.onEscapePressed: text = ""
                }
                BusyIndicator { running: search.searching; visible: running; implicitWidth: 28; implicitHeight: 28 }
            }
        }

        Text { textFormat: Text.PlainText;
            visible: search.query === ""
            text: "Type a show, an episode name or part of a file name. Every word has to match."
            color: Theme.textDim; font.family: Theme.font; font.pixelSize: 14
        }
        Text { textFormat: Text.PlainText;
            visible: search.empty
            text: "Nothing matches “" + search.query + "”."
            color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 15
        }
        Repeater {
            model: search.errors
            delegate: Text { textFormat: Text.PlainText; required property var modelData; text: modelData; color: Theme.warn
                             font.family: Theme.font; font.pixelSize: 13 }
        }

        ColumnLayout {
            visible: search.shows.length > 0
            Layout.fillWidth: true
            spacing: 8
            Heading { label: "Shows"; count: search.shows.length }
            Repeater {
                model: search.shows
                delegate: Hit {
                    required property var modelData
                    glyph: "tv"; title: modelData.title; detail: modelData.meta || ""
                    onClicked: page.openShow(modelData.key)
                }
            }
        }
        ColumnLayout {
            visible: search.movies.length > 0
            Layout.fillWidth: true
            spacing: 8
            Heading { label: "Movies"; count: search.movies.length }
            Repeater {
                model: search.movies
                delegate: Hit {
                    required property var modelData
                    title: modelData.title; detail: modelData.subtitle || ""
                    onClicked: page.openMovie(modelData.key)
                }
            }
        }
        ColumnLayout {
            visible: search.episodes.length > 0
            Layout.fillWidth: true
            spacing: 8
            Heading { label: "Episodes"; count: search.episodes.length }
            Repeater {
                model: search.episodes
                delegate: Hit {
                    required property var modelData
                    title: [modelData.show, modelData.match].filter(s => s).join(" · ")
                    detail: modelData.name
                    onClicked: playback.requestPlay(modelData.path)
                }
            }
        }
        ColumnLayout {
            visible: search.folders.length > 0
            Layout.fillWidth: true
            spacing: 8
            Heading { label: "Folders"; count: search.folders.length }
            Repeater {
                model: search.folders
                delegate: Hit {
                    required property var modelData
                    glyph: "folder"; title: modelData.name; detail: modelData.rel
                    onClicked: page.openFolder(modelData.src, modelData.rel)
                }
            }
        }
        ColumnLayout {
            visible: search.files.length > 0
            Layout.fillWidth: true
            Layout.bottomMargin: 24
            spacing: 8
            Heading { label: "Files"; count: search.files.length }
            Repeater {
                model: search.files
                delegate: Hit {
                    required property var modelData
                    title: modelData.match || modelData.name; detail: modelData.rel
                    onClicked: playback.requestPlay(modelData.path)
                }
            }
        }
    }
}
