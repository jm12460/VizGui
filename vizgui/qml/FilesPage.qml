import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

// Files: pick a source, walk its folders, play a file. Rows say what each
// video was read as ("S5 E5 · High Anxiety") next to its file name.
Item {
    id: page
    signal back()
    signal openNowPlaying()
    property string filter: ""
    onVisibleChanged: if (visible) files.ensureLoaded()

    readonly property var shown: {
        const words = filter.toLowerCase().split(/\s+/).filter(w => w)
        if (!words.length) return files.entries
        return files.entries.filter(e => words.every(w => (e.name + " " + e.match).toLowerCase().indexOf(w) >= 0))
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 16

        // Sources
        Flow {
            Layout.fillWidth: true
            spacing: 10
            Repeater {
                model: files.sources
                delegate: AbstractButton {
                    id: src
                    required property var modelData
                    readonly property bool active: modelData.index === files.sourceIndex
                    implicitHeight: 52
                    implicitWidth: srcRow.implicitWidth + 28
                    hoverEnabled: true
                    Accessible.name: "Source " + modelData.name
                    onClicked: files.open(modelData.index, "")
                    background: Rectangle {
                        radius: 14
                        color: src.active ? Theme.hover : src.hovered ? Theme.subtle : Theme.panel
                        border.color: src.active ? Qt.rgba(1, 1, 1, 0.3) : Theme.panelBorder
                    }
                    contentItem: RowLayout {
                        id: srcRow
                        spacing: 10
                        StatusDot { Layout.leftMargin: 14; tone: "ok" }
                        Text { textFormat: Text.PlainText; Layout.rightMargin: 14; text: src.modelData.name; color: Theme.text
                               font.family: Theme.font; font.pixelSize: 14; font.weight: Font.ExtraBold }
                    }
                }
            }
        }

        // Back · up · path · filter
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            IconButton { glyph: "chevronLeft"; tip: "Back"; onClicked: page.back() }
            IconButton { glyph: "chevronUp"; tip: "Up one folder"; enabled: files.canGoUp; onClicked: files.goUp() }
            Flow {
                Layout.fillWidth: true
                Layout.leftMargin: 4
                spacing: 4
                Crumb { label: files.sourceName || "Source"; target: ""; last: files.crumbs.length === 0 }
                Repeater {
                    model: files.crumbs
                    delegate: RowLayout {
                        required property var modelData
                        required property int index
                        spacing: 4
                        Icon { name: "chevronRight"; size: 14; color: Theme.textFaint }
                        Crumb { label: modelData.label; target: modelData.sub; last: index === files.crumbs.length - 1 }
                    }
                }
            }
            Glass {
                radius: 20
                implicitWidth: 230
                implicitHeight: 40
                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 14; anchors.rightMargin: 10
                    spacing: 8
                    Icon { name: "search"; size: 15; color: Theme.textDim }
                    TextField {
                        id: filterField
                        Layout.fillWidth: true
                        placeholderText: "Filter this folder"
                        placeholderTextColor: Theme.textDim
                        color: Theme.text
                        font.family: Theme.font; font.pixelSize: 14
                        background: Item {}
                        onTextChanged: page.filter = text
                        Accessible.name: "Filter this folder"
                    }
                }
            }
        }

        Text { textFormat: Text.PlainText;
            visible: files.error !== ""
            text: files.error
            color: Theme.warn; font.family: Theme.font; font.pixelSize: 14
        }

        Glass {
            Layout.fillWidth: true
            Layout.fillHeight: true
            radius: 20
            clip: true

            ColumnLayout {
                anchors.fill: parent
                spacing: 0
                RowLayout {
                    Layout.fillWidth: true
                    Layout.leftMargin: 16; Layout.rightMargin: 16
                    implicitHeight: 40
                    spacing: 14
                    Text { textFormat: Text.PlainText; Layout.preferredWidth: 1; Layout.fillWidth: true; text: "File"; color: Theme.textDim
                           font.family: Theme.font; font.pixelSize: 12; font.weight: Font.Bold }
                    Text { textFormat: Text.PlainText; Layout.preferredWidth: 220; text: "Read as"; color: Theme.textDim
                           font.family: Theme.font; font.pixelSize: 12; font.weight: Font.Bold }
                    Text { textFormat: Text.PlainText; Layout.preferredWidth: 80; horizontalAlignment: Text.AlignRight; text: "Size"; color: Theme.textDim
                           font.family: Theme.font; font.pixelSize: 12; font.weight: Font.Bold }
                    Item { Layout.preferredWidth: 40 }
                }
                Rectangle { Layout.fillWidth: true; height: 1; color: Qt.rgba(1, 1, 1, 0.08) }

                ListView {
                    id: list
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    clip: true
                    boundsBehavior: Flickable.StopAtBounds
                    model: page.shown
                    ScrollBar.vertical: ScrollBar {}
                    delegate: AbstractButton {
                        id: row
                        required property var modelData
                        width: ListView.view.width
                        implicitHeight: 52
                        hoverEnabled: true
                        Accessible.name: modelData.dir ? "Folder " + modelData.name : "Play " + modelData.name
                        onClicked: modelData.dir ? files.openFolder(modelData.rel) : play()
                        function play() { playback.requestPlay(modelData.path) }
                        background: Rectangle {
                            color: row.hovered ? Qt.rgba(1, 1, 1, 0.05) : "transparent"
                            Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Qt.rgba(1, 1, 1, 0.06) }
                        }
                        contentItem: RowLayout {
                            spacing: 14
                            RowLayout {
                                Layout.leftMargin: 16
                                Layout.preferredWidth: 1
                                Layout.fillWidth: true
                                spacing: 12
                                Icon { name: row.modelData.dir ? "folder" : "play"; size: 18
                                       color: row.modelData.dir ? "#7aa7ff" : Theme.textDim }
                                Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: row.modelData.name; elide: Text.ElideMiddle
                                       color: Theme.text; font.family: row.modelData.dir ? Theme.font : Theme.mono
                                       font.pixelSize: row.modelData.dir ? 14 : 13
                                       font.weight: row.modelData.dir ? Font.Bold : Font.Normal }
                            }
                            Text { textFormat: Text.PlainText; Layout.preferredWidth: 220; text: row.modelData.match; elide: Text.ElideRight
                                   color: Theme.text; font.family: Theme.font; font.pixelSize: 14; font.weight: Font.Bold }
                            Text { textFormat: Text.PlainText; Layout.preferredWidth: 80; horizontalAlignment: Text.AlignRight; text: row.modelData.size
                                   color: Theme.textDim; font.family: Theme.mono; font.pixelSize: 12 }
                            Item {
                                Layout.preferredWidth: 40
                                Layout.rightMargin: 12
                                implicitHeight: 40
                                IconButton { anchors.centerIn: parent; visible: !row.modelData.dir; size: 38; glyph: "play"
                                             iconSize: 14; tip: "Play"; onClicked: row.play() }
                            }
                        }
                    }
                    Text { textFormat: Text.PlainText;
                        anchors.centerIn: parent
                        visible: !files.loading && list.count === 0 && files.error === ""
                        text: page.filter ? "Nothing here matches “" + page.filter + "”." : "No videos or folders here."
                        color: Theme.textDim; font.family: Theme.font; font.pixelSize: 14
                    }
                    BusyIndicator { anchors.centerIn: parent; running: files.loading; visible: running }
                }
            }
        }
    }

    component Crumb: Text { textFormat: Text.PlainText;
        id: crumb
        property string label
        property string target
        property bool last: false
        text: label
        color: last ? Theme.text : crumbArea.containsMouse ? Theme.text : Theme.textDim
        font.family: Theme.font; font.pixelSize: 15; font.weight: last ? Font.ExtraBold : Font.Normal
        padding: 6
        MouseArea { id: crumbArea; anchors.fill: parent; hoverEnabled: true; enabled: !crumb.last
                    cursorShape: Qt.PointingHandCursor; onClicked: files.openFolder(crumb.target) }
    }
}
