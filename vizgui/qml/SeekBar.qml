import QtQuick
import "."

// Position bar; drag or click to seek when `seekable`.
Item {
    id: bar
    property real value: 0          // 0..1
    property bool seekable: false
    property real thickness: 4
    property bool knob: false
    property color fill: Theme.accent
    signal seek(real fraction)

    implicitHeight: Math.max(thickness, knob ? 18 : thickness) + 8

    Rectangle {
        id: track
        anchors.verticalCenter: parent.verticalCenter
        width: parent.width
        height: bar.thickness
        radius: height / 2
        color: Qt.rgba(1, 1, 1, 0.16)
        Rectangle {
            width: track.width * Math.max(0, Math.min(1, area.pressed ? area.preview : bar.value))
            height: parent.height
            radius: parent.radius
            color: bar.fill
        }
    }
    Rectangle {
        visible: bar.knob || area.containsMouse
        width: 16; height: 16; radius: 8
        color: "white"
        anchors.verticalCenter: parent.verticalCenter
        x: track.width * Math.max(0, Math.min(1, area.pressed ? area.preview : bar.value)) - width / 2
    }
    MouseArea {
        id: area
        property real preview: 0
        anchors.fill: parent
        enabled: bar.seekable
        hoverEnabled: true
        cursorShape: bar.seekable ? Qt.PointingHandCursor : Qt.ArrowCursor
        onPressed: mouse => preview = Math.max(0, Math.min(1, mouse.x / width))
        onPositionChanged: mouse => { if (pressed) preview = Math.max(0, Math.min(1, mouse.x / width)) }
        onReleased: bar.seek(preview)
    }
}
