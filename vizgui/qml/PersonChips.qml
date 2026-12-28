import QtQuick
import QtQuick.Controls.Basic
import "."

// The people as buttons to choose from, after one for all of them ("Anyone",
// "Everyone"). `chosen`: the ids that are on; none is that first one. Whoever
// uses it does the choosing: picked("") is the first button.
Flow {
    id: chips
    property string all: "Anyone"
    property string question: ""          // read out before each name
    property var chosen: []
    property bool none: false             // nothing is on yet
    signal picked(string who)
    spacing: 8
    Repeater {
        model: [{ id: "", name: chips.all }].concat(people.people)
        delegate: AbstractButton {
            id: chip
            required property var modelData
            readonly property bool on: !chips.none && (modelData.id === "" ? chips.chosen.length === 0
                                                                          : chips.chosen.indexOf(modelData.id) >= 0)
            implicitHeight: 36
            implicitWidth: row.implicitWidth + 24
            hoverEnabled: true
            checked: on
            opacity: enabled ? 1 : 0.5
            Accessible.role: Accessible.RadioButton
            Accessible.name: (chips.question ? chips.question + " " : "") + modelData.name
            onClicked: chips.picked(modelData.id)
            background: Rectangle {
                radius: 18
                color: chip.on ? Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, 0.22)
                     : chip.hovered ? Theme.hover : "transparent"
                border.width: chip.visualFocus ? 2 : 1
                border.color: chip.on || chip.visualFocus ? Theme.accentSoft : Theme.panelBorder
            }
            contentItem: Item {
                Row {
                    id: row
                    anchors.centerIn: parent
                    spacing: 8
                    PersonDot { visible: chip.modelData.id !== ""; anchors.verticalCenter: parent.verticalCenter; size: 22
                                color: chip.modelData.color || Theme.panel; initial: chip.modelData.initial || "" }
                    Text { textFormat: Text.PlainText; anchors.verticalCenter: parent.verticalCenter; text: chip.modelData.name
                           color: Theme.text; font.family: Theme.font; font.pixelSize: 13; font.weight: Font.DemiBold }
                }
            }
        }
    }
}
