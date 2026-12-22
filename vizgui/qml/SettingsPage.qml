import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

// Settings: what can be changed here is changed here; pairing a TV, editing
// media folders, the phone remote and the TMDB key open the classic Setup
// window (the same one the classic interface uses) until they're rebuilt.
Item {
    id: page
    objectName: "settingsPage"
    signal browse(int source)

    // Section list on the left (hidden in a narrow window): click to scroll
    // there; the highlight follows the scroll position.
    readonly property bool showNav: width >= 640
    readonly property var sections: [tvs, sources, server, playbackSection, librarySection, appearance, about]
    // The section under a reading line that slides from the top of the view
    // (scrolled to the top) to its bottom (scrolled to the end), so even a
    // short scroll steps through every section in order. A clicked section
    // stays chosen, even one too near the end to reach the top, until the
    // page is scrolled by hand.
    property int picked: -1
    readonly property int current: {
        if (picked >= 0) return picked
        const room = flick.contentHeight - flick.height
        const fraction = room > 0 ? Math.max(0, Math.min(1, flick.contentY / room)) : 0
        const line = flick.contentY + fraction * flick.height + (1 - fraction) * 24
        let at = 0
        for (let i = 0; i < sections.length; i++)
            if (sections[i].y <= line) at = i
        return at
    }
    function scrollTo(i) {
        const target = Math.min(sections[i].y - column.y, Math.max(0, flick.contentHeight - flick.height))
        picked = i
        scroll.to = Math.max(0, target)
        scroll.restart()
    }
    NumberAnimation { id: scroll; target: flick; property: "contentY"; duration: 260; easing.type: Easing.OutCubic }

    Text {
        id: heading
        text: "Settings"; color: Theme.text; font.family: Theme.font
        font.pixelSize: 40; font.weight: Font.ExtraBold
    }

    ColumnLayout {
        id: nav
        visible: page.showNav
        anchors.top: heading.bottom; anchors.topMargin: 24
        anchors.left: parent.left
        width: 190
        spacing: 2
        Repeater {
            model: page.sections
            delegate: AbstractButton {
                id: navItem
                required property var modelData
                required property int index
                readonly property bool active: index === page.current
                Layout.fillWidth: true
                implicitHeight: 40
                hoverEnabled: true
                text: modelData.title
                Accessible.role: Accessible.Link
                Accessible.name: text
                onClicked: page.scrollTo(index)
                background: Rectangle {
                    radius: 12
                    color: navItem.active ? Theme.hover : navItem.hovered ? Theme.subtle : "transparent"
                    border.color: navItem.visualFocus ? Theme.accentSoft : "transparent"
                }
                contentItem: Text {
                    leftPadding: 14
                    text: navItem.text
                    color: navItem.active ? Theme.text : Theme.textDim
                    font.family: Theme.font; font.pixelSize: 14; font.weight: Font.Bold
                    verticalAlignment: Text.AlignVCenter
                }
            }
        }
    }

    Flickable {
    id: flick
    objectName: "settingsFlick"
    anchors.top: heading.bottom; anchors.topMargin: 24
    anchors.bottom: parent.bottom; anchors.right: parent.right
    anchors.left: page.showNav ? nav.right : parent.left
    anchors.leftMargin: page.showNav ? 24 : 0
    contentHeight: column.implicitHeight
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.vertical: ScrollBar {}
    onContentYChanged: if (!scroll.running) page.picked = -1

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
        width: flick.width
        spacing: 16

        Section {
            id: tvs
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
            id: sources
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
            id: server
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
            id: playbackSection
            title: "Playback"
            Row_ { title: "Play the next episode automatically"; detail: "Starts the next one when an episode ends"
                   Toggle { checked: playback.autoNext; label: "Autoplay next episode"; onToggled: on => playback.setAutoNext(on) } }
        }

        Section {
            id: librarySection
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
            id: appearance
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
            id: about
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
}
