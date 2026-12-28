import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

// Every key and what it does ("?"), and the way to change them.
Popup {
    id: dialog
    objectName: "keysHelp"
    signal change()
    modal: true
    focus: true
    anchors.centerIn: Overlay.overlay
    width: Math.min(720, parent ? parent.width - 64 : 720)
    height: Math.min(implicitHeight, parent ? parent.height - 64 : implicitHeight)
    padding: 24
    background: Glass { menu: true; radius: 22 }
    contentItem: ColumnLayout {
        spacing: 18
        RowLayout {
            Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: "Keys"; color: Theme.text; font.family: Theme.font
                   font.pixelSize: 20; font.weight: Font.ExtraBold }
            PillButton { objectName: "changeKeys"; text: "Change keys"; outlined: true; pillHeight: 38
                         onClicked: { dialog.close(); dialog.change() } }
            IconButton { glyph: "close"; tip: "Close"; flat: true; onClicked: dialog.close() }
        }
        Flickable {
            Layout.fillWidth: true
            Layout.fillHeight: true
            implicitHeight: groups.implicitHeight
            contentHeight: groups.implicitHeight
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar {}
            RowLayout {
                id: groups
                width: parent.width
                spacing: 32
                Repeater {
                    model: dialog.width >= 560 ? [["Playback", "Volume"], ["TV menus", "Window"]]
                                               : [["Playback", "Volume", "TV menus", "Window"]]
                    delegate: ColumnLayout {
                        id: side
                        required property var modelData
                        Layout.alignment: Qt.AlignTop
                        Layout.fillWidth: true
                        Layout.preferredWidth: 1
                        spacing: 18
                        Repeater {
                            model: side.modelData
                            delegate: ColumnLayout {
                                id: group
                                required property string modelData
                                Layout.fillWidth: true
                                spacing: 8
                                Text { textFormat: Text.PlainText; text: group.modelData.toUpperCase(); color: Theme.textDim; font.family: Theme.font
                                       font.pixelSize: 12; font.weight: Font.Bold; font.letterSpacing: 1 }
                                Repeater {
                                    model: keys.rows.filter(r => r.group === group.modelData && r.key !== "")
                                    delegate: RowLayout {
                                        required property var modelData
                                        Layout.fillWidth: true
                                        spacing: 12
                                        Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: modelData.title; color: Theme.text; wrapMode: Text.WordWrap
                                               font.family: Theme.font; font.pixelSize: 14 }
                                        KeyCap { text: modelData.key }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
