import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

// The TV remote: always on screen, collapses to power and volume.
Glass {
    id: panel
    property bool open: true
    strong: true
    radius: 28
    implicitWidth: 300
    implicitHeight: column.implicitHeight + 40
    focus: true
    Accessible.name: "TV remote"

    // Arrow keys, Enter and Backspace drive the TV while the panel has focus.
    Keys.onPressed: event => {
        const map = { [Qt.Key_Up]: "up", [Qt.Key_Down]: "down", [Qt.Key_Left]: "left",
                      [Qt.Key_Right]: "right", [Qt.Key_Return]: "ok", [Qt.Key_Enter]: "ok",
                      [Qt.Key_Backspace]: "back" }
        if (map[event.key] && playback.tvKeys) { playback.sendKey(map[event.key]); event.accepted = true }
    }

    component Key: IconButton {
        property string key
        flat: true
        size: 52
        iconSize: 24
        enabled: playback.tvKeys
        onClicked: playback.sendKey(key)
    }
    component Tile: AbstractButton {
        id: tile
        property string glyph
        property string key
        Layout.fillWidth: true
        implicitHeight: 54
        enabled: playback.tvKeys
        hoverEnabled: true
        Accessible.name: text
        onClicked: playback.sendKey(key)
        background: Rectangle { radius: 16; color: tile.hovered ? Theme.hover : Theme.subtle }
        contentItem: ColumnLayout {
            spacing: 3
            Icon { Layout.alignment: Qt.AlignHCenter; name: tile.glyph; size: 18 }
            Text { Layout.alignment: Qt.AlignHCenter; text: tile.text; color: Theme.text
                   font.family: Theme.font; font.pixelSize: 13; font.weight: Font.DemiBold }
        }
        opacity: enabled ? 1 : 0.5
    }

    ColumnLayout {
        id: column
        anchors.fill: parent
        anchors.margins: 20
        spacing: 18

        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 0
                Text { text: "Remote"; color: Theme.text; font.family: Theme.font; font.pixelSize: 16; font.weight: Font.ExtraBold }
                Text {
                    Layout.fillWidth: true
                    text: playback.tvText || (playback.tvKeys ? playback.targetName : "No TV paired for remote keys")
                    color: Theme.textDim; font.family: Theme.font; font.pixelSize: 12; elide: Text.ElideRight
                }
            }
            IconButton { glyph: "power"; tip: "TV power"; iconColor: Theme.accentSoft; enabled: playback.tvKeys
                         onClicked: playback.sendKey("power") }
            IconButton { glyph: panel.open ? "chevronUp" : "chevronDown"; flat: true
                         tip: panel.open ? "Collapse remote" : "Expand remote"
                         onClicked: panel.open = !panel.open }
        }

        Rectangle {
            visible: panel.open
            Layout.alignment: Qt.AlignHCenter
            width: 208; height: 208; radius: 104
            color: Theme.subtle
            border.color: Qt.rgba(1, 1, 1, 0.08)
            Key { key: "up"; glyph: "chevronUp"; tip: "Up"; anchors.horizontalCenter: parent.horizontalCenter; y: 10 }
            Key { key: "down"; glyph: "chevronDown"; tip: "Down"; anchors.horizontalCenter: parent.horizontalCenter; y: parent.height - height - 10 }
            Key { key: "left"; glyph: "chevronLeft"; tip: "Left"; anchors.verticalCenter: parent.verticalCenter; x: 10 }
            Key { key: "right"; glyph: "chevronRight"; tip: "Right"; anchors.verticalCenter: parent.verticalCenter; x: parent.width - width - 10 }
            AbstractButton {
                id: ok
                anchors.centerIn: parent
                width: 70; height: 70
                enabled: playback.tvKeys
                hoverEnabled: true
                Accessible.name: "OK"
                onClicked: playback.sendKey("ok")
                background: Rectangle { radius: 35; color: ok.hovered ? "#e9ecf2" : "white" }
                contentItem: Text { text: "OK"; color: Theme.ground; font.family: Theme.font; font.pixelSize: 16
                                    font.weight: Font.ExtraBold; horizontalAlignment: Text.AlignHCenter
                                    verticalAlignment: Text.AlignVCenter }
            }
        }

        RowLayout {
            visible: panel.open
            Layout.fillWidth: true
            spacing: 8
            Tile { text: "Back"; glyph: "undo"; key: "back" }
            Tile { text: "Home"; glyph: "home"; key: "home" }
            Tile { text: "Menu"; glyph: "menu"; key: "menu" }
        }
        RowLayout {
            visible: panel.open
            Layout.fillWidth: true
            spacing: 8
            Tile { text: "Input"; glyph: "input"; key: "input" }
            Tile { text: "Exit"; glyph: "exit"; key: "exit" }
            Tile { text: "Info"; glyph: "info"; key: "info" }
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            IconButton { glyph: "minus"; tip: "Volume down"; enabled: playback.volumeKeys; onClicked: playback.sendKey("voldown") }
            Text {
                Layout.fillWidth: true
                horizontalAlignment: Text.AlignHCenter
                text: "Volume"
                color: Theme.textDim; font.family: Theme.font; font.pixelSize: 12
            }
            IconButton { glyph: "mute"; tip: "Mute"; flat: true; enabled: playback.volumeKeys; onClicked: playback.sendKey("mute") }
            IconButton { glyph: "plus"; tip: "Volume up"; enabled: playback.volumeKeys; onClicked: playback.sendKey("volup") }
        }

        Text {
            visible: panel.open
            Layout.fillWidth: true
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.WordWrap
            text: "Arrow keys, Enter and Backspace work here too"
            color: Theme.textDim; font.family: Theme.font; font.pixelSize: 12
        }
    }
}
