import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

ApplicationWindow {
    id: window
    width: 1280
    height: 860
    minimumWidth: 720
    minimumHeight: 560
    visible: true
    title: playback.mode === "connected" ? "VizGui — Connected" : "VizGui"
    color: Theme.ground

    property string page: "home"
    property var trail: []
    readonly property bool narrow: width < 1000
    readonly property var upNext: library.upNext
    Binding { target: library; property: "playingPath"; value: playback.filePath }

    // Empty Shows / Movies → Settings, scrolled to Media sources (this
    // computer's, or the connected server's).
    function openMediaSources() {
        go("settings")
        Qt.callLater(() => settingsPage.scrollTo(1))
    }
    function go(next) {
        if (next === page) return
        trail.push(page)
        page = next
    }
    // Back from a show returns to where it was opened (the Shows grid or
    // Home); from Now playing, to the page before it.
    function back() { page = trail.length ? trail.pop() : "home" }
    function openShow(key) { library.openShow(key); go("show") }
    function openMovie(key) { library.openMovie(key); go("movie") }
    function openFolder(source, folder) { files.open(source, folder || ""); go("files") }

    // An explicit arrow everywhere: on Hyprland the pointer vanished over
    // any part of the window that didn't set a cursor of its own.
    HoverHandler { cursorShape: Qt.ArrowCursor }

    // The keys (qmlbridge/keybinds.py). One that writes or moves isn't ours
    // while someone types or a menu is open.
    readonly property bool typing: activeFocusItem !== null && activeFocusItem.cursorPosition !== undefined
    // (Every popup but the remote's takes the focus; a tooltip doesn't.)
    readonly property bool menuOpen: {
        for (let i = activeFocusItem; i; i = i.parent) if (i === Overlay.overlay) return true
        return false
    }
    readonly property bool tabbed: activeFocusItem !== null && activeFocusItem.visualFocus === true
    function listens(key) {
        if (keys.capturing || appState.firstRun) return false
        if (key.id === "leave" && !typing && page === "home" && visibility !== Window.FullScreen) return false
        if (key.sequence === "Esc") return !menuOpen
        if (key.bare && typing) return false
        return !(key.moving && (menuOpen || tabbed))
    }
    property int sizeBefore: Window.AutomaticVisibility
    function fullScreen(on) {
        if (on) { sizeBefore = visibility; visibility = Window.FullScreen }
        else visibility = sizeBefore === Window.Maximized ? Window.Maximized : Window.Windowed
    }
    function choose(tracks, which, what) {
        if (!playback.hasMedia) return statusFeed.toast("info", "Nothing is playing")
        if (!tracks.length) return statusFeed.toast("info", what)
        go("nowplaying")
        Qt.callLater(() => dock.choose(which))
    }
    function press(action) {
        switch (action) {
        case "play": if (playback.canPause) playback.transport("playpause"); break
        case "next": case "prev": playback.transport(action); break
        case "stop": if (playback.hasMedia && playback.canStop) playback.transport("stop"); break
        case "back": playback.nudge(-10); break
        case "forward": playback.nudge(10); break
        case "back_far": playback.nudge(-60); break
        case "forward_far": playback.nudge(60); break
        case "volup": case "voldown": case "mute": if (playback.volumeKeys) playback.sendKey(action); break
        case "tv_up": case "tv_down": case "tv_left": case "tv_right": case "tv_ok": case "tv_back":
            if (playback.tvKeys) playback.sendKey(action.slice(3))
            else statusFeed.toast("info", "These keys need a paired TV remote (Settings → TVs)")
            break
        case "subtitles": choose(playback.subtitleTracks, action, "No subtitles to choose here"); break
        case "audio": choose(playback.audioTracks, action, "There's only one audio track"); break
        case "screen": topBar.chooseScreen(); break
        case "search": case "files": case "settings": go(action); break
        case "fullscreen": fullScreen(visibility !== Window.FullScreen); break
        case "leave":
            if (typing) backdrop.forceActiveFocus()
            else if (visibility === Window.FullScreen) fullScreen(false)
            else back()
            break
        case "help": keysHelp.open(); break
        }
    }
    Instantiator {
        model: keys.sequences
        delegate: Shortcut {
            required property var modelData
            sequence: modelData.sequence
            autoRepeat: modelData.repeat
            enabled: window.listens(modelData)
            onActivated: window.press(modelData.id)
        }
    }
    // Enter presses the button the Tab key went to. Qt does that itself on some
    // desktops, but not on Windows.
    Shortcut {
        sequences: ["Return", "Enter"]
        enabled: window.tabbed && !keys.capturing && !window.menuOpen && window.activeFocusItem instanceof AbstractButton
        onActivated: window.activeFocusItem.click()
    }
    // With another key for Back, Esc still leaves a text field.
    Shortcut {
        sequence: "Esc"
        enabled: keys.backMoved && !keys.capturing && !window.menuOpen && window.typing
        onActivated: backdrop.forceActiveFocus()
    }
    KeysHelp { id: keysHelp; onChange: { window.go("settings"); settingsPage.showKeys() } }

    // A show's page (and what's playing from it) glows in its poster's color.
    Binding {
        target: Theme
        property: "glowA"
        value: window.page === "movie" && library.currentMovie.tint ? library.currentMovie.tint
             : (window.page === "show" || window.page === "nowplaying") && library.currentShow.tint
               ? library.currentShow.tint : "#c2410c"
    }

    Backdrop {
        id: backdrop
        anchors.fill: parent
        TapHandler { onTapped: backdrop.forceActiveFocus() }       // (away from a text field or the remote)
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 0

        TopBar {
            id: topBar
            Layout.fillWidth: true
            Layout.leftMargin: 32; Layout.rightMargin: 32; Layout.topMargin: 24
            current: window.page === "nowplaying" || window.page === "show" ? "shows"
                   : window.page === "movie" ? "movies" : window.page
            onNavigate: p => window.go(p)
        }

        Banners {
            Layout.fillWidth: true
            Layout.leftMargin: 32; Layout.rightMargin: 32; Layout.topMargin: 20
        }

        RowLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.margins: 32
            Layout.topMargin: 24; Layout.bottomMargin: 24
            spacing: 24

            StackLayout {
                Layout.fillWidth: true
                Layout.fillHeight: true
                currentIndex: ["home", "shows", "movies", "files", "search", "settings", "nowplaying", "show", "movie"].indexOf(window.page)

                HomePage {
                    onOpenShow: key => window.openShow(key)
                    onOpenMovie: key => window.openMovie(key)
                    onOpenNowPlaying: window.go("nowplaying")
                }
                LibraryGridPage {
                    objectName: "showsGrid"
                    heading: "Shows"; noun: "show"; items: library.shows
                    emptyText: "No shows yet. Add a TV folder in Settings."
                    onOpenShow: key => window.openShow(key)
                    onAddFolder: window.openMediaSources()
                }
                LibraryGridPage { items: library.movies; onOpenMovie: key => window.openMovie(key)
                                  onAddFolder: window.openMediaSources() }
                FilesPage { onBack: window.back(); onOpenNowPlaying: window.go("nowplaying") }
                SearchPage {
                    onOpenShow: key => window.openShow(key)
                    onOpenMovie: key => window.openMovie(key)
                    onOpenFolder: (source, folder) => window.openFolder(source, folder)
                    onOpenNowPlaying: window.go("nowplaying")
                }
                SettingsPage { id: settingsPage; onBrowse: source => window.openFolder(source, "") }
                NowPlayingPage { onBack: window.back(); upNext: window.upNext }
                ShowPage {
                    onBack: window.back()
                    onOpenShows: window.go("shows")
                    onOpenNowPlaying: window.go("nowplaying")
                    onOpenFiles: library.currentShow.folderRel !== undefined && library.currentShow.folderRel !== null
                                 ? window.openFolder(library.currentShow.src, library.currentShow.folderRel)
                                 : window.go("files")
                }
                MoviePage {
                    onBack: window.back()
                    onOpenMovies: window.go("movies")
                    onOpenNowPlaying: window.go("nowplaying")
                    onOpenFolder: (source, folder) => window.openFolder(source, folder)
                }
            }

            // The rail scrolls instead of forcing a taller window.
            Flickable {
                visible: !window.narrow
                Layout.preferredWidth: 300
                Layout.maximumWidth: 300
                Layout.fillHeight: true
                contentHeight: rail.implicitHeight
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                ColumnLayout {
                    id: rail
                    width: parent.width
                    spacing: 16
                    RemotePanel { Layout.fillWidth: true }
                    StatusCard { Layout.fillWidth: true; onOpenHistory: historyPopup.open() }
                    UpNextCard { Layout.fillWidth: true; items: window.page === "nowplaying" ? [] : window.upNext }
                }
            }
        }

        PlayerBar {
            Layout.fillWidth: true
            visible: window.page !== "nowplaying"
            onOpenNowPlaying: window.go("nowplaying")
        }
        NowPlayingDock {
            id: dock
            Layout.fillWidth: true
            visible: window.page === "nowplaying"
        }
    }

    // Narrow window: the remote opens from a button instead of the side rail.
    IconButton {
        visible: window.narrow
        z: 5
        glyph: "remote"
        tip: "Remote"
        accent: remotePopup.opened
        anchors.right: parent.right; anchors.rightMargin: 24
        anchors.bottom: parent.bottom; anchors.bottomMargin: (window.page === "nowplaying" ? 250 : 100)
        onClicked: remotePopup.opened ? remotePopup.close() : remotePopup.open()
    }
    Popup {
        id: remotePopup
        x: window.width - width - 24
        y: window.height - height - (window.page === "nowplaying" ? 310 : 160)
        padding: 0
        background: Item {}
        RemotePanel { width: 300 }
    }

    ResumeDialog {}
    WhoDialog {}
    InUseDialog {}
    // Someone else sits here now: an open show or movie would be the last one's.
    Connections {
        target: people
        function onSwitched() { if (window.page === "show" || window.page === "movie") { window.trail = []; window.page = "home" } }
    }
    FlowWindow { transientParent: window }
    DiagnosticsWindow { transientParent: window }
    Connections { target: playback; function onPlayStarted() { window.go("nowplaying") } }

    Popup {
        id: historyPopup
        anchors.centerIn: Overlay.overlay
        width: Math.min(560, window.width - 64)
        height: Math.min(520, window.height - 120)
        modal: true
        focus: true
        padding: 20
        background: Glass { strong: true; radius: 22 }
        contentItem: ColumnLayout {
            spacing: 12
            RowLayout {
                Text { textFormat: Text.PlainText; text: "Status history"; color: Theme.text; font.family: Theme.font; font.pixelSize: 18; font.weight: Font.ExtraBold }
                Item { Layout.fillWidth: true }
                PillButton { text: "Copy log"; pillHeight: 36; onClicked: statusFeed.copyLog() }
                IconButton { glyph: "close"; tip: "Close"; flat: true; onClicked: historyPopup.close() }
            }
            ListView {
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                model: statusFeed.events
                delegate: RowLayout {
                    required property var modelData
                    width: ListView.view.width
                    spacing: 10
                    Icon { Layout.alignment: Qt.AlignTop; Layout.topMargin: 10; size: 16
                           name: modelData.tone === "ok" ? "check" : modelData.tone === "info" ? "info" : modelData.tone
                           color: Theme.tone(modelData.tone) }
                    Text { textFormat: Text.PlainText; Layout.fillWidth: true; Layout.topMargin: 9; Layout.bottomMargin: 9; text: modelData.text
                           wrapMode: Text.WordWrap; color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 13 }
                    Text { textFormat: Text.PlainText; Layout.alignment: Qt.AlignTop; Layout.topMargin: 10; text: modelData.time
                           color: Theme.textFaint; font.family: Theme.font; font.pixelSize: 11 }
                }
                Text { textFormat: Text.PlainText; anchors.centerIn: parent; visible: statusFeed.events.length === 0; text: "Nothing has happened yet."
                       color: Theme.textDim; font.family: Theme.font; font.pixelSize: 13 }
            }
        }
    }

    // First run: the setup steps cover the window until done or skipped.
    Loader {
        anchors.fill: parent
        z: 20
        active: appState.firstRun
        sourceComponent: FirstRun {
            onFinished: { appState.finishFirstRun(); library.reload(); window.page = "home" }
        }
    }

    // Brief confirmations in the corner.
    Glass {
        id: toast
        property string text: ""
        property string tone: "ok"
        strong: true
        radius: 14
        z: 10
        opacity: 0
        visible: opacity > 0
        anchors.horizontalCenter: parent.horizontalCenter
        y: 88
        implicitWidth: toastRow.implicitWidth + 32
        implicitHeight: 46
        RowLayout {
            id: toastRow
            anchors.centerIn: parent
            spacing: 10
            Icon { name: toast.tone === "ok" ? "check" : "info"; color: Theme.tone(toast.tone); size: 18 }
            Text { textFormat: Text.PlainText; text: toast.text; color: Theme.text; font.family: Theme.font; font.pixelSize: 14; font.weight: Font.Bold }
        }
        Behavior on opacity { NumberAnimation { duration: 180 } }
        Timer { id: toastTimer; interval: 3500; onTriggered: toast.opacity = 0 }
        Connections {
            target: statusFeed
            function onToast(tone, text) { toast.tone = tone; toast.text = text; toast.opacity = 1; toastTimer.restart() }
        }
    }
}
