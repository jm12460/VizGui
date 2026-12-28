import QtQuick
import "."

// A key, as it looks on a keyboard.
Rectangle {
    property alias text: label.text
    property bool lit: false
    implicitWidth: Math.max(34, label.implicitWidth + 20)
    implicitHeight: 30
    radius: 8
    color: lit ? Theme.hover : Theme.subtle
    border.color: lit ? Theme.accentSoft : Theme.panelBorder
    Text { textFormat: Text.PlainText; id: label; anchors.centerIn: parent; color: Theme.text
           font.family: Theme.font; font.pixelSize: 13; font.weight: Font.Bold }
}
