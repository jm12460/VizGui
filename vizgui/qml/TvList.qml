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

    Repeater {
        model: setup.targets
        delegate: ColumnLayout {
            id: tv
            required property var modelData
            required property int index
            property bool renaming: false
            property bool confirmRemove: false
            readonly property bool playing: index === playback.targetIndex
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
                            Text { text: tv.modelData.name; Layout.fillWidth: true; Layout.maximumWidth: Math.ceil(implicitWidth) + 1
                                   elide: Text.ElideRight
                                   color: Theme.text; font.family: Theme.font; font.pixelSize: 15; font.weight: Font.Bold }
                            Rectangle {
                                id: badge
                                visible: tv.playing
                                implicitWidth: badgeRow.implicitWidth + 18; implicitHeight: 24; radius: 12
                                color: Theme.accent
                                Accessible.name: "Playing here"
                                RowLayout {
                                    id: badgeRow
                                    anchors.centerIn: parent
                                    spacing: 5
                                    Icon { name: "check"; size: 13; color: Theme.accentInk }
                                    Text { text: "Playing here"; color: Theme.accentInk; font.family: Theme.font
                                           font.pixelSize: 12; font.weight: Font.ExtraBold }
                                }
                            }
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
                        Text { Layout.fillWidth: true; text: tv.modelData.detail
                               elide: Text.ElideRight; color: Theme.textDim; font.family: Theme.mono; font.pixelSize: 12 }
                    }
                    PillButton {
                        visible: !list.compact && !tv.playing && !tv.renaming
                        enabled: (playback.targets[tv.index] || {}).selectable !== false
                        text: "Play here"; pillHeight: 38; onClicked: playback.selectTarget(tv.index)
                    }
                    PillButton {
                        visible: tv.modelData.canPair && !tv.modelData.paired && setup.pairingIndex !== tv.index && !tv.renaming
                        text: "Pair remote"; pillHeight: 38; enabled: !setup.busy
                        onClicked: setup.startPairing(tv.index)
                    }
                    PillButton {
                        visible: !list.compact && tv.modelData.paired && !tv.renaming
                        text: "Unpair"; outlined: true; pillHeight: 38; enabled: !setup.busy
                        onClicked: setup.forgetRemote(tv.index)
                    }
                    PillButton {
                        visible: !list.compact && !tv.renaming && !tv.confirmRemove
                        text: "Rename"; outlined: true; pillHeight: 38; enabled: !setup.busy
                        onClicked: { tv.renaming = true; nameField.forceActiveFocus(); nameField.selectAll() }
                    }
                    PillButton {
                        visible: tv.renaming
                        text: "Save"; primary: true; pillHeight: 38
                        onClicked: { setup.rename(tv.index, nameField.text); tv.renaming = false }
                    }
                    PillButton {
                        visible: !list.compact && !tv.renaming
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

            // Vizio pairing: the TV shows a code, typed here.
            RowLayout {
                visible: setup.pairingIndex === tv.index
                Layout.fillWidth: true
                Layout.leftMargin: 18
                spacing: 10
                Text { text: "Code on the TV"; color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 14 }
                Field {
                    id: codeField
                    Layout.preferredWidth: 140
                    placeholderText: "1234"
                    inputMethodHints: Qt.ImhDigitsOnly
                    Accessible.name: "Pairing code shown on the TV"
                    onAccepted: setup.finishPairing(text)
                    onVisibleChanged: if (visible) { text = ""; forceActiveFocus() }
                }
                PillButton { text: "Pair"; primary: true; pillHeight: 38; enabled: codeField.text !== ""
                             onClicked: setup.finishPairing(codeField.text) }
                PillButton { text: "Cancel"; outlined: true; pillHeight: 38; onClicked: setup.cancelPairing() }
                Item { Layout.fillWidth: true }
            }
            Rectangle { Layout.fillWidth: true; height: 1; color: Qt.rgba(1, 1, 1, 0.06) }
        }
    }

    Text {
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
                Text { Layout.fillWidth: true; text: modelData.name; color: Theme.text; elide: Text.ElideRight
                       font.family: Theme.font; font.pixelSize: 15; font.weight: Font.Bold }
                Text { Layout.fillWidth: true; text: "Found on your network · " + modelData.addr; color: Theme.textDim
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
        PillButton { visible: !setup.hasVlc; text: "Play on this PC (VLC)"; outlined: true; pillHeight: 42
                     enabled: !setup.busy; onClicked: setup.addVlc() }
        BusyIndicator { running: setup.scanning || setup.busy; visible: running; implicitWidth: 30; implicitHeight: 30 }
        Item { Layout.fillWidth: true }
    }
    Text {
        visible: setup.status !== ""
        Layout.fillWidth: true
        wrapMode: Text.WordWrap
        text: setup.status
        color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 13
    }
}
