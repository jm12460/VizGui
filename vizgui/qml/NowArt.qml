import QtQuick
import "."

// Artwork for what's playing: the library poster of its show or movie
// (matched by the title read from the file name), else a TV icon.
Rectangle {
    id: box
    property real iconSize: 22
    // Re-read when the library loads, not only when playback changes.
    readonly property string art: (library.shows, library.movies, library.artFor(playback.showTitle))
    color: Theme.subtle
    border.color: Qt.rgba(1, 1, 1, 0.10)
    clip: true
    Icon { anchors.centerIn: parent; visible: !poster.hasArt; name: "tv"; size: box.iconSize; color: Theme.textFaint }
    Image {
        id: poster
        readonly property bool hasArt: status === Image.Ready && implicitWidth > 1
        anchors.fill: parent
        source: box.art
        asynchronous: true
        cache: true
        fillMode: Image.PreserveAspectCrop
        sourceSize.width: 400
        visible: hasArt
    }
}
