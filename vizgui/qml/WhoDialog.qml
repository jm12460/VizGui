import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

// "Who's watching?", asked once on each computer when there's more than one
// person, and again when the one picked here was removed.
Popup {
    id: dialog
    objectName: "whoDialog"
    modal: true
    focus: true
    closePolicy: Popup.NoAutoClose
    anchors.centerIn: Overlay.overlay
    width: Math.min(520, parent ? parent.width - 64 : 520)
    padding: 28
    visible: people.asking && !appState.firstRun
    background: Glass { menu: true; radius: 22 }
    contentItem: ColumnLayout {
        spacing: 20
        Text { textFormat: Text.PlainText; Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter; text: "Who's watching?"
               color: Theme.text; font.family: Theme.font; font.pixelSize: 24; font.weight: Font.ExtraBold }
        Flow {
            id: faces
            readonly property int across: Math.min(people.people.length, Math.floor((dialog.availableWidth + 12) / 124))
            Layout.alignment: Qt.AlignHCenter
            Layout.preferredWidth: across * 124 - 12
            spacing: 12
            Repeater {
                model: people.people
                delegate: AbstractButton {
                    id: face
                    required property var modelData
                    width: 112; height: 124
                    hoverEnabled: true
                    Accessible.name: modelData.name
                    onClicked: people.pick(modelData.id)
                    background: Rectangle { radius: 18; color: face.hovered ? Theme.hover : "transparent"
                                            border.color: face.visualFocus ? Theme.accentSoft : "transparent" }
                    contentItem: Item {
                        PersonDot { id: dot; anchors.horizontalCenter: parent.horizontalCenter; y: 10; size: 68
                                    color: face.modelData.color; initial: face.modelData.initial }
                        Text { textFormat: Text.PlainText; anchors.top: dot.bottom; anchors.topMargin: 10; width: parent.width
                               horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: face.modelData.name
                               color: Theme.text; font.family: Theme.font; font.pixelSize: 15; font.weight: Font.Bold }
                    }
                }
            }
        }
        Text { textFormat: Text.PlainText; Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap
               text: "Each person has their own Continue watching. This computer remembers who you pick; switch any time at the top."
               color: Theme.textDim; font.family: Theme.font; font.pixelSize: 13 }
    }
}
