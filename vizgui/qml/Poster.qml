import QtQuick
import "."

// Artwork with a typeset fallback while it loads or when there is none.
Rectangle {
    id: poster
    property string source: ""
    property string title: ""
    property real progress: 0
    property bool landscape: false
    // Off where a caption under the poster already names it.
    property bool typesetTitle: true
    radius: 12
    color: fallbackTint(title)
    clip: true

    function fallbackTint(t) {
        const tints = ["#9a3412", "#115e59", "#5b21b6", "#334155", "#166534", "#9d174d", "#1e3a8a", "#854d0e"]
        let h = 0
        for (let i = 0; i < t.length; i++) h = (h * 31 + t.charCodeAt(i)) >>> 0
        return tints[h % tints.length]
    }

    Text { textFormat: Text.PlainText;
        visible: poster.typesetTitle && !art.hasArt
        anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom
        anchors.margins: 12
        text: poster.title
        wrapMode: Text.WordWrap
        maximumLineCount: 3
        elide: Text.ElideRight
        color: "white"
        font.family: Theme.font; font.pixelSize: poster.landscape ? 17 : 16
        font.weight: Font.ExtraBold
        lineHeight: 0.95
    }
    Image {
        id: art
        anchors.fill: parent
        source: poster.source
        asynchronous: true
        cache: true
        fillMode: Image.PreserveAspectCrop
        sourceSize.width: 400
        readonly property bool hasArt: status === Image.Ready && implicitWidth > 1
        visible: hasArt
    }
    Rectangle {
        visible: poster.progress > 0
        anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom
        height: 4
        color: Qt.rgba(0, 0, 0, 0.35)
        Rectangle { height: parent.height; width: parent.width * Math.min(1, poster.progress); color: "white" }
    }
}
