import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

Flickable {
    id: page
    signal back()
    property var upNext: []
    contentHeight: column.implicitHeight
    clip: true
    boundsBehavior: Flickable.StopAtBounds

    ColumnLayout {
        id: column
        width: page.width
        spacing: 24

        PillButton { text: playback.showTitle || "Back"; glyph: "chevronLeft"; pillHeight: 44; onClicked: page.back() }

        RowLayout {
            Layout.fillWidth: true
            spacing: 24
            NowArt { width: 300; height: 169; radius: 18; iconSize: 40 }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 10
                Text { textFormat: Text.PlainText;
                    Layout.fillWidth: true
                    visible: text !== ""
                    text: playback.episodeTitle ? [playback.showTitle, playback.episodeLabel].filter(s => s).join(" · ")
                                                : playback.episodeLabel
                    color: Theme.accentSoft; font.family: Theme.font; font.pixelSize: 14; font.weight: Font.Bold
                    elide: Text.ElideRight
                }
                Text { textFormat: Text.PlainText;
                    Layout.fillWidth: true
                    text: playback.hasMedia ? (playback.episodeTitle || playback.showTitle || playback.line)
                                            : playback.nothingText
                    wrapMode: Text.WordWrap
                    color: Theme.text; font.family: Theme.font; font.pixelSize: 46
                    font.weight: Font.ExtraBold; font.letterSpacing: -1.2
                }
                RowLayout {
                    spacing: 8
                    StatusDot { tone: playback.statusTone }
                    Text { textFormat: Text.PlainText; text: playback.statusText + (people.watcher && playback.hasMedia ? " · for " + people.watcher : "")
                           color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 14 }
                }
                Repeater {
                    model: playback.elsewhere
                    delegate: Text { textFormat: Text.PlainText; required property string modelData
                                     Layout.fillWidth: true; text: modelData; elide: Text.ElideRight
                                     color: Theme.textDim; font.family: Theme.font; font.pixelSize: 13 }
                }
            }
        }

        ColumnLayout {
            visible: page.upNext.length > 0
            Layout.fillWidth: true
            spacing: 10
            RowLayout {
                Layout.fillWidth: true
                Text { textFormat: Text.PlainText; text: "Up next"; color: Theme.text; font.family: Theme.font; font.pixelSize: 16; font.weight: Font.ExtraBold }
                Item { Layout.fillWidth: true }
                Text { textFormat: Text.PlainText; text: "Autoplay"; color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 13; font.weight: Font.Bold }
                Toggle { checked: playback.autoNext; label: "Autoplay next episode"; onToggled: playback.setAutoNext(checked) }
            }
            Repeater {
                model: page.upNext
                delegate: AbstractButton {
                    id: row
                    required property var modelData
                    Layout.fillWidth: true
                    implicitHeight: 64
                    hoverEnabled: true
                    Accessible.name: "Play " + modelData.title
                    onClicked: playback.goOn(modelData.path, modelData.resume)
                    background: Glass { radius: 14; border.color: row.hovered ? Qt.rgba(1, 1, 1, 0.3) : Theme.panelBorder }
                    contentItem: RowLayout {
                        spacing: 14
                        Rectangle { Layout.leftMargin: 8; width: 84; height: 47; radius: 8; color: Theme.subtle
                            Text { textFormat: Text.PlainText; anchors.centerIn: parent; text: row.modelData.number ? "E" + row.modelData.number : ""; color: Theme.textFaint
                                   font.family: Theme.font; font.pixelSize: 14; font.weight: Font.ExtraBold } }
                        Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: row.modelData.title; color: Theme.text; elide: Text.ElideRight
                               font.family: Theme.font; font.pixelSize: 14; font.weight: Font.Bold }
                        Text { textFormat: Text.PlainText; Layout.rightMargin: 14; text: row.modelData.state || row.modelData.length; color: Theme.textDim
                               font.family: Theme.font; font.pixelSize: 13 }
                    }
                }
            }
        }
    }
}
