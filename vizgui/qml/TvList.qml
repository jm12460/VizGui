import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

// Your TVs (choose, pair the remote keys, rename, remove) and a scan for
// new ones. Used by Settings and by first-run setup.
ColumnLayout {
    id: list
    property bool compact: false          // first-run: no "Play here", no rename/remove
    spacing: 12

    component Field: TextField {
        color: Theme.text
        placeholderTextColor: Theme.textDim
        font.family: Theme.font; font.pixelSize: 15
        leftPadding: 14
        implicitHeight: 40
        background: Rectangle { radius: 12; color: Theme.subtle
                                border.color: parent.activeFocus ? Theme.accentSoft : Theme.panelBorder }
    }

    component Badge: Rectangle {
        implicitWidth: badgeRow.implicitWidth + 18; implicitHeight: 24; radius: 12
        color: Theme.accent
        Accessible.name: "Playing here"
        RowLayout {
            id: badgeRow
            anchors.centerIn: parent
            spacing: 5
            Icon { name: "check"; size: 13; color: Theme.accentInk }
            Text { textFormat: Text.PlainText; text: "Playing here"; color: Theme.accentInk; font.family: Theme.font
                   font.pixelSize: 12; font.weight: Font.ExtraBold }
        }
    }

    // Beside a server's TVs: this computer's own VLC, which isn't one of them.
    Rectangle {
        id: own
        objectName: "ownVlc"
        readonly property int at: playback.targets.findIndex(t => t.here)
        readonly property bool playing: at >= 0 && at === playback.targetIndex
        visible: at >= 0 && !list.compact
        Layout.fillWidth: true
        implicitHeight: ownRow.implicitHeight + 16
        radius: 14
        color: playing ? Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, 0.10) : "transparent"
        border.color: playing ? Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, 0.35) : "transparent"
        RowLayout {
            id: ownRow
            anchors.left: parent.left; anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            anchors.leftMargin: 12; anchors.rightMargin: 8
            spacing: 10
            StatusDot { tone: own.playing ? "ok" : "idle" }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 2
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    Text { textFormat: Text.PlainText; text: (playback.targets[own.at] || {}).name || ""; color: Theme.text
                           font.family: Theme.font; font.pixelSize: 15; font.weight: Font.Bold }
                    Badge { visible: own.playing }
                }
                Text { textFormat: Text.PlainText; Layout.fillWidth: true; wrapMode: Text.WordWrap
                       text: "Opens VLC on this computer. Only this computer can play to it."
                       color: Theme.textDim; font.family: Theme.font; font.pixelSize: 12 }
            }
            PillButton { visible: !own.playing; text: "Play here"; pillHeight: 38; onClicked: playback.selectTarget(own.at)
                         Accessible.name: "Play here: " + ((playback.targets[own.at] || {}).name || "") }
        }
    }
    Rectangle { visible: own.visible; Layout.fillWidth: true; height: 1; color: Qt.rgba(1, 1, 1, 0.06) }

    Repeater {
        model: setup.targets
        delegate: ColumnLayout {
            id: tv
            required property var modelData
            required property int index
            property bool renaming: false
            property bool confirmRemove: false
            readonly property bool playing: index === playback.targetIndex
            visible: !modelData.hidden
            Layout.fillWidth: true
            spacing: 10

            // The device VizGui plays to now: a tinted row and a badge, not
            // only the green dot.
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: mainRow.implicitHeight + 16
                radius: 14
                color: tv.playing ? Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, 0.10) : "transparent"
                border.color: tv.playing ? Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, 0.35) : "transparent"
                RowLayout {
                    id: mainRow
                    anchors.left: parent.left; anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    anchors.leftMargin: 12; anchors.rightMargin: 8
                    spacing: 10
                    StatusDot { tone: tv.playing ? "ok" : "idle" }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        RowLayout {
                            visible: !tv.renaming
                            Layout.fillWidth: true
                            spacing: 10
                            // Its own width, cut short only when the row is too narrow.
                            Text { textFormat: Text.PlainText; text: tv.modelData.name; Layout.fillWidth: true; Layout.maximumWidth: Math.ceil(implicitWidth) + 1
                                   elide: Text.ElideRight
                                   color: Theme.text; font.family: Theme.font; font.pixelSize: 15; font.weight: Font.Bold }
                            Badge { visible: tv.playing }
                        }
                        Field {
                            id: nameField
                            visible: tv.renaming
                            Layout.fillWidth: true
                            text: tv.modelData.name
                            Accessible.name: "New name for " + tv.modelData.name
                            onAccepted: { setup.rename(tv.index, text); tv.renaming = false }
                            Keys.onEscapePressed: tv.renaming = false
                        }
                        Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: tv.modelData.detail
                               elide: Text.ElideRight; color: Theme.textDim; font.family: Theme.mono; font.pixelSize: 12 }
                        Text { textFormat: Text.PlainText; Layout.fillWidth: true; wrapMode: Text.WordWrap; visible: text !== ""
                               text: (playback.targets[tv.index] || {}).note || ""
                               color: Theme.textDim; font.family: Theme.font; font.pixelSize: 12 }
                    }
                    PillButton {
                        visible: !list.compact && !tv.playing && !tv.renaming
                        enabled: (playback.targets[tv.index] || {}).selectable !== false
                        text: "Play here"; pillHeight: 38; onClicked: playback.selectTarget(tv.index)
                        Accessible.name: "Play here: " + tv.modelData.name
                                         + ((playback.targets[tv.index] || {}).note ? ", " + playback.targets[tv.index].note : "")
                    }
                    PillButton {
                        visible: tv.modelData.canPair && !tv.modelData.paired && !tv.renaming && !setup.readOnly
                        text: "Pair remote"; pillHeight: 38; enabled: !setup.busy && !flow.active
                        onClicked: setup.pairRemote(tv.index)
                    }
                    PillButton {
                        visible: !list.compact && tv.modelData.paired && !tv.renaming && !setup.readOnly
                        text: "Unpair"; outlined: true; pillHeight: 38; enabled: !setup.busy
                        onClicked: setup.forgetRemote(tv.index)
                    }
                    PillButton {
                        visible: !list.compact && !tv.renaming && !tv.confirmRemove && !setup.readOnly
                        text: "Rename"; outlined: true; pillHeight: 38; enabled: !setup.busy
                        onClicked: { tv.renaming = true; nameField.forceActiveFocus(); nameField.selectAll() }
                    }
                    PillButton {
                        visible: tv.renaming
                        text: "Save"; primary: true; pillHeight: 38
                        onClicked: { setup.rename(tv.index, nameField.text); tv.renaming = false }
                    }
                    PillButton {
                        visible: !list.compact && !tv.renaming && !setup.readOnly
                        text: tv.confirmRemove ? "Remove " + tv.modelData.name + "?" : "Remove"
                        outlined: !tv.confirmRemove; pillHeight: 38; enabled: !setup.busy
                        onClicked: tv.confirmRemove ? setup.remove(tv.index) : (tv.confirmRemove = true)
                    }
                    IconButton {
                        visible: tv.confirmRemove || tv.renaming
                        glyph: "close"; tip: "Cancel"; flat: true; size: 38
                        onClicked: { tv.confirmRemove = false; tv.renaming = false }
                    }
                }            }

            RowLayout {
                visible: !list.compact && people.several && !setup.readOnly
                Layout.fillWidth: true
                Layout.leftMargin: 12
                spacing: 12
                Text { textFormat: Text.PlainText; text: "Who can use it"; color: Theme.textDim; font.family: Theme.font; font.pixelSize: 13 }
                PersonChips { Layout.fillWidth: true; enabled: !setup.busy; all: "Everyone"
                              question: tv.modelData.name + " is for"; chosen: tv.modelData.people
                              onPicked: who => setup.setWho(tv.index, who) }
            }

            Rectangle { Layout.fillWidth: true; height: 1; color: Qt.rgba(1, 1, 1, 0.06) }
        }
    }

    // Connected without the server's admin code: its TVs are listed to play
    // to; adding or changing one asks for the code first.
    RowLayout {
        visible: setup.needsAdmin
        Layout.fillWidth: true
        spacing: 12
        Text { textFormat: Text.PlainText; Layout.fillWidth: true; wrapMode: Text.WordWrap
               text: "These are the server's TVs. To add or change one, enter the server's admin code (shown on the server computer under Settings → Server and phone)."
               color: Theme.textDim; font.family: Theme.font; font.pixelSize: 13 }
        PillButton { objectName: "tvsEnterAdminCode"; text: "Enter admin code"; outlined: true; pillHeight: 38
                     enabled: !flow.active; onClicked: setup.enterAdminCode() }
    }

    Text { textFormat: Text.PlainText;
        visible: setup.loaded && setup.targets.length === 0
        text: "No TVs yet. Find yours below."
        color: Theme.textDim; font.family: Theme.font; font.pixelSize: 14
    }

    // Scan results
    Repeater {
        model: setup.found
        delegate: RowLayout {
            required property var modelData
            required property int index
            visible: !modelData.added
            Layout.fillWidth: true
            spacing: 12
            Icon { name: "tv"; size: 20 }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 2
                Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: modelData.name; color: Theme.text; elide: Text.ElideRight
                       font.family: Theme.font; font.pixelSize: 15; font.weight: Font.Bold }
                Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: "Found on your network · " + modelData.addr; color: Theme.textDim
                       font.family: Theme.mono; font.pixelSize: 12 }
            }
            PillButton { text: "Add"; primary: true; pillHeight: 38; enabled: !setup.busy; onClicked: setup.addFound(index) }
        }
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: 10
        PillButton { text: setup.scanning ? "Looking…" : "Find TVs"; glyph: "search"; pillHeight: 42
                     enabled: !setup.scanning; onClicked: setup.scan() }
        PillButton { visible: !setup.hasVlc && !setup.readOnly; text: "Play on this PC (VLC)"; outlined: true; pillHeight: 42
                     enabled: !setup.busy; onClicked: setup.addVlc() }
        BusyIndicator { running: setup.scanning || setup.busy || setup.checking; visible: running
                        implicitWidth: 30; implicitHeight: 30 }
        Item { Layout.fillWidth: true }
    }

    // When a scan can't see the TV (some VMs and Wi-Fi networks block it),
    // it can still be added by its IP address.
    RowLayout {
        Layout.fillWidth: true
        spacing: 10
        Field {
            id: addressField
            objectName: "tvAddressField"
            Layout.fillWidth: true
            Layout.maximumWidth: 320
            placeholderText: "TV's IP address, like 192.168.1.20"
            enabled: !setup.checking
            onAccepted: if (text.trim() !== "") setup.addByAddress(text)
        }
        PillButton {
            objectName: "tvAddressAdd"
            text: setup.checking ? "Checking…" : "Add by address"
            outlined: true; pillHeight: 40
            enabled: addressField.text.trim() !== "" && !setup.checking && !setup.busy
            onClicked: setup.addByAddress(addressField.text)
        }
        Item { Layout.fillWidth: true }
    }
    Text { textFormat: Text.PlainText;
        visible: setup.status !== ""
        Layout.fillWidth: true
        wrapMode: Text.WordWrap
        text: setup.status
        color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 13
    }
}
