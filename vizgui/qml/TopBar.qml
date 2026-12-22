import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

// Logo · tabs · search · Play on · settings.
Item {
    id: bar
    property string current: "home"
    signal navigate(string page)
    implicitHeight: 48

    RowLayout {
        anchors.fill: parent
        spacing: 12

        RowLayout {
            Layout.preferredWidth: 160
            spacing: 10
            Rectangle {
                width: 28; height: 28; radius: 8; color: Theme.accent
                Icon { anchors.centerIn: parent; name: "play"; size: 13; color: Theme.accentInk }
            }
            Text { text: "VizGui"; color: Theme.text; font.family: Theme.font; font.pixelSize: 18; font.weight: Font.ExtraBold }
        }
        Item { Layout.fillWidth: true }

        Glass {
            radius: 24
            implicitWidth: tabs.implicitWidth + 10
            implicitHeight: 46
            RowLayout {
                id: tabs
                anchors.centerIn: parent
                spacing: 2
                Repeater {
                    model: [["home", "Home"], ["shows", "Shows"], ["movies", "Movies"], ["files", "Files"]]
                    delegate: AbstractButton {
                        id: tab
                        required property var modelData
                        readonly property bool active: bar.current === modelData[0]
                        text: modelData[1]
                        implicitHeight: 38
                        implicitWidth: label.implicitWidth + 32
                        hoverEnabled: true
                        Accessible.role: Accessible.PageTab
                        Accessible.name: text
                        onClicked: bar.navigate(modelData[0])
                        background: Rectangle {
                            radius: 19
                            color: tab.active ? Theme.hover : tab.hovered ? Theme.subtle : "transparent"
                            border.color: tab.visualFocus ? Theme.accentSoft : "transparent"
                        }
                        contentItem: Text {
                            id: label
                            text: tab.text
                            color: tab.active ? Theme.text : Theme.textDim
                            font.family: Theme.font; font.pixelSize: 14; font.weight: Font.Bold
                            horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                        }
                    }
                }
            }
        }
        Item { Layout.fillWidth: true }

        IconButton { glyph: "search"; tip: "Search"; onClicked: bar.navigate("search") }

        AbstractButton {
            id: playOn
            implicitHeight: 44
            implicitWidth: playOnRow.implicitWidth + 32
            hoverEnabled: true
            Accessible.name: "Play on " + (playback.targetName || "no TV")
            onClicked: picker.open()
            background: Rectangle { radius: 22; color: playOn.hovered ? Theme.hover : Theme.panel; border.color: Theme.panelBorder }
            contentItem: RowLayout {
                id: playOnRow
                spacing: 8
                StatusDot { Layout.leftMargin: 16; tone: playback.connected ? "ok" : "error" }
                Text { text: playback.targetName || "Choose a TV"; color: Theme.text; font.family: Theme.font
                       font.pixelSize: 14; font.weight: Font.Bold; elide: Text.ElideRight
                       Layout.maximumWidth: 200 }
                Icon { Layout.rightMargin: 12; name: "chevronDown"; size: 16 }
            }
            Popup {
                id: picker
                y: playOn.height + 8
                x: playOn.width - width
                width: 320
                padding: 8
                background: Glass { strong: true; radius: 16 }
                contentItem: ColumnLayout {
                    spacing: 2
                    Text { Layout.margins: 10; text: "PLAY ON"; color: Theme.textDim; font.family: Theme.font
                           font.pixelSize: 12; font.weight: Font.Bold; font.letterSpacing: 1 }
                    Repeater {
                        model: playback.targets
                        delegate: AbstractButton {
                            id: choice
                            required property var modelData
                            required property int index
                            Layout.fillWidth: true
                            implicitHeight: 48
                            enabled: modelData.selectable
                            hoverEnabled: true
                            Accessible.name: modelData.name
                            onClicked: { playback.selectTarget(index); picker.close() }
                            background: Rectangle { radius: 10; color: choice.index === playback.targetIndex ? Theme.hover
                                                                   : choice.hovered ? Theme.subtle : "transparent" }
                            contentItem: RowLayout {
                                spacing: 12
                                Icon { Layout.leftMargin: 10; name: "tv"; size: 18 }
                                Text { Layout.fillWidth: true; text: choice.modelData.name; color: Theme.text
                                       font.family: Theme.font; font.pixelSize: 14; font.weight: Font.Bold; elide: Text.ElideRight }
                                Icon { Layout.rightMargin: 10; visible: choice.index === playback.targetIndex
                                       name: "check"; color: Theme.accentSoft; size: 16 }
                            }
                            opacity: enabled ? 1 : 0.5
                        }
                    }
                    Rectangle { Layout.fillWidth: true; Layout.topMargin: 4; height: 1; color: Theme.panelBorder }
                    RowLayout {
                        Layout.margins: 10
                        spacing: 8
                        Icon { name: "lock"; size: 14; color: playback.connected ? Theme.ok : Theme.error }
                        Text {
                            text: playback.mode === "connected"
                                  ? (playback.connected ? "VizGui server · encrypted" : "Server not reachable")
                                  : "Playing from this PC"
                            color: Theme.textDim; font.family: Theme.font; font.pixelSize: 12
                        }
                    }
                }
            }
        }

        IconButton {
            glyph: "settings"
            tip: "Settings"
            iconColor: Theme.text
            onClicked: bar.navigate("settings")
        }
    }
}
