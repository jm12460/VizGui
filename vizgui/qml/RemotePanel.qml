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
    objectName: "remotePanel"
    property bool hasKeys: false          // the arrow keys control the TV now (Main.qml says)
    border.color: hasKeys ? Theme.accentSoft : Theme.panelBorder
    Accessible.name: "TV remote"
    TapHandler { onTapped: panel.forceActiveFocus() }

    // Arrow keys, Enter and Backspace drive the TV once the panel was clicked.
    Keys.onPressed: event => {
        const at = panel.Window.activeFocusItem
        if (at && at !== panel && at.visualFocus) {       // the Tab key went to one of its buttons
            if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) { at.click(); event.accepted = true }
            return
        }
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
        Layout.preferredWidth: 1          // equal shares of the row
        implicitHeight: 54
        enabled: playback.tvKeys
        hoverEnabled: true
        Accessible.name: text
        onClicked: playback.sendKey(key)
        background: Rectangle { radius: 16; color: tile.hovered ? Theme.hover : Theme.subtle }
        contentItem: ColumnLayout {
            spacing: 3
            Icon { Layout.alignment: Qt.AlignHCenter; name: tile.glyph; size: 18 }
            Text { textFormat: Text.PlainText; Layout.alignment: Qt.AlignHCenter; text: tile.text; color: Theme.text
                   font.family: Theme.font; font.pixelSize: 13; font.weight: Font.DemiBold }
        }
        opacity: enabled ? 1 : 0.5
    }

    component RockerHalf: AbstractButton {
        id: half
        property string glyph
        property string key
        Layout.fillWidth: true
        Layout.fillHeight: true
        enabled: playback.volumeKeys
        hoverEnabled: true
        onClicked: playback.sendKey(key)
        background: Rectangle { radius: 16; color: half.hovered ? Theme.hover : "transparent" }
        contentItem: Item { Icon { anchors.centerIn: parent; name: half.glyph; size: 18 } }
    }

    // Volume − / + joined into one rocker, split by a hairline.
    component Rocker: Rectangle {
        id: rocker
        property bool vertical: false
        Layout.fillWidth: true
        Layout.fillHeight: true
        Layout.preferredWidth: 1
        implicitHeight: 54
        radius: 16
        color: Theme.subtle
        opacity: playback.volumeKeys ? 1 : 0.5
        GridLayout {
            anchors.fill: parent
            columns: rocker.vertical ? 1 : 3
            rowSpacing: 0; columnSpacing: 0
            RockerHalf { glyph: rocker.vertical ? "plus" : "minus"; key: rocker.vertical ? "volup" : "voldown"
                   Accessible.name: rocker.vertical ? "Volume up" : "Volume down" }
            Item {
                Layout.preferredWidth: rocker.vertical ? -1 : volText.implicitWidth + 8
                Layout.preferredHeight: rocker.vertical ? 18 : -1
                Layout.fillWidth: rocker.vertical
                // Says what the rocker does: "VOL" between + and −, or "Volume".
                Text { textFormat: Text.PlainText; id: volText; anchors.centerIn: parent
                       text: rocker.vertical ? "VOL" : "Volume"; color: Theme.textDim
                       font.family: Theme.font; font.pixelSize: rocker.vertical ? 11 : 12
                       font.weight: Font.Bold; font.letterSpacing: rocker.vertical ? 1 : 0 }
            }
            RockerHalf { glyph: rocker.vertical ? "minus" : "plus"; key: rocker.vertical ? "voldown" : "volup"
                   Accessible.name: rocker.vertical ? "Volume down" : "Volume up" }
        }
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
                Text { textFormat: Text.PlainText; text: "Remote"; color: Theme.text; font.family: Theme.font; font.pixelSize: 16; font.weight: Font.ExtraBold }
                Text { textFormat: Text.PlainText;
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
                opacity: enabled ? 1 : 0.5
                hoverEnabled: true
                Accessible.name: "OK"
                onClicked: playback.sendKey("ok")
                background: Rectangle { radius: 35; color: ok.hovered ? "#e9ecf2" : "white" }
                contentItem: Text { textFormat: Text.PlainText; text: "OK"; color: Theme.ground; font.family: Theme.font; font.pixelSize: 16
                                    font.weight: Font.ExtraBold; horizontalAlignment: Text.AlignHCenter
                                    verticalAlignment: Text.AlignVCenter }
            }
        }

        // Open: an even grid with a tall volume rocker, like a TV remote.
        GridLayout {
            visible: panel.open
            Layout.fillWidth: true
            columns: 3
            columnSpacing: 8
            rowSpacing: 8
            Tile { text: "Back"; glyph: "undo"; key: "back" }
            Tile { text: "Home"; glyph: "home"; key: "home" }
            Tile { text: "Menu"; glyph: "menu"; key: "menu" }
            Rocker { vertical: true; Layout.rowSpan: 2 }
            Tile { text: "Input"; glyph: "input"; key: "input" }
            Tile { text: "Exit"; glyph: "exit"; key: "exit" }
            Tile { text: "Mute"; glyph: "mute"; key: "mute"; enabled: playback.volumeKeys }
            Tile { text: "Info"; glyph: "info"; key: "info" }
        }

        // Collapsed: just volume, as a side-by-side rocker, and Mute.
        // Volume works through a Cast receiver too, without TV pairing.
        RowLayout {
            visible: !panel.open
            Layout.fillWidth: true
            spacing: 8
            Rocker { Layout.preferredWidth: 2 }
            Tile { text: "Mute"; glyph: "mute"; key: "mute"; enabled: playback.volumeKeys }
        }

        Text { textFormat: Text.PlainText;
            visible: panel.open
            Layout.fillWidth: true
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.WordWrap
            text: panel.hasKeys ? "The arrow keys, Enter and Backspace control the TV now. Esc to stop"
                                : "Click here, and the arrow keys, Enter and Backspace control the TV"
            color: Theme.textDim; font.family: Theme.font; font.pixelSize: 12
        }
    }
}
