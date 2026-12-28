import QtQuick
import "."

// A person's color with the first letter of their name.
Rectangle {
    property string initial: ""
    property real size: 32
    width: size; height: size; radius: size / 2
    implicitWidth: size; implicitHeight: size
    Text { textFormat: Text.PlainText; anchors.centerIn: parent; text: parent.initial; color: Theme.ground
           font.family: Theme.font; font.pixelSize: Math.round(parent.size * 0.46); font.weight: Font.ExtraBold }
}
