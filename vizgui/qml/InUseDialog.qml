import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

// "Bob is watching on Den TV", after Play: another screen, or take over.
// Without a screen picked it asks right away where to play.
Popup {
    id: dialog
    objectName: "inUseDialog"
    property bool picking: false             // the list of other screens is open
    modal: true
    focus: true
    anchors.centerIn: Overlay.overlay
    width: Math.min(500, parent ? parent.width - 64 : 500)
    padding: 24
    visible: inUse.asking
    onVisibleChanged: if (visible) picking = inUse.nowhere
    onClosed: if (inUse.asking) inUse.leave()        // Escape, or a click beside it
    background: Glass { menu: true; radius: 22 }
    contentItem: ColumnLayout {
        spacing: 16
        Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: inUse.title; color: Theme.text; wrapMode: Text.WordWrap
               font.family: Theme.font; font.pixelSize: 20; font.weight: Font.ExtraBold }
        Text { textFormat: Text.PlainText; Layout.fillWidth: true; wrapMode: Text.WordWrap; color: Theme.textSoft
               font.family: Theme.font; font.pixelSize: 14; text: inUse.text }
        ColumnLayout {
            visible: dialog.picking
            Layout.fillWidth: true
            spacing: 6
            Repeater {
                model: dialog.picking ? inUse.others : []
                delegate: AbstractButton {
                    id: choice
                    required property var modelData
                    objectName: "inUseScreen"
                    Layout.fillWidth: true
                    implicitHeight: 54
                    hoverEnabled: true
                    Accessible.name: "Play on " + modelData.name + (modelData.note ? ", " + modelData.note : "")
                    onClicked: inUse.playOn(modelData.index, modelData.screen)
                    background: Rectangle { radius: 14; color: choice.hovered ? Theme.hover : Theme.panel
                                            border.color: choice.visualFocus ? Theme.accentSoft : Theme.panelBorder }
                    contentItem: RowLayout {
                        spacing: 12
                        Icon { Layout.leftMargin: 14; name: "tv"; size: 18 }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 1
                            Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: choice.modelData.name; color: Theme.text
                                   font.family: Theme.font; font.pixelSize: 14; font.weight: Font.Bold; elide: Text.ElideRight }
                            Text { textFormat: Text.PlainText; Layout.fillWidth: true; visible: text !== ""; text: choice.modelData.note
                                   color: Theme.textDim; font.family: Theme.font; font.pixelSize: 12; elide: Text.ElideRight }
                        }
                        Icon { Layout.rightMargin: 14; name: "play"; size: 16 }
                    }
                }
            }
        }
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            PillButton { objectName: "inUseTakeOver"; visible: inUse.canTakeOver; text: "Take over"; outlined: true; pillHeight: 40
                         onClicked: inUse.takeOver() }
            Item { Layout.fillWidth: true }
            PillButton { text: "Cancel"; outlined: true; pillHeight: 44; onClicked: inUse.leave() }
            PillButton { objectName: "inUseOther"; visible: !dialog.picking && inUse.others.length > 0; text: "Pick another screen"
                         primary: true; pillHeight: 44; onClicked: dialog.picking = true }
        }
    }
}
