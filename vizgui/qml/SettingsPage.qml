import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

// Settings: what can be changed here is changed here; pairing a TV, editing
// media folders, the phone remote and the TMDB key open the classic Setup
// window (the same one the classic interface uses) until they're rebuilt.
Flickable {
    id: page
    signal browse(int source)
    contentHeight: column.implicitHeight
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.vertical: ScrollBar {}

    component Row_: RowLayout {
        id: r
        property string title
        property string detail
        default property alias control: holder.data
        // Repeater rows don't get stretched otherwise, and a short row would
        // put its button right after the name instead of at the edge.
        Layout.fillWidth: true
        Layout.preferredWidth: parent ? parent.width : implicitWidth
        spacing: 16
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 2
            Text { Layout.fillWidth: true; text: r.title; wrapMode: Text.WordWrap; color: Theme.text
                   font.family: Theme.font; font.pixelSize: 15; font.weight: Font.Bold }
            Text { Layout.fillWidth: true; visible: r.detail !== ""; text: r.detail; wrapMode: Text.WordWrap
                   color: Theme.textDim; font.family: Theme.font; font.pixelSize: 13 }
        }
        // A layout, so hidden controls take no space (an Item's childrenRect counts them).
        RowLayout { id: holder; spacing: 8 }
    }
    component Section: Glass {
        id: s
        property string title
        property string anchorName
        default property alias rows: body.data
        Layout.fillWidth: true
        implicitHeight: body.implicitHeight + 40
        ColumnLayout {
            id: body
            anchors.fill: parent
            anchors.margins: 20
            anchors.leftMargin: 22; anchors.rightMargin: 22
            spacing: 14
            Text { text: s.title; color: Theme.text; font.family: Theme.font; font.pixelSize: 18; font.weight: Font.ExtraBold }
        }
    }
    component Divider: Rectangle { Layout.fillWidth: true; height: 1; color: Qt.rgba(1, 1, 1, 0.08) }

    ColumnLayout {
        id: column
        width: page.width
        spacing: 16
        Text { Layout.bottomMargin: 8; text: "Settings"; color: Theme.text; font.family: Theme.font
               font.pixelSize: 40; font.weight: Font.ExtraBold }

        Section {
            title: "TVs"
            Repeater {
                model: playback.targets
                delegate: Row_ {
                    required property var modelData
                    required property int index
                    title: modelData.name
                    detail: index === playback.targetIndex ? "Playing here" + (playback.tvText ? " · " + playback.tvText : "")
                          : modelData.selectable ? "" : "Can't be chosen from this computer"
                    PillButton {
                        visible: index !== playback.targetIndex
                        enabled: modelData.selectable
                        text: "Play here"; pillHeight: 40
                        onClicked: playback.selectTarget(index)
                    }
                    Rectangle {
                        visible: index === playback.targetIndex
                        width: 36; height: 36; radius: 18; color: Theme.subtle
                        Icon { anchors.centerIn: parent; name: "check"; size: 18; color: Theme.ok }
                    }
                }
            }
            Text {
                visible: playback.targets.length === 0
                text: "No TVs yet."
                color: Theme.textDim; font.family: Theme.font; font.pixelSize: 14
            }
            Divider {}
            Row_ {
                title: "Add or pair a TV"
                detail: "Find TVs on your network, pair a Vizio's remote keys with the code it shows, or remove one."
                PillButton { text: "Open TV setup"; primary: true; pillHeight: 44; onClicked: settings.openSetup("tvs") }
            }
        }

        Section {
            title: "Media sources"
            Repeater {
                model: files.sources
                delegate: Row_ {
                    required property var modelData
                    title: modelData.name
                    PillButton { text: "Browse"; pillHeight: 40
                                 onClicked: page.browse(modelData.index) }
                }
            }
            Text {
                visible: files.sources.length === 0
                text: "No media folders yet."
                color: Theme.textDim; font.family: Theme.font; font.pixelSize: 14
            }
            Divider {}
            Row_ {
                title: settings.connected ? "The server's media folders" : "Media folders"
                detail: "A folder on this computer or a shared folder on your network."
                PillButton { text: "Manage sources"; pillHeight: 44; onClicked: settings.openSources() }
            }
        }

        Section {
            title: "Server and phone"
            Row_ {
                title: settings.where
                detail: settings.connected ? "Playback runs on the server; this window is a remote for it."
                                           : "Playback runs in this app."
                Icon { name: "lock"; size: 20; color: playback.connected ? Theme.ok : Theme.error }
            }
            Divider {}
            Row_ {
                title: "Phone remote"
                detail: "Control VizGui from your phone's browser by scanning a code."
                PillButton { text: "Phone remote"; pillHeight: 40; onClicked: settings.openSetup("phone") }
            }
            Row_ {
                visible: !settings.connected
                title: "Run as a server"
                detail: "Keep VizGui casting in the background, even with this window closed."
                PillButton { text: "Server"; pillHeight: 40; onClicked: settings.openSetup("server") }
            }
        }

        Section {
            title: "Playback"
            Row_ { title: "Play the next episode automatically"; detail: "Starts the next one when an episode ends"
                   Toggle { checked: playback.autoNext; label: "Autoplay next episode"; onToggled: on => playback.setAutoNext(on) } }
        }

        Section {
            title: "Library"
            Row_ {
                title: "Posters and show details from TMDB"
                detail: "With a free TMDB key, shows and movies get their real posters, names and descriptions."
                PillButton { text: "TMDB key"; pillHeight: 40; onClicked: settings.openSetup("library") }
            }
            Row_ {
                title: "Rescan the library"
                detail: "Look for new and removed files now instead of waiting."
                PillButton { text: library.loading ? "Scanning…" : "Rescan"; enabled: !library.loading; pillHeight: 40
                             onClicked: library.refresh() }
            }
        }

        Section {
            title: "Appearance"
            Row_ { title: "Glass effects"; detail: "Soft glow and see-through panels. Turn off on slower computers."
                   Toggle { checked: Theme.glass; label: "Glass effects"; onToggled: on => appState.setGlass(on) } }
            Row_ {
                title: "Text size and display"
                detail: "Scale and graphics settings, shared with the classic window."
                PillButton { text: "Display"; pillHeight: 40; onClicked: settings.openSetup("appearance") }
            }
        }

        Section {
            Layout.bottomMargin: 24
            title: "About"
            Row_ {
                title: "VizGui " + settings.version
                detail: "A troubleshooting report for bug reports is in Setup → Copy diagnostics."
                PillButton { text: "Diagnostics"; pillHeight: 40; onClicked: settings.openSetup("") }
            }
        }
    }
}
