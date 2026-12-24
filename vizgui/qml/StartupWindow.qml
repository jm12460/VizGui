import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

// Asked at start when a VizGui server is running: connect to it, or run
// standalone beside it. Answered through `startup` (qmlbridge/startup.py).
AppWindow {
    id: win
    title: "VizGui"
    flags: Qt.Window                    // its own taskbar entry: there's no main window yet
    visible: true
    // A fixed size: tiling window managers (Hyprland, Sway) float it at this
    // size instead of tiling it into a column. Tiled, it opened stretched and
    // showed its first, smaller frame with black around it until the next
    // frame at the new size reached the screen. (Bound to the content, not to
    // height itself, which would clamp it to its first, empty size.)
    readonly property int fixedHeight: Math.ceil(card.implicitHeight) + 64
    width: 560
    height: fixedHeight
    minimumWidth: 560; maximumWidth: 560
    minimumHeight: fixedHeight; maximumHeight: fixedHeight

    component Choice: AbstractButton {
        id: choice
        property string glyph
        property string detail
        property bool recommended: false
        Layout.fillWidth: true
        implicitHeight: row.implicitHeight + 32
        hoverEnabled: true
        Accessible.name: text
        Accessible.description: detail
        background: Rectangle {
            radius: 18
            color: choice.hovered ? Theme.hover : Theme.panel
            border.color: choice.visualFocus ? Theme.accentSoft
                        : choice.recommended ? Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, 0.45)
                        : Theme.panelBorder
        }
        contentItem: RowLayout {
            id: row
            spacing: 16
            Rectangle {
                Layout.leftMargin: 18
                width: 44; height: 44; radius: 14
                color: choice.recommended ? Theme.accent : Theme.subtle
                Icon { anchors.centerIn: parent; name: choice.glyph; size: 20
                       color: choice.recommended ? Theme.accentInk : Theme.text }
            }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 3
                Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: choice.text; color: Theme.text; wrapMode: Text.WordWrap
                       font.family: Theme.font; font.pixelSize: 16; font.weight: Font.ExtraBold }
                Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: choice.detail; color: Theme.textDim; wrapMode: Text.WordWrap
                       font.family: Theme.font; font.pixelSize: 13 }
            }
            Icon { Layout.rightMargin: 18; name: "chevronRight"; size: 18; color: Theme.textDim }
        }
    }

    Rectangle {
        anchors.fill: parent
        gradient: Gradient {
            GradientStop { position: 0; color: Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, 0.14) }
            GradientStop { position: 0.55; color: Theme.ground }
        }
    }

    ColumnLayout {
        id: card
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        anchors.margins: 32
        spacing: 16

        RowLayout {
            spacing: 10
            Rectangle {
                width: 28; height: 28; radius: 8; color: Theme.accent
                Icon { anchors.centerIn: parent; name: "play"; size: 13; color: Theme.accentInk }
            }
            Text { textFormat: Text.PlainText; text: "VizGui"; color: Theme.text; font.family: Theme.font; font.pixelSize: 18; font.weight: Font.ExtraBold }
        }
        Text { textFormat: Text.PlainText;
            Layout.fillWidth: true
            Layout.topMargin: 8
            wrapMode: Text.WordWrap
            text: "A VizGui server is running"
            color: Theme.text; font.family: Theme.font; font.pixelSize: 26; font.weight: Font.ExtraBold
        }
        Text { textFormat: Text.PlainText;
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            text: startup.where
            color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 14
        }

        Choice {
            Layout.topMargin: 6
            text: "Connect to the server"
            detail: "Control what it plays on the TV, with its library, TVs and phone remote."
            glyph: "remote"
            recommended: true
            focus: true
            onClicked: startup.choose("connect", remember.checked)
        }
        Choice {
            text: "Run standalone"
            detail: "Play on this PC only, in VLC. The server keeps the TVs: to cast, connect to it instead."
            glyph: "monitor"
            onClicked: startup.choose("standalone", remember.checked)
        }

        RowLayout {
            Layout.fillWidth: true
            Layout.topMargin: 4
            spacing: 12
            Toggle { id: remember; label: "Remember my choice" }
            Text { textFormat: Text.PlainText;
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                text: "Remember my choice. Change it in Settings → Server and phone."
                color: Theme.textDim; font.family: Theme.font; font.pixelSize: 13
                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: remember.toggle() }
            }
            PillButton { text: "Quit"; outlined: true; pillHeight: 40; onClicked: startup.choose("quit", false) }
        }
    }
}
