import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

// Logo · tabs · search · Play on · settings.
Item {
    id: bar
    property string current: "home"
    // Below this width the source menu shows only its icon and the TV name
    // gets shorter, so everything fits down to the narrow layout.
    readonly property bool compact: width < 1180
    // Close to the smallest window: without the name, and everything nearer.
    readonly property bool tight: width < 940
    // The smallest, with a source menu or people as well: the TV's name only as its tip.
    readonly property bool tiny: width < 760 && (sourceButton.visible || whoButton.visible)
    signal navigate(string page)
    function chooseScreen() { picker.open(); screens.start() }       // with the keyboard
    implicitHeight: 48

    RowLayout {
        anchors.fill: parent
        spacing: bar.tight ? 8 : 12

        RowLayout {
            spacing: 10
            Rectangle {
                width: 28; height: 28; radius: 8; color: Theme.accent
                Icon { anchors.centerIn: parent; name: "play"; size: 13; color: Theme.accentInk }
            }
            Text { textFormat: Text.PlainText; visible: !bar.tight; text: "VizGui"; color: Theme.text; font.family: Theme.font; font.pixelSize: 18; font.weight: Font.ExtraBold }
        }

        // Which media source Home, Shows and Movies show (the classic
        // Library's source menu). With one source it just names it.
        AbstractButton {
            id: sourceButton
            objectName: "sourceMenu"
            readonly property bool several: library.sources.length > 1
            visible: library.sources.length > 0 && (several || !bar.compact)      // (no room for one's name)
            Layout.leftMargin: 6
            implicitHeight: 40
            // Fixed, so the tabs don't shift when the source name changes.
            Layout.preferredWidth: bar.compact ? 66 : 176
            enabled: several
            hoverEnabled: true
            ToolTip.visible: bar.compact && hovered
            ToolTip.text: "Showing: " + library.sourceLabel
            ToolTip.delay: 400
            Accessible.role: Accessible.ComboBox
            Accessible.name: "Media source: " + library.sourceLabel
            onClicked: sourcePicker.open()
            background: Rectangle { radius: 20; color: sourceButton.hovered ? Theme.hover : Theme.panel
                                    border.color: sourceButton.visualFocus ? Theme.accentSoft : Theme.panelBorder }
            contentItem: RowLayout {
                id: sourceRow
                spacing: 8
                Icon { Layout.leftMargin: 14; name: library.sourceFilter < 0 && sourceButton.several ? "layers" : "folder"; size: 15; color: Theme.textDim }
                Text { textFormat: Text.PlainText; visible: !bar.compact; text: library.sourceLabel; color: Theme.text; font.family: Theme.font
                       font.pixelSize: 13; font.weight: Font.Bold; elide: Text.ElideRight
                       Layout.fillWidth: true; Layout.rightMargin: sourceButton.several ? 0 : 14 }
                Icon { Layout.rightMargin: 12; visible: sourceButton.several; name: "chevronDown"; size: 14 }
            }
            Popup {
                id: sourcePicker
                focus: true
                y: sourceButton.height + 8
                width: 260
                padding: 8
                background: Glass { menu: true; radius: 16 }
                contentItem: ColumnLayout {
                    spacing: 2
                    Text { textFormat: Text.PlainText; Layout.margins: 10; text: "SHOW MEDIA FROM"; color: Theme.textDim; font.family: Theme.font
                           font.pixelSize: 12; font.weight: Font.Bold; font.letterSpacing: 1 }
                    Repeater {
                        model: [{ index: -1, name: "All sources" }].concat(library.sources)
                        delegate: AbstractButton {
                            id: sourceChoice
                            required property var modelData
                            readonly property bool active: modelData.index === library.sourceFilter
                            Layout.fillWidth: true
                            implicitHeight: 44
                            hoverEnabled: true
                            Accessible.name: modelData.name
                            onClicked: { library.sourceFilter = modelData.index; sourcePicker.close() }
                            background: Rectangle { radius: 10; color: sourceChoice.active ? Theme.hover
                                                                   : sourceChoice.hovered ? Theme.subtle : "transparent" }
                            contentItem: RowLayout {
                                spacing: 12
                                Icon { Layout.leftMargin: 10; name: sourceChoice.modelData.index < 0 ? "layers" : "folder"; size: 16 }
                                Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: sourceChoice.modelData.name; color: Theme.text
                                       font.family: Theme.font; font.pixelSize: 14; font.weight: Font.Bold; elide: Text.ElideRight }
                                Icon { Layout.rightMargin: 10; visible: sourceChoice.active; name: "check"
                                       color: Theme.accentSoft; size: 16 }
                            }
                        }
                    }
                }
            }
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
                        implicitWidth: label.implicitWidth + (bar.tiny ? 14 : bar.tight ? 20 : 32)
                        hoverEnabled: true
                        Accessible.role: Accessible.PageTab
                        Accessible.name: text
                        onClicked: bar.navigate(modelData[0])
                        background: Rectangle {
                            radius: 19
                            color: tab.active ? Theme.hover : tab.hovered ? Theme.subtle : "transparent"
                            border.color: tab.visualFocus ? Theme.accentSoft : "transparent"
                        }
                        contentItem: Text { textFormat: Text.PlainText;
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
            ToolTip.visible: bar.tiny && hovered && !picker.opened
            ToolTip.text: "Play on: " + (playback.targetName || "Choose a TV")
            ToolTip.delay: 400
            Accessible.name: "Play on " + (playback.targetName || "no TV")
            onClicked: { const byKey = visualFocus; picker.open(); if (byKey) screens.start() }
            background: Rectangle { radius: 22; color: playOn.hovered ? Theme.hover : Theme.panel; border.color: Theme.panelBorder }
            contentItem: RowLayout {
                id: playOnRow
                spacing: 8
                StatusDot { Layout.leftMargin: 16; tone: playback.connected ? "ok" : "error" }
                Icon { visible: bar.tiny; name: "tv"; size: 16 }
                Text { textFormat: Text.PlainText; visible: !bar.tiny; text: playback.targetName || "Choose a TV"; color: Theme.text; font.family: Theme.font
                       font.pixelSize: 14; font.weight: Font.Bold; elide: Text.ElideRight
                       Layout.maximumWidth: bar.tight ? 90 : bar.compact ? 130 : 200 }
                Icon { Layout.rightMargin: 12; name: "chevronDown"; size: 16 }
            }
            Popup {
                id: picker
                focus: true
                y: playOn.height + 8
                x: playOn.width - width
                width: 320
                padding: 8
                background: Glass { menu: true; radius: 16 }
                contentItem: MenuColumn {
                    id: screens
                    picked: playback.targetIndex
                    spacing: 2
                    Text { textFormat: Text.PlainText; Layout.margins: 10; text: "PLAY ON"; color: Theme.textDim; font.family: Theme.font
                           font.pixelSize: 12; font.weight: Font.Bold; font.letterSpacing: 1 }
                    Repeater {
                        model: playback.targets
                        delegate: AbstractButton {
                            id: choice
                            required property var modelData
                            required property int index
                            Layout.fillWidth: true
                            implicitHeight: 48
                            visible: !modelData.hidden
                            enabled: modelData.selectable
                            hoverEnabled: true
                            Accessible.name: modelData.name + (below ? ", " + below : "")
                            readonly property string below: modelData.note || modelData.watching
                            onClicked: { picker.close(); playback.selectTarget(index) }   // (that may replace this row)
                            background: Rectangle { radius: 10; color: choice.index === playback.targetIndex ? Theme.hover
                                                                   : choice.hovered ? Theme.subtle : "transparent"
                                                    border.color: choice.visualFocus ? Theme.accentSoft : "transparent" }
                            contentItem: RowLayout {
                                spacing: 12
                                Icon { Layout.leftMargin: 10; name: "tv"; size: 18 }
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 1
                                    Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: choice.modelData.name; color: Theme.text
                                           font.family: Theme.font; font.pixelSize: 14; font.weight: Font.Bold; elide: Text.ElideRight }
                                    Text { textFormat: Text.PlainText; Layout.fillWidth: true; visible: text !== ""; text: choice.below
                                           color: Theme.textDim; font.family: Theme.font; font.pixelSize: 12; elide: Text.ElideRight }
                                }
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
                        Text { textFormat: Text.PlainText;
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            text: playback.mode === "connected"
                                  ? (playback.connected ? "VizGui server · encrypted" : "Server not reachable")
                                  : playback.tvsAt ? "Playing from this PC. The TVs belong to " + playback.tvsAt + "."
                                  : "Playing from this PC"
                            color: Theme.textDim; font.family: Theme.font; font.pixelSize: 12
                        }
                    }
                }
            }
        }

        // Who's watching on this computer; not there while it's only one person,
        // or when it was paired for someone.
        AbstractButton {
            id: whoButton
            objectName: "whoButton"
            visible: people.several && !people.asking && !people.locked
            implicitWidth: 44; implicitHeight: 44
            hoverEnabled: true
            ToolTip.visible: hovered && !whoPicker.opened
            ToolTip.text: "Watching: " + (people.current.name || "")
            ToolTip.delay: 400
            Accessible.role: Accessible.ComboBox
            Accessible.name: "Watching: " + (people.current.name || "")
            onClicked: whoPicker.open()
            background: Rectangle { radius: 22; color: whoButton.hovered ? Theme.hover : "transparent"
                                    border.color: whoButton.visualFocus ? Theme.accentSoft : "transparent" }
            contentItem: Item { PersonDot { anchors.centerIn: parent; size: 34; color: people.current.color || Theme.panel
                                            initial: people.current.initial || "" } }
            Popup {
                id: whoPicker
                focus: true
                y: whoButton.height + 8
                x: whoButton.width - width
                width: 260
                padding: 8
                background: Glass { menu: true; radius: 16 }
                contentItem: ColumnLayout {
                    spacing: 2
                    Text { textFormat: Text.PlainText; Layout.margins: 10; text: "WHO'S WATCHING"; color: Theme.textDim; font.family: Theme.font
                           font.pixelSize: 12; font.weight: Font.Bold; font.letterSpacing: 1 }
                    Repeater {
                        model: people.people
                        delegate: AbstractButton {
                            id: person
                            required property var modelData
                            Layout.fillWidth: true
                            implicitHeight: 48
                            hoverEnabled: true
                            Accessible.name: modelData.name
                            onClicked: { whoPicker.close(); if (!modelData.mine) people.pick(modelData.id) }
                            background: Rectangle { radius: 10; color: person.modelData.mine ? Theme.hover
                                                                   : person.hovered || person.visualFocus ? Theme.subtle : "transparent" }
                            contentItem: RowLayout {
                                spacing: 12
                                PersonDot { Layout.leftMargin: 10; size: 28; color: person.modelData.color; initial: person.modelData.initial }
                                Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: person.modelData.name; color: Theme.text
                                       font.family: Theme.font; font.pixelSize: 14; font.weight: Font.Bold; elide: Text.ElideRight }
                                Icon { Layout.rightMargin: 10; visible: person.modelData.mine; name: "check"
                                       color: Theme.accentSoft; size: 16 }
                            }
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
