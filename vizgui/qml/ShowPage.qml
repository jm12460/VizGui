import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

Flickable {
    id: page
    signal back()
    signal openShows()
    signal openNowPlaying()
    signal openFiles()
    readonly property var show: library.currentShow
    property int seasonIndex: 0
    contentHeight: column.implicitHeight
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.vertical: ScrollBar {}

    // Open on the season holding the next episode. (The same show, brought
    // up to date after playing, stays where they were looking.)
    property int opened: -1
    onShowChanged: {
        if (show.opened === opened && season.episodes.length) return
        opened = show.opened === undefined ? -1 : show.opened
        seasonIndex = 0
        const seasons = show.seasons || []
        for (let i = 0; i < seasons.length; i++)
            if (seasons[i].season === show.nextSeason) seasonIndex = i
        contentY = 0
    }
    readonly property var season: (show.seasons || [])[seasonIndex] || ({ episodes: [] })

    ColumnLayout {
        id: column
        width: page.width
        spacing: 24

        RowLayout {
            spacing: 12
            IconButton { glyph: "chevronLeft"; tip: "Back"; onClicked: page.back() }
            Text { textFormat: Text.PlainText;
                text: "Shows"
                color: crumb.containsMouse ? Theme.text : Theme.textDim
                font.family: Theme.font; font.pixelSize: 14
                MouseArea { id: crumb; anchors.fill: parent; hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor; onClicked: page.openShows() }
            }
            Text { textFormat: Text.PlainText; text: "/"; color: Theme.textFaint; font.family: Theme.font; font.pixelSize: 14 }
            Text { textFormat: Text.PlainText; Layout.fillWidth: true; elide: Text.ElideRight; text: page.show.title || ""; color: Theme.text; font.family: Theme.font; font.pixelSize: 14; font.weight: Font.Bold }
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 28
            Poster {
                Layout.alignment: Qt.AlignBottom
                width: 180; height: 270
                radius: 16
                source: page.show.art || ""
                title: page.show.title || ""
            }
            ColumnLayout {
                Layout.fillWidth: true
                Layout.alignment: Qt.AlignBottom
                spacing: 12
                Text { textFormat: Text.PlainText;
                    visible: !!page.show.source
                    Layout.fillWidth: true; elide: Text.ElideRight
                    text: ("TV series · " + (page.show.source || "")).toUpperCase()
                    color: Theme.textDim; font.family: Theme.font; font.pixelSize: 12
                    font.weight: Font.Bold; font.letterSpacing: 1.6
                }
                Text { textFormat: Text.PlainText;
                    Layout.fillWidth: true
                    text: page.show.title || (library.loading ? "" : "Loading…")
                    wrapMode: Text.WordWrap
                    color: Theme.text; font.family: Theme.font; font.pixelSize: 54
                    font.weight: Font.ExtraBold; font.letterSpacing: -1.5
                }
                Text { textFormat: Text.PlainText;
                    Layout.fillWidth: true; elide: Text.ElideRight
                    text: [page.show.year ? String(page.show.year) : "",
                           (page.show.seasons || []).length + ((page.show.seasons || []).length === 1 ? " season" : " seasons"),
                           page.show.total ? page.show.watched + " of " + page.show.total + " watched" : ""]
                          .filter(s => s).join("   ·   ")
                    color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 14
                }
                Text { textFormat: Text.PlainText;
                    visible: !!page.show.overview
                    Layout.fillWidth: true
                    Layout.maximumWidth: 640
                    text: page.show.overview || ""
                    wrapMode: Text.WordWrap
                    maximumLineCount: 4
                    elide: Text.ElideRight
                    color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 15; lineHeight: 1.3
                }
                Flow {                                // no room beside each other: the next line
                    id: buttons
                    Layout.fillWidth: true
                    Layout.topMargin: 4
                    spacing: 10
                    PillButton {
                        visible: !!page.show.nextPath
                        primary: true; glyph: "play"; pillHeight: 52
                        width: Math.min(implicitWidth, buttons.width)
                        text: (page.show.nextResume ? "Resume " : "Play ") + (page.show.nextLabel || "")
                        onClicked: { playback.goOn(page.show.nextPath, page.show.nextResume); page.openNowPlaying() }
                    }
                    PillButton { visible: (page.show.nextResume || 0) > 0; text: "Start over"; pillHeight: 52
                                 onClicked: { playback.play(page.show.nextPath, 0); page.openNowPlaying() } }
                    PillButton { text: "Open folder"; glyph: "folder"; pillHeight: 52; onClicked: page.openFiles() }
                    PillButton { text: "Rename"; outlined: true; pillHeight: 52; visible: !renaming.visible
                                 onClicked: renaming.visible = true }
                }
                RenameRow {
                    id: renaming
                    visible: false
                    Layout.fillWidth: true
                    kind: "show"; key: page.show.key || ""; title: page.show.title || ""
                    year: page.show.year || 0; custom: !!page.show.custom
                    onDone: visible = false
                }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 18
            Text { textFormat: Text.PlainText; text: "Episodes"; color: Theme.text; font.family: Theme.font; font.pixelSize: 20; font.weight: Font.ExtraBold }
            Glass {
                visible: (page.show.seasons || []).length > 1
                radius: 22
                implicitHeight: seasonList.implicitHeight + 8
                implicitWidth: seasonList.width + 8
                Flow {                                    // many seasons go on in the next line
                    id: seasonList
                    x: 4; y: 4
                    width: {
                        let all = -spacing
                        for (let i = 0; i < seasonPills.count; i++) all += (seasonPills.itemAt(i)?.width ?? 0) + spacing
                        return Math.max(0, Math.min(all, page.width - 300))
                    }
                    spacing: 2
                    Repeater {
                        id: seasonPills
                        model: page.show.seasons || []
                        AbstractButton {
                            id: pill
                            required property var modelData
                            required property int index
                            readonly property bool active: index === page.seasonIndex
                            height: 36
                            width: pillText.implicitWidth + 28
                            hoverEnabled: true
                            Accessible.name: modelData.label
                            onClicked: page.seasonIndex = index
                            background: Rectangle { radius: 18; color: pill.active ? "white" : pill.hovered ? Theme.hover : "transparent" }
                            contentItem: Text { textFormat: Text.PlainText; id: pillText; text: pill.modelData.label
                                                color: pill.active ? Theme.ground : Theme.textSoft
                                                font.family: Theme.font; font.pixelSize: 13; font.weight: Font.Bold
                                                horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                        }
                    }
                }
            }
            Item { Layout.fillWidth: true }
            Text { textFormat: Text.PlainText; text: page.season.total ? page.season.total + " episodes · " + page.season.watched + " watched" : ""
                   color: Theme.textDim; font.family: Theme.font; font.pixelSize: 13 }
        }

        GridLayout {
            Layout.fillWidth: true
            Layout.bottomMargin: 24
            columns: Math.max(1, Math.floor((page.width + 12) / 392))
            columnSpacing: 12
            rowSpacing: 12
            Repeater {
                model: page.season.episodes
                delegate: Glass {
                    id: ep
                    required property var modelData
                    // Click a card with a description to read all of it.
                    property bool open: false
                    readonly property bool hasText: !!ep.modelData.overview
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    implicitHeight: Math.max(88, info.implicitHeight + 20)
                    radius: 16
                    border.color: epArea.containsMouse ? Qt.rgba(1, 1, 1, 0.3) : Theme.panelBorder
                    MouseArea { id: epArea; anchors.fill: parent; hoverEnabled: true
                                cursorShape: ep.hasText ? Qt.PointingHandCursor : Qt.ArrowCursor
                                onClicked: if (ep.hasText) ep.open = !ep.open }
                    RowLayout {
                        anchors.fill: parent
                        anchors.margins: 10
                        spacing: 14
                        Rectangle {
                            Layout.alignment: Qt.AlignTop
                            width: 120; height: 68; radius: 10; color: Theme.subtle; clip: true
                            Text { textFormat: Text.PlainText; anchors.centerIn: parent; visible: !frame.hasFrame; text: ep.modelData.number
                                   color: Theme.textFaint; font.family: Theme.font; font.pixelSize: 20; font.weight: Font.ExtraBold }
                            // A frame from the file, grabbed the first time the row shows.
                            Image {
                                id: frame
                                readonly property bool hasFrame: status === Image.Ready && implicitWidth > 1
                                anchors.fill: parent
                                source: ep.modelData.still || ""
                                asynchronous: true
                                cache: true
                                fillMode: Image.PreserveAspectCrop
                                sourceSize: Qt.size(240, 136)
                                visible: hasFrame
                                opacity: hasFrame ? 1 : 0
                                Behavior on opacity { NumberAnimation { duration: 160 } }
                            }
                            Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 4; color: Qt.rgba(0, 0, 0, 0.3)
                                Rectangle { height: 4; width: parent.width * ep.modelData.progress; color: Theme.accent } }
                        }
                        ColumnLayout {
                            id: info
                            Layout.fillWidth: true
                            Layout.alignment: ep.hasText ? Qt.AlignTop : Qt.AlignVCenter
                            spacing: 4
                            Text { textFormat: Text.PlainText; Layout.fillWidth: true; elide: Text.ElideRight
                                   text: (ep.modelData.number ? ep.modelData.number + " · " : "") + ep.modelData.title
                                   color: Theme.text; font.family: Theme.font; font.pixelSize: 15; font.weight: Font.Bold }
                            Text { textFormat: Text.PlainText; Layout.fillWidth: true; elide: Text.ElideRight
                                   visible: text !== ""
                                   text: [ep.modelData.length, ep.modelData.state].filter(s => s).join(" · ")
                                   color: Theme.textDim; font.family: Theme.font; font.pixelSize: 13 }
                            Text { textFormat: Text.PlainText; objectName: "episodeOverview"; Layout.fillWidth: true
                                   visible: ep.hasText
                                   text: ep.modelData.overview || ""
                                   wrapMode: Text.WordWrap
                                   maximumLineCount: ep.open ? 40 : 2
                                   elide: Text.ElideRight
                                   color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 13; lineHeight: 1.2 }
                        }
                        // A partly watched episode: resume it, or play it from the start.
                        IconButton {
                            visible: (ep.modelData.resume || 0) > 0
                            glyph: "restart"; iconSize: 16; flat: true
                            tip: "Play " + ep.modelData.title + " from the start"
                            onClicked: { playback.play(ep.modelData.path, 0); page.openNowPlaying() }
                        }
                        IconButton {
                            glyph: "play"; iconSize: 16
                            tip: ((ep.modelData.resume || 0) > 0 ? "Resume " : "Play ") + ep.modelData.title
                            onClicked: { playback.goOn(ep.modelData.path, ep.modelData.resume); page.openNowPlaying() }
                        }
                    }
                }
            }
        }
    }
}
