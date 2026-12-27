import QtQuick
import "."

// Position bar; drag or click to seek when `seekable`. Where the pointer is,
// a bubble says which time that is (`timeAt`, from 0..1 to its text). On the
// knob it says the time it's at (`now`), and a click there changes nothing.
Item {
    id: bar
    property real value: 0          // 0..1
    property bool seekable: false
    property real thickness: 4
    property bool knob: false
    property color fill: Theme.accent
    property var timeAt: null
    property string now: ""
    readonly property real shown: Math.max(0, Math.min(1, area.pressed ? area.preview : value))
    readonly property bool atKnob: area.pressed ? area.held : area.containsMouse && area.overKnob(area.mouseX)
    readonly property real pointed: area.pressed ? area.preview : atKnob ? shown
                                                 : Math.max(0, Math.min(1, area.mouseX / Math.max(1, width)))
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
            width: track.width * bar.shown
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
        x: track.width * bar.shown - width / 2
    }
    Item {
        objectName: "seekBubble"
        visible: bar.seekable && bar.timeAt !== null && (area.pressed || area.containsMouse)
        x: track.width * bar.pointed
        y: track.y + track.height / 2 - 14
        Rectangle {                                  // its point
            width: 10; height: 10; rotation: 45; color: "white"
            anchors.horizontalCenter: parent.left; anchors.verticalCenter: parent.top
            anchors.verticalCenterOffset: -5
        }
        Rectangle {
            width: time.implicitWidth + 20; height: 28; radius: 9; color: "white"
            // over the pointer, but not past the ends of the bar
            x: Math.max(-parent.x, Math.min(bar.width - parent.x - width, -width / 2))
            y: -height - 4
            Text { textFormat: Text.PlainText;
                id: time
                objectName: "seekTime"
                anchors.centerIn: parent
                text: !parent.parent.visible ? "" : bar.atKnob && bar.now ? bar.now : bar.timeAt(bar.pointed)
                color: Theme.ground; font.family: Theme.font; font.pixelSize: 14; font.weight: Font.Bold
            }
        }
    }
    MouseArea {
        id: area
        property real preview: 0
        property bool held: false                    // the knob, not moved yet
        property real grip: 0                        // where on the knob
        function overKnob(x) { return Math.abs(x - width * bar.shown) <= 9 }
        function follow(x) { preview = Math.max(0, Math.min(1, (x - grip) / width)) }
        anchors.fill: parent
        enabled: bar.seekable
        hoverEnabled: true
        cursorShape: bar.seekable ? Qt.PointingHandCursor : Qt.ArrowCursor
        onPressed: mouse => {
            const at = bar.value                     // (`shown` follows `preview` by now)
            held = Math.abs(mouse.x - width * at) <= 9
            grip = held ? mouse.x - width * at : 0
            follow(mouse.x)
        }
        onPositionChanged: mouse => {
            if (!pressed || held && Math.abs(mouse.x - grip - width * preview) < 3) return
            held = false
            follow(mouse.x)
        }
        onReleased: if (!held) bar.seek(preview)
    }
}
