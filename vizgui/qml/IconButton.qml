import QtQuick
import QtQuick.Controls.Basic
import "."

// Round icon-only button. `accent` makes it the orange primary button.
AbstractButton {
    id: control
    property string glyph: ""
    property real size: 44
    property real iconSize: size * 0.42
    property bool accent: false
    property bool flat: false
    property color iconColor: accent ? Theme.accentInk : Theme.text
    property string tip: ""

    implicitWidth: size
    implicitHeight: size
    focusPolicy: Qt.StrongFocus
    hoverEnabled: true
    Accessible.role: Accessible.Button
    Accessible.name: tip
    ToolTip.visible: hovered && tip !== "" && !accent
    ToolTip.text: tip
    ToolTip.delay: 700

    background: Rectangle {
        radius: width / 2
        color: control.accent ? (control.down ? Qt.darker(Theme.accent, 1.1) : Theme.accent)
             : control.hovered || control.down ? Theme.hover
             : control.flat ? "transparent" : Theme.subtle
        border.color: control.visualFocus ? Theme.accentSoft : "transparent"
        border.width: 2
        Behavior on color { ColorAnimation { duration: 120 } }
    }
    contentItem: Item {
        Icon {
            anchors.centerIn: parent
            name: control.glyph
            size: control.iconSize
            color: control.enabled ? control.iconColor : Theme.textFaint
        }
    }
    opacity: enabled ? 1 : 0.5
}
