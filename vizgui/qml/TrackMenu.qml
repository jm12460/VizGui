import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

PillButton {
    id: button
    property string label
    property var tracks: []
    property bool allowOff: false
    signal picked(var index)
    visible: tracks.length > 0
    text: label
    pillHeight: 40
    onClicked: { const byKey = visualFocus; menu.open(); if (byKey) choices.start() }
    function open() { menu.open(); choices.start() }         // with the keyboard
    Popup {
        id: menu
        focus: true
        y: -height - 8
        width: 260
        padding: 6
        background: Glass { strong: true; radius: 14 }
        contentItem: MenuColumn {
            id: choices
            spacing: 2
            Repeater {
                model: (button.allowOff ? [{ index: -1, label: "Off" }] : []).concat(button.tracks)
                delegate: AbstractButton {
                    id: item
                    required property var modelData
                    Layout.fillWidth: true
                    implicitHeight: 40
                    hoverEnabled: true
                    onClicked: { button.picked(modelData.index); menu.close() }
                    background: Rectangle { radius: 10; color: item.hovered ? Theme.hover : "transparent"
                                            border.color: item.visualFocus ? Theme.accentSoft : "transparent" }
                    contentItem: Text { textFormat: Text.PlainText; leftPadding: 12; text: item.modelData.label; color: Theme.text
                                        verticalAlignment: Text.AlignVCenter; elide: Text.ElideRight
                                        font.family: Theme.font; font.pixelSize: 14 }
                }
            }
        }
    }
}
