import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

// The next few episodes after what's playing.
Glass {
    id: card
    property var items: []
    radius: 20
    visible: items.length > 0
    implicitHeight: column.implicitHeight + 24

    ColumnLayout {
        id: column
        anchors.fill: parent
        anchors.margins: 10
        anchors.topMargin: 14
        spacing: 4
        RowLayout {
            Layout.fillWidth: true
            Layout.leftMargin: 6; Layout.rightMargin: 6; Layout.bottomMargin: 6
            Text { textFormat: Text.PlainText; text: "Up next"; color: Theme.text; font.family: Theme.font; font.pixelSize: 14; font.weight: Font.ExtraBold }
            Item { Layout.fillWidth: true }
            Text { textFormat: Text.PlainText; text: playback.autoNext ? "Autoplay on" : "Autoplay off"; color: Theme.textDim
                   font.family: Theme.font; font.pixelSize: 12 }
        }
        Repeater {
            model: card.items
            delegate: AbstractButton {
                id: row
                required property var modelData
                Layout.fillWidth: true
                implicitHeight: 44
                hoverEnabled: true
                Accessible.name: "Play " + modelData.title
                onClicked: playback.play(modelData.path, modelData.resume)
                background: Rectangle { radius: 12; color: row.hovered ? Theme.hover : "transparent" }
                contentItem: RowLayout {
                    spacing: 10
                    Rectangle {
                        Layout.leftMargin: 6
                        width: 56; height: 32; radius: 6; color: Theme.subtle
                        Text { textFormat: Text.PlainText; anchors.centerIn: parent; text: row.modelData.number ? "E" + row.modelData.number : ""; color: Theme.textFaint
                               font.family: Theme.font; font.pixelSize: 11; font.weight: Font.ExtraBold }
                    }
                    Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: row.modelData.title; color: Theme.text; elide: Text.ElideRight
                           font.family: Theme.font; font.pixelSize: 13; font.weight: Font.Bold }
                    Text { textFormat: Text.PlainText; Layout.rightMargin: 6; text: row.modelData.length; color: Theme.textDim
                           font.family: Theme.font; font.pixelSize: 11 }
                }
            }
        }
    }
}
