import QtQuick
import QtQuick.Layouts
import "."

// A tab that hasn't moved to the new interface yet.
Item {
    id: notYet
    property string title
    property string detail
    ColumnLayout {
        anchors.left: parent.left; anchors.right: parent.right
        spacing: 12
        Text { text: notYet.title; color: Theme.text; font.family: Theme.font; font.pixelSize: 40; font.weight: Font.ExtraBold }
        Text { Layout.fillWidth: true; Layout.maximumWidth: 620; text: notYet.detail; wrapMode: Text.WordWrap
               color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 15 }
    }
}
