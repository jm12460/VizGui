import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

// Settings. Simple settings are data (qmlbridge/settings_rows.py, drawn by
// DataRow); rows with more to them are built here; multi-step setup opens the
// flow window (FlowWindow.qml), Diagnostics its own window.
// "Find a setting" filters every row and section by its words.
Item {
    id: page
    objectName: "settingsPage"
    signal browse(int source)
    // Read the TV list when Settings opens, not when the window starts.
    onVisibleChanged: {
        if (visible && !setup.loaded && !setup.busy) setup.load()
        if (visible && settings.connected && !serverSources.busy) serverSources.load()
        if (visible) { phone.loadDevices(); phone.loadFirewall(); serverSetup.refresh(); serverSetup.loadAdminCode() }
        if (!visible) { phone.stopWatching(); pairing.open = false }
    }

    // Section list on the left (hidden in a narrow window): click to scroll
    // there; the highlight follows the scroll position.
    readonly property bool showNav: width >= 640
    readonly property var sections: [tvs, sources, server, playbackSection, librarySection, peopleSection, appearance, keysSection, about]
    // The Find box: lower-case words, every one must appear.
    readonly property string query: finder.text.trim().toLowerCase()
    function hit(text) {
        const t = (text || "").toLowerCase()
        return query.split(/\s+/).every(w => t.indexOf(w) >= 0)
    }
    function sectionMatch(item) {
        for (let p = item.parent; p; p = p.parent)
            if (p.isSection) return p.titleMatch
        return false
    }
    readonly property bool anyResult: sections.some(x => x.visible)
    onQueryChanged: { picked = -1; flick.contentY = 0 }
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
            if (sections[i].visible && sections[i].y <= line) at = i
        return at
    }
    function scrollTo(i) {
        const target = Math.min(sections[i].y - column.y, Math.max(0, flick.contentHeight - flick.height))
        picked = i
        scroll.to = Math.max(0, target)
        scroll.restart()
    }
    // (a moment later: opened just now, the sections don't have their places yet)
    function showKeys() { finder.text = ""; toKeys.restart() }
    Timer { id: toKeys; interval: 60; onTriggered: page.scrollTo(page.sections.indexOf(keysSection)) }
    NumberAnimation { id: scroll; target: flick; property: "contentY"; duration: 260; easing.type: Easing.OutCubic }

    Text { textFormat: Text.PlainText;
        id: heading
        text: "Settings"; color: Theme.text; font.family: Theme.font
        font.pixelSize: 40; font.weight: Font.ExtraBold
    }

    TextField {
        id: finder
        objectName: "settingsFind"
        anchors.right: parent.right
        anchors.verticalCenter: heading.verticalCenter
        width: Math.min(320, page.width - heading.width - 24)
        implicitHeight: 44
        leftPadding: 42
        rightPadding: clearFind.visible ? 40 : 14
        placeholderText: "Find a setting"
        placeholderTextColor: Theme.textFaint
        color: Theme.text
        font.family: Theme.font; font.pixelSize: 14
        Accessible.name: "Find a setting"
        Keys.onEscapePressed: text = ""
        background: Rectangle { radius: 22; color: Theme.panel
                                border.color: finder.activeFocus ? Theme.accentSoft : Theme.panelBorder }
        Icon { anchors.left: parent.left; anchors.leftMargin: 16; anchors.verticalCenter: parent.verticalCenter
               name: "search"; size: 16; color: Theme.textDim }
        IconButton { id: clearFind; visible: finder.text !== ""; flat: true; size: 32; glyph: "close"; tip: "Clear"
                     anchors.right: parent.right; anchors.rightMargin: 6; anchors.verticalCenter: parent.verticalCenter
                     onClicked: finder.text = "" }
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
                visible: modelData.visible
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
                contentItem: Text { textFormat: Text.PlainText;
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
        property string keywords: ""          // more words for the Find box
        property string error: ""             // shown instead of the detail, in red
        property bool shown: true             // the row's own condition (use this, not visible)
        readonly property bool matches: page.query === "" || page.hit(title + " " + detail + " " + keywords)
                                        || page.sectionMatch(r)
        visible: shown && matches
        default property alias control: holder.data
        // Repeater rows don't get stretched otherwise, and a short row would
        // put its button right after the name instead of at the edge.
        Layout.fillWidth: true
        Layout.preferredWidth: parent ? parent.width : implicitWidth
        spacing: 16
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 2
            Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: r.title; wrapMode: Text.WordWrap; color: Theme.text
                   font.family: Theme.font; font.pixelSize: 15; font.weight: Font.DemiBold }
            Text { textFormat: Text.PlainText; Layout.fillWidth: true; visible: text !== ""; text: r.error || r.detail; wrapMode: Text.WordWrap
                   color: r.error ? Theme.error : Theme.textDim; font.family: Theme.font; font.pixelSize: 13 }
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
        property string keywords: ""          // Find words that show the whole section
        default property alias rows: body.data
        readonly property bool isSection: true
        readonly property bool titleMatch: page.query !== "" && page.hit(title + " " + keywords)
        // Everything in it is shown (not searching, or the section itself matched).
        readonly property bool full: page.query === "" || titleMatch
        readonly property bool anyRow: {
            page.query
            for (let i = 0; i < body.children.length; i++) {
                const c = body.children[i]
                if (c.matches === true && c.shown !== false) return true
            }
            return false
        }
        property bool available: true
        visible: available && (full || anyRow)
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
            Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: s.title; color: Theme.text; font.family: Theme.font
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

    // A setting described as data: a toggle, a choice and/or buttons.
    component DataRow: Row_ {
        id: dataRow
        required property string modelData           // the setting's key
        readonly property var row: schema.rows[modelData] || ({})
        title: row.title || ""
        detail: row.detail || ""
        keywords: row.keywords || ""
        error: row.error || ""
        TextField {
            id: textValue
            visible: dataRow.row.kind === "text"
            readonly property string saved: dataRow.row.kind === "text" ? String(dataRow.row.value) : ""
            readonly property bool edited: text !== saved
            Layout.preferredWidth: dataRow.row.wide ? 300 : 120
            implicitHeight: 40
            leftPadding: 12
            text: saved
            onSavedChanged: if (!activeFocus) text = saved
            color: Theme.text
            placeholderText: dataRow.row.placeholder || ""
            placeholderTextColor: Theme.textFaint
            echoMode: dataRow.row.secret ? TextInput.Password : TextInput.Normal
            font.family: Theme.mono; font.pixelSize: 14
            Accessible.name: dataRow.title
            onAccepted: if (edited) schema.setValue(dataRow.modelData, text)
            Keys.onEscapePressed: text = saved
            background: Rectangle { radius: 12; color: Theme.subtle
                                    border.color: dataRow.error ? Theme.error : textValue.activeFocus ? Theme.accentSoft : Theme.panelBorder }
        }
        PillButton { visible: dataRow.row.kind === "text" && textValue.edited; text: "Save"; primary: true; pillHeight: 40
                     onClicked: schema.setValue(dataRow.modelData, textValue.text) }
        Toggle { visible: dataRow.row.kind === "toggle"; checked: dataRow.row.value === true
                 label: dataRow.title; onToggled: schema.setValue(dataRow.modelData, checked) }
        TrackMenu { visible: dataRow.row.kind === "choice"; label: dataRow.row.valueLabel || ""
                    tracks: dataRow.row.options || []; onPicked: i => schema.setValue(dataRow.modelData, i) }
        Repeater {
            model: dataRow.row.buttons || []
            delegate: PillButton {
                required property var modelData
                text: modelData.label; primary: modelData.primary; outlined: modelData.outlined; pillHeight: 40
                onClicked: schema.press(dataRow.modelData, modelData.index)
            }
        }
    }
    component DataRows: Repeater {
        property string section
        model: schema.layout[section] || []
        delegate: DataRow {}
    }

    ColumnLayout {
        id: column
        width: flick.width
        spacing: 16

        Text { textFormat: Text.PlainText;
            visible: !page.anyResult
            Layout.topMargin: 12
            text: "No settings match “" + finder.text.trim() + "”."
            color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 15
        }

        Section {
            id: tvs
            glyph: "tv"
            title: "TVs"
            keywords: "pair remote keys vizio samsung lg google android cast chromecast find scan rename remove vlc play here"
            TvList { Layout.fillWidth: true; visible: tvs.full }
            Divider { visible: tvs.full }
            Row_ {
                title: "AirPlay TV (experimental)"
                keywords: "apple ios mac"
                detail: "Plays MP4, M4V and MOV the TV supports, without pause, seeking or subtitles."
                PillButton { text: "Add AirPlay"; pillHeight: 40; enabled: !flow.active
                             onClicked: setup.addAirplay("auto") }
            }
        }

        Section {
            id: sources
            glyph: "folder"
            title: "Media sources"
            keywords: "folders library nas smb share network add remove browse"
            Text { textFormat: Text.PlainText;
                visible: settings.connected && sources.full
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                text: "These are on the server computer. Removing one doesn't delete any files."
                color: Theme.textDim; font.family: Theme.font; font.pixelSize: 13
            }
            FolderList {
                visible: sources.full
                Layout.fillWidth: true
                store: settings.connected ? serverSources : setup
                onBrowse: source => page.browse(source)
            }
        }

        Section {
            id: server
            glyph: "remote"
            title: "Server and phone"
            Row_ {
                keywords: "connection encrypted standalone"
                title: settings.where
                detail: settings.connected ? "Playback runs on the server; this window is a remote for it."
                                           : "Playback runs in this app."
                Icon { name: "lock"; size: 20; color: playback.connected ? Theme.ok : Theme.error }
            }
            Divider { visible: server.full }
            DataRows { section: "server" }
            Row_ {
                title: "Phone remote"
                keywords: "pair qr code pin"
                detail: phone.error || "Control VizGui from your phone's browser: scan the code, or open the address and type the PIN."
                PillButton {
                    enabled: settings.connected || settings.phoneEnabled
                    text: pairing.open ? "Hide" : "Pair a phone"; pillHeight: 40
                    onClicked: { pairing.open = !pairing.open; pairing.open ? phone.watch() : phone.stopWatching() }
                }
            }
            // With several people it's said first whose it is: from then on it's
            // theirs, and the code is only for it.
            ColumnLayout {
                visible: pairing.open && phone.address !== "" && people.several
                Layout.fillWidth: true
                spacing: 8
                Text { textFormat: Text.PlainText; text: "Whose phone or computer is it?"; color: Theme.text; font.family: Theme.font
                       font.pixelSize: 15; font.weight: Font.Bold }
                PersonChips { objectName: "pairFor"; Layout.fillWidth: true; question: "Pair one for"; none: phone.asks
                              chosen: phone.whose ? [phone.whose] : []; onPicked: who => phone.pairFor(who) }
                Text { textFormat: Text.PlainText; Layout.fillWidth: true; wrapMode: Text.WordWrap; color: Theme.textDim
                       font.family: Theme.font; font.pixelSize: 13
                       text: phone.asks ? "It shows a code for that person. Nobody else can be picked on their phone. Choose Anyone for a shared tablet."
                           : phone.whose ? "This code makes it theirs. It gets to the screens they can use."
                           : "Anyone can be picked on it, so it doesn't get to screens that are only for some people." }
            }
            // Shown only on request: the QR and PIN let a phone control playback.
            RowLayout {
                id: pairing
                property bool open: false
                property bool reveal: false
                property bool confirmNew: false
                visible: open && phone.address !== "" && !phone.asks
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
                    Text { textFormat: Text.PlainText; text: "Scan with your phone's camera"; color: Theme.text; font.family: Theme.font
                           font.pixelSize: 15; font.weight: Font.Bold }
                    Text { textFormat: Text.PlainText; Layout.fillWidth: true; wrapMode: Text.WordWrap; color: Theme.textDim
                           font.family: Theme.font; font.pixelSize: 13
                           text: "Or open " + phone.address + " on the phone and type the PIN. The PIN changes after each phone pairs." }
                    RowLayout {
                        spacing: 10
                        Text { textFormat: Text.PlainText; text: "PIN  " + (pairing.reveal ? phone.pin : "••••••"); color: Theme.text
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
                id: firewallRow
                shown: phone.local
                title: "Firewall"
                keywords: "ufw firewalld blocked can't reach phone page port command"
                detail: phone.firewallText || "Checking for a firewall…"
                PillButton { visible: phone.firewallCommand !== ""; text: "Copy command"; glyph: "copy"
                             outlined: true; pillHeight: 40; onClicked: phone.copyFirewall() }
            }
            Rectangle {
                visible: firewallRow.visible && phone.firewallCommand !== ""
                Layout.fillWidth: true
                implicitHeight: commandText.implicitHeight + 20
                radius: 12
                color: Qt.rgba(0, 0, 0, 0.35)
                border.color: Theme.panelBorder
                TextEdit {
                    id: commandText
                    anchors.fill: parent; anchors.margins: 10
                    text: phone.firewallCommand
                    readOnly: true; selectByMouse: true
                    wrapMode: TextEdit.WrapAnywhere
                    color: Theme.textSoft; font.family: Theme.mono; font.pixelSize: 12
                }
            }
            Row_ {
                id: devicesRow
                title: "Paired phones and computers"
                keywords: "devices remove sign out forget owner whose"
                detail: phone.devicesError || (phone.devices.length
                        ? (people.several ? "Choose whose each one is. " : "Each has its own key. ")
                          + "Removing one signs it out; the others stay paired."
                        : "Nothing is paired yet.")
                PillButton { text: "Refresh"; outlined: true; pillHeight: 40; onClicked: phone.loadDevices() }
            }
            Repeater {
                model: devicesRow.visible ? phone.devices : []
                delegate: ColumnLayout {
                    id: device
                    required property var modelData
                    property bool confirmRemove: false
                    property bool choosing: false
                    readonly property var owner: people.people.find(p => p.id === modelData.who) || null
                    Layout.fillWidth: true
                    spacing: 8
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 12
                        Icon { name: device.modelData.kind === "desktop" ? "monitor" : "phone"; size: 18; color: Theme.textDim }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 1
                            Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: device.modelData.name; elide: Text.ElideRight
                                   color: Theme.text; font.family: Theme.font; font.pixelSize: 14; font.weight: Font.Bold }
                            Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: device.modelData.detail; elide: Text.ElideRight
                                   color: Theme.textDim; font.family: Theme.font; font.pixelSize: 12 }
                        }
                        PillButton {
                            visible: people.several && !device.confirmRemove
                            objectName: "deviceFor"
                            text: device.owner ? "For " + device.owner.name : "For anyone"; outlined: true; pillHeight: 36
                            after: device.choosing ? "chevronUp" : "chevronDown"
                            Accessible.name: device.modelData.name + ": " + text + ". Change"
                            onClicked: device.choosing = !device.choosing
                        }
                        PillButton {
                            text: device.confirmRemove ? "Sign out " + device.modelData.name + "?" : "Remove"
                            outlined: !device.confirmRemove; pillHeight: 36
                            onClicked: device.confirmRemove ? phone.removeDevice(device.modelData.id)
                                                            : (device.confirmRemove = true)
                        }
                        IconButton { visible: device.confirmRemove; glyph: "close"; tip: "Cancel"; flat: true; size: 36
                                     onClicked: device.confirmRemove = false }
                    }
                    PersonChips { visible: device.choosing && people.several; Layout.fillWidth: true; Layout.leftMargin: 30
                                  question: device.modelData.name + " is for"; chosen: device.owner ? [device.modelData.who] : []
                                  onPicked: who => { device.choosing = false; phone.setOwner(device.modelData.id, who) } }
                }
            }
            Divider { visible: server.full }
            Row_ {
                id: backgroundRow
                shown: serverSetup.supported || serverSetup.remote || serverSetup.installed
                title: "Background server"
                keywords: "run as a server service systemd headless install start stop restart remove login"
                detail: serverSetup.serviceText + (serverSetup.note ? "  " + serverSetup.note : "")
                        + (serverSetup.remote ? "" : "\nKeeps casting with this window closed and serves the phone remote.")
                BusyIndicator { visible: serverSetup.busy; running: visible; implicitWidth: 28; implicitHeight: 28 }
            }
            // Actions; anything that interrupts playback asks first.
            Flow {
                id: serviceButtons
                property string confirming: ""
                readonly property var questions: ({
                    "stop": "Stop the server? Anything it's playing stops.",
                    "restart": "Restart the server? Anything it's playing stops.",
                    "remove": "Stop the server and remove it from your login? Settings, library and history are kept.",
                    "install": "Reinstall? The server restarts and anything it's playing stops." })
                visible: backgroundRow.visible && !serverSetup.remote && serverSetup.supported
                Layout.fillWidth: true
                spacing: 8
                function act(what) {
                    confirming = ""
                    if (what === "install") serverSetup.install()
                    else if (what === "remove") serverSetup.remove()
                    else serverSetup.control(what)
                }
                Text { textFormat: Text.PlainText; visible: serviceButtons.confirming !== ""; text: serviceButtons.questions[serviceButtons.confirming] || ""
                       color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 13; height: 38
                       verticalAlignment: Text.AlignVCenter }
                PillButton { visible: serviceButtons.confirming !== ""; text: "Yes"; primary: true; pillHeight: 38
                             onClicked: serviceButtons.act(serviceButtons.confirming) }
                PillButton { visible: serviceButtons.confirming !== ""; text: "Cancel"; outlined: true; pillHeight: 38
                             onClicked: serviceButtons.confirming = "" }
                PillButton { visible: serviceButtons.confirming === ""; text: serverSetup.installLabel
                             primary: !serverSetup.installed; outlined: serverSetup.installed; pillHeight: 38
                             enabled: !serverSetup.busy
                             onClicked: serverSetup.running ? serviceButtons.confirming = "install" : serverSetup.install() }
                PillButton { visible: serviceButtons.confirming === "" && serverSetup.installed
                             text: serverSetup.running ? "Stop" : "Start"; outlined: true; pillHeight: 38
                             enabled: !serverSetup.busy
                             onClicked: serverSetup.running ? serviceButtons.confirming = "stop" : serverSetup.control("start") }
                PillButton { visible: serviceButtons.confirming === "" && serverSetup.installed && serverSetup.running
                             text: "Restart"; outlined: true; pillHeight: 38; enabled: !serverSetup.busy
                             onClicked: serviceButtons.confirming = "restart" }
                PillButton { visible: serviceButtons.confirming === "" && serverSetup.installed
                             text: "Remove"; outlined: true; pillHeight: 38; enabled: !serverSetup.busy
                             onClicked: serviceButtons.confirming = "remove" }
            }
            Row_ {
                id: adminRow
                property bool reveal: false
                property bool confirmNew: false
                shown: !serverSetup.remote && (settings.connected || serverSetup.installed)
                title: "Admin code"
                keywords: "other computers manage pair desktop"
                detail: serverSetup.adminNote || (adminRow.confirmNew
                        ? "Make a new code? Other computers that manage this server enter it again."
                        : "Another computer enters this once to manage this server. It's only ever shown here.")
                Text { textFormat: Text.PlainText; visible: serverSetup.adminCode !== "" && !adminRow.confirmNew
                       text: adminRow.reveal ? serverSetup.adminCode : "••••-••••"
                       color: Theme.text; font.family: Theme.mono; font.pixelSize: 16; font.weight: Font.Bold }
                PillButton { visible: serverSetup.adminCode !== "" && !adminRow.confirmNew
                             text: adminRow.reveal ? "Hide" : "Show"; outlined: true; pillHeight: 38
                             onClicked: adminRow.reveal = !adminRow.reveal }
                PillButton { visible: serverSetup.adminCode !== ""
                             text: adminRow.confirmNew ? "Make a new code" : "New code"
                             primary: adminRow.confirmNew; outlined: !adminRow.confirmNew; pillHeight: 38
                             onClicked: adminRow.confirmNew ? (serverSetup.newAdminCode(), adminRow.confirmNew = false)
                                                            : (adminRow.confirmNew = true) }
                IconButton { visible: adminRow.confirmNew; glyph: "close"; tip: "Cancel"; flat: true; size: 38
                             onClicked: adminRow.confirmNew = false }
            }
            Row_ {
                shown: serverSetup.needsAdmin
                title: "Manage this server"
                keywords: "admin code remote another computer"
                detail: "It's on another computer. Enter its admin code once to change its TVs, folders and pairing from here."
                PillButton { text: "Enter admin code"; primary: true; pillHeight: 40; enabled: !flow.active
                             onClicked: serverSetup.enterAdminCode() }
            }
            Row_ {
                id: remoteRow
                property bool confirmForget: false
                shown: !settings.connected || serverSetup.savedRemote !== ""
                title: "Server on another computer"
                keywords: "remote connect pair pin another computer forget"
                detail: remoteRow.confirmForget ? "Forget " + serverSetup.savedRemote + "? You can connect again with its PIN."
                        : serverSetup.savedRemote ? "Saved: " + serverSetup.savedRemote + ". VizGui offers it when it starts."
                        : "Use a VizGui server running on another computer, with its phone PIN."
                PillButton { visible: !remoteRow.confirmForget; text: serverSetup.savedRemote ? "Connect another" : "Connect"
                             outlined: serverSetup.savedRemote !== ""; pillHeight: 38; enabled: !flow.active
                             onClicked: serverSetup.connectRemote() }
                PillButton { visible: serverSetup.savedRemote !== ""
                             text: remoteRow.confirmForget ? "Forget it" : "Forget"
                             primary: remoteRow.confirmForget; outlined: !remoteRow.confirmForget; pillHeight: 38
                             onClicked: remoteRow.confirmForget ? (serverSetup.forgetRemote(), remoteRow.confirmForget = false)
                                                                : (remoteRow.confirmForget = true) }
                IconButton { visible: remoteRow.confirmForget; glyph: "close"; tip: "Cancel"; flat: true; size: 38
                             onClicked: remoteRow.confirmForget = false }
            }
            DataRows { section: "background" }
        }

        Section {
            id: playbackSection
            glyph: "play"
            title: "Playback"
            DataRows { section: "playback" }
        }

        Section {
            id: librarySection
            glyph: "layers"
            title: "Library"
            DataRows { section: "library" }
            Row_ {
                title: "Rescan the library"
                keywords: "refresh scan new files"
                detail: "Look for new and removed files now instead of waiting."
                PillButton { text: library.scanning ? "Scanning…" : "Rescan"; enabled: !library.scanning; pillHeight: 40
                             onClicked: library.refresh() }
            }
        }

        Section {
            id: peopleSection
            glyph: "person"
            title: "People"
            keywords: "profiles users who watching family history separate name color add remove switch"
            available: people.supported
            PeopleList { Layout.fillWidth: true; visible: peopleSection.full }
        }

        Section {
            id: appearance
            glyph: "sun"
            title: "Appearance"
            DataRows { section: "appearance" }
            Row_ {
                id: classicRow
                property bool confirm: false
                title: "Classic interface"
                keywords: "old previous window switch"
                detail: confirm ? "VizGui restarts in the classic window. Switch back in its Setup → Appearance."
                                : "The previous VizGui window, with every setting in one Setup dialog."
                PillButton { text: classicRow.confirm ? "Restart in classic" : "Switch to classic"
                             primary: classicRow.confirm; pillHeight: 40
                             onClicked: classicRow.confirm ? settings.useClassic() : (classicRow.confirm = true) }
                IconButton { visible: classicRow.confirm; glyph: "close"; tip: "Cancel"; flat: true; size: 40
                             onClicked: classicRow.confirm = false }
            }
        }

        Section {
            id: keysSection
            objectName: "keysSection"
            glyph: "keyboard"
            title: "Keys"
            keywords: "keyboard keybinds shortcuts hotkeys bindings"
            Row_ {
                title: "What each key does"
                detail: keys.said || "Click a key, then press the new one. Backspace: no key. Esc: leave it as it is."
                PillButton { visible: keys.anyChanged; text: "Reset all"; outlined: true; pillHeight: 40; onClicked: keys.resetAll() }
            }
            Repeater {
                model: keys.count            // (the rows stay, so the one that's clicked keeps the keyboard)
                delegate: Row_ {
                    id: bind
                    required property int index
                    readonly property var modelData: keys.rows[index]
                    title: modelData.title
                    keywords: modelData.group + " key"
                    IconButton { visible: bind.modelData.changed; glyph: "undo"; tip: "Reset " + bind.modelData.title; flat: true; size: 36
                                 onClicked: keys.reset(bind.modelData.id) }
                    AbstractButton {
                        id: cap
                        objectName: "keyCap-" + bind.modelData.id
                        focusPolicy: Qt.StrongFocus
                        hoverEnabled: true
                        implicitWidth: Math.max(110, face.implicitWidth); implicitHeight: 34
                        Accessible.name: bind.modelData.title + ": " + (bind.modelData.key || "no key") + ". Change it"
                        onClicked: { forceActiveFocus(); keys.capture(bind.modelData.id) }
                        onActiveFocusChanged: if (!activeFocus && bind.modelData.capturing) keys.cancel()
                        Keys.onPressed: event => {
                            if (!bind.modelData.capturing) return
                            keys.press(event.key, event.modifiers)
                            event.accepted = true
                        }
                        contentItem: KeyCap { id: face; lit: bind.modelData.capturing || cap.hovered || cap.visualFocus
                                              text: bind.modelData.capturing ? "Press a key…" : bind.modelData.key || "No key" }
                    }
                }
            }
        }

        Section {
            id: about
            glyph: "info"
            Layout.bottomMargin: 24
            title: "About"
            Row_ {
                title: "VizGui " + settings.version
                keywords: "version diagnostics logs report bug test connection"
                detail: "Test connection checks every TV and folder; the report is for bug reports."
                PillButton { text: "Diagnostics"; pillHeight: 40; onClicked: diagnostics.show() }
            }
            DataRows { section: "about" }
        }
    }
}
}
