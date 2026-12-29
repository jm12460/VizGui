import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

// Text button with an optional leading icon, and one after the text (a
// chevron: it opens a choice). `primary` is the white one.
AbstractButton {
    id: control
    property string glyph: ""
    property string after: ""
    property bool primary: false
    property bool outlined: false
    property real pillHeight: 48
    property color fg: primary ? Theme.ground : Theme.text

    implicitHeight: pillHeight
    implicitWidth: row.implicitWidth + (glyph ? 36 : 44)
    focusPolicy: Qt.StrongFocus
    hoverEnabled: true
    Accessible.role: Accessible.Button
    Accessible.name: text

    background: Rectangle {
        radius: height / 2
        color: control.primary ? (control.hovered ? "#e9ecf2" : "#ffffff")
             : control.hovered || control.down ? Theme.hover
             : control.outlined ? "transparent" : Theme.panel
        border.color: control.visualFocus ? Theme.accentSoft
                    : control.primary ? "transparent" : Theme.panelBorder
        border.width: control.visualFocus ? 2 : 1
        Behavior on color { ColorAnimation { duration: 120 } }
    }
    contentItem: Item {
        RowLayout {
            id: row
            anchors.centerIn: parent
            width: Math.min(implicitWidth, control.width - 36)     // too narrow for the text: "…"
            spacing: 8
            Icon { visible: control.glyph !== ""; name: control.glyph; size: 18; color: control.fg }
            Text { textFormat: Text.PlainText;
                Layout.fillWidth: true
                text: control.text
                elide: Text.ElideRight
                color: control.fg
                font.family: Theme.font
                font.pixelSize: control.pillHeight >= 48 ? 15 : 13
                font.weight: control.primary ? Font.ExtraBold : Font.Bold
            }
            Icon { visible: control.after !== ""; name: control.after; size: 16; color: control.fg }
        }
    }
}
