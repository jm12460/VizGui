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
    // Read the TV list when Settings opens, not when the window starts.
    onVisibleChanged: {
        if (visible && !setup.loaded && !setup.busy) setup.load()
        if (!visible) { phone.stopWatching(); pairing.open = false }
    }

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
                   font.family: Theme.font; font.pixelSize: 15; font.weight: Font.DemiBold }
            Text { Layout.fillWidth: true; visible: r.detail !== ""; text: r.detail; wrapMode: Text.WordWrap
                   color: Theme.textDim; font.family: Theme.font; font.pixelSize: 13 }
        }
        // A layout, so hidden controls take no space (an Item's childrenRect counts them).
        RowLayout { id: holder; spacing: 8 }
    }
    // A card per section: an icon and a large heading over a hairline, then
    // its options, indented to line up with the heading text.
    component Section: Glass {
        id: s
        property string title
        property string glyph: "settings"
        default property alias rows: body.data
        Layout.fillWidth: true
        implicitHeight: header.implicitHeight + body.implicitHeight + 58
        RowLayout {
            id: header
            anchors.top: parent.top; anchors.topMargin: 20
            anchors.left: parent.left; anchors.leftMargin: 22
            anchors.right: parent.right; anchors.rightMargin: 22
            spacing: 12
            Rectangle {
                width: 34; height: 34; radius: 10
                color: Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, 0.16)
                Icon { anchors.centerIn: parent; name: s.glyph; size: 18; color: Theme.accentSoft }
            }
            Text { Layout.fillWidth: true; text: s.title; color: Theme.text; font.family: Theme.font
                   font.pixelSize: 22; font.weight: Font.ExtraBold }
        }
        Rectangle {
            id: rule
            anchors.top: header.bottom; anchors.topMargin: 14
            anchors.left: parent.left; anchors.right: parent.right
            height: 1; color: Qt.rgba(1, 1, 1, 0.08)
        }
        ColumnLayout {
            id: body
            anchors.top: rule.bottom; anchors.topMargin: 16
            anchors.left: parent.left; anchors.leftMargin: 22 + 34 + 12
            anchors.right: parent.right; anchors.rightMargin: 22
            spacing: 14
        }
    }
    component Divider: Rectangle { Layout.fillWidth: true; height: 1; color: Qt.rgba(1, 1, 1, 0.08) }

    ColumnLayout {
        id: column
        width: flick.width
        spacing: 16

        Section {
            id: tvs
            glyph: "tv"
            title: "TVs"
            TvList { Layout.fillWidth: true }
            Divider {}
            Row_ {
                title: "AirPlay TV (experimental)"
                detail: "Plays MP4, M4V and MOV the TV supports, without pause, seeking or subtitles. "
                        + "If pairing fails, try AirPlay 1."
                PillButton { text: "Add AirPlay"; pillHeight: 40; enabled: !flow.active
                             onClicked: setup.addAirplay("auto") }
                PillButton { text: "AirPlay 1"; outlined: true; pillHeight: 40; enabled: !flow.active
                             onClicked: setup.addAirplay("1") }
            }
        }

        Section {
            id: sources
            glyph: "folder"
            title: "Media sources"
            FolderList {
                visible: !settings.connected
                Layout.fillWidth: true
                onBrowse: source => page.browse(source)
            }
            Repeater {
                model: settings.connected ? files.sources : []
                delegate: Row_ {
                    required property var modelData
                    title: modelData.name
                    PillButton { text: "Browse"; pillHeight: 40; onClicked: page.browse(modelData.index) }
                }
            }
            Divider { visible: settings.connected }
            Row_ {
                visible: settings.connected
                title: "The server's media folders"
                detail: "Add, change or remove the folders the server plays from."
                PillButton { text: "Manage sources"; pillHeight: 44; onClicked: settings.openSources() }
            }
        }

        Section {
            id: server
            glyph: "remote"
            title: "Server and phone"
            Row_ {
                title: settings.where
                detail: settings.connected ? "Playback runs on the server; this window is a remote for it."
                                           : "Playback runs in this app."
                Icon { name: "lock"; size: 20; color: playback.connected ? Theme.ok : Theme.error }
            }
            Divider {}
            Row_ {
                visible: !settings.connected
                title: "Phone remote on this PC"
                detail: "Serves the remote page that phones on your Wi-Fi open."
                Toggle { checked: settings.phoneEnabled; label: "Phone remote"
                         onToggled: { settings.setPhoneEnabled(checked); phone.refresh() } }
            }
            Row_ {
                title: "Phone remote"
                detail: phone.error || "Control VizGui from your phone's browser: scan the code, or open the address and type the PIN."
                PillButton {
                    enabled: settings.connected || settings.phoneEnabled
                    text: pairing.open ? "Hide" : "Pair a phone"; pillHeight: 40
                    onClicked: { pairing.open = !pairing.open; pairing.open ? phone.watch() : phone.stopWatching() }
                }
            }
            // Shown only on request: the QR and PIN let a phone control playback.
            RowLayout {
                id: pairing
                property bool open: false
                property bool reveal: false
                property bool confirmNew: false
                visible: open && phone.address !== ""
                Layout.fillWidth: true
                spacing: 24
                onVisibleChanged: if (!visible) { reveal = false; confirmNew = false }
                // Without the qrcode library there's no QR; the address and PIN still work.
                Rectangle {
                    visible: qrImage.status === Image.Ready && qrImage.implicitWidth > 1
                    width: 196; height: 196; radius: 14; color: "white"
                    Image { id: qrImage; anchors.centerIn: parent; width: 180; height: 180; source: phone.qr
                            smooth: false; fillMode: Image.PreserveAspectFit; cache: false
                            Accessible.name: "QR code to pair a phone" }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    Text { text: "Scan with your phone's camera"; color: Theme.text; font.family: Theme.font
                           font.pixelSize: 15; font.weight: Font.Bold }
                    Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; color: Theme.textDim
                           font.family: Theme.font; font.pixelSize: 13
                           text: "Or open " + phone.address + " on the phone and type the PIN. The PIN changes after each phone pairs." }
                    RowLayout {
                        spacing: 10
                        Text { text: "PIN  " + (pairing.reveal ? phone.pin : "••••••"); color: Theme.text
                               font.family: Theme.mono; font.pixelSize: 18; font.weight: Font.Bold }
                        PillButton { text: pairing.reveal ? "Hide PIN" : "Show PIN"; outlined: true; pillHeight: 36
                                     onClicked: pairing.reveal = !pairing.reveal }
                    }
                    RowLayout {
                        spacing: 10
                        PillButton {
                            text: pairing.confirmNew ? "Unpair every phone and make a new code?" : "New code"
                            outlined: !pairing.confirmNew; pillHeight: 36
                            onClicked: pairing.confirmNew ? (phone.newPairing(), pairing.confirmNew = false)
                                                          : (pairing.confirmNew = true)
                        }
                        IconButton { visible: pairing.confirmNew; glyph: "close"; tip: "Cancel"; flat: true; size: 36
                                     onClicked: pairing.confirmNew = false }
                    }

                }
            }
            Row_ {
                title: "Paired phones"
                detail: "Remove a phone, or get the firewall command that lets phones reach VizGui."
                PillButton { text: "Phone settings"; pillHeight: 40; onClicked: settings.openSetup("phone") }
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
            glyph: "play"
            title: "Playback"
            Row_ { title: "Play the next episode automatically"; detail: "Starts the next one when an episode ends"
                   Toggle { checked: playback.autoNext; label: "Autoplay next episode"; onToggled: playback.setAutoNext(checked) } }
        }

        Section {
            id: librarySection
            glyph: "layers"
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
            glyph: "sun"
            title: "Appearance"
            Row_ { title: "Glass effects"; detail: "Soft glow and see-through panels. Turn off on slower computers."
                   Toggle { checked: Theme.glass; label: "Glass effects"; onToggled: appState.setGlass(checked) } }
            Row_ {
                id: classicRow
                property bool confirm: false
                title: "Classic interface"
                detail: confirm ? "VizGui restarts in the classic window. Switch back in its Setup → Appearance."
                                : "The previous VizGui window, with every setting in one Setup dialog."
                PillButton { text: classicRow.confirm ? "Restart in classic" : "Switch to classic"
                             primary: classicRow.confirm; pillHeight: 40
                             onClicked: classicRow.confirm ? settings.useClassic() : (classicRow.confirm = true) }
                IconButton { visible: classicRow.confirm; glyph: "close"; tip: "Cancel"; flat: true; size: 40
                             onClicked: classicRow.confirm = false }
            }
            Row_ {
                title: "Text size"
                detail: settings.scaleNeedsRestart ? "Restart VizGui to use the new size."
                                                   : "Makes everything bigger or smaller, from the next start."
                TrackMenu { label: settings.scaleLabel; tracks: settings.scaleOptions; onPicked: i => settings.setScale(i) }
                PillButton { visible: settings.scaleNeedsRestart; text: "Restart now"; primary: true; pillHeight: 40
                             onClicked: settings.restart() }
            }
            Row_ {
                title: "Display backend"
                detail: "Native Wayland or X11, for troubleshooting a window that won't draw right."
                PillButton { text: "Display"; outlined: true; pillHeight: 40; onClicked: settings.openSetup("appearance") }
            }
        }

        Section {
            id: about
            glyph: "info"
            Layout.bottomMargin: 24
            title: "About"
            Row_ {
                title: "VizGui " + settings.version
                detail: "A troubleshooting report for bug reports is in Setup → Copy diagnostics."
                PillButton { text: "Diagnostics"; pillHeight: 40; onClicked: settings.openSetup("") }
            }
            Row_ {
                title: "Tell me when a new version is out"
                detail: "Asks GitHub for the latest release once a day. Nothing about you or your setup is sent."
                Toggle { checked: settings.updateCheck; label: "Update notices"; onToggled: settings.setUpdateCheck(checked) }
            }
        }
    }
}
}
