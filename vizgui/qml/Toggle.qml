import QtQuick
import QtQuick.Controls.Basic
import "."

AbstractButton {
    id: toggle
    property string label: ""
    signal toggled(bool on)
    checkable: true
    implicitWidth: 46
    implicitHeight: 28
    Accessible.role: Accessible.CheckBox
    Accessible.name: label
    Accessible.checked: checked
    onClicked: toggled(checked)
    background: Rectangle {
        radius: 14
        color: toggle.checked ? Theme.accent : Qt.rgba(1, 1, 1, 0.18)
        border.color: toggle.visualFocus ? Theme.accentSoft : "transparent"
        border.width: 2
        Rectangle {
            width: 22; height: 22; radius: 11; color: "white"
            anchors.verticalCenter: parent.verticalCenter
            x: toggle.checked ? parent.width - width - 3 : 3
            Behavior on x { NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }
        }
    }
}
