import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

// "Resume King of the Hill · S5 E5 from 8:12?" for a file picked from a
// folder or search that has a saved position.
Popup {
    id: dialog
    property string path
    property int position
    property string name
    modal: true
    focus: true
    anchors.centerIn: Overlay.overlay
    width: Math.min(480, parent ? parent.width - 64 : 480)
    padding: 24
    background: Glass { strong: true; radius: 22 }
    Connections {
        target: playback
        function onResumeOffer(path, position, name) {
            dialog.path = path; dialog.position = position; dialog.name = name; dialog.open()
        }
        function onResumeOver() { dialog.close() }
    }
    function startOver() { close(); playback.play(path, 0); window.go("nowplaying") }
    function resume() { close(); playback.goOn(path, position); window.go("nowplaying") }
    contentItem: ColumnLayout {
        spacing: 16
        Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: "Resume where you left off?"; color: Theme.text; wrapMode: Text.WordWrap
               font.family: Theme.font; font.pixelSize: 20; font.weight: Font.ExtraBold }
        Text { textFormat: Text.PlainText; Layout.fillWidth: true; wrapMode: Text.WordWrap; color: Theme.textSoft
               font.family: Theme.font; font.pixelSize: 14
               text: dialog.name + " has a saved position at " + playback.formatTime(dialog.position) + "." }
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            Item { Layout.fillWidth: true }
            PillButton { text: "Cancel"; outlined: true; pillHeight: 44; onClicked: dialog.close() }
            PillButton { text: "Start over"; pillHeight: 44; onClicked: dialog.startOver() }
            PillButton { text: "Resume"; primary: true; glyph: "play"; pillHeight: 44; onClicked: dialog.resume() }
        }
    }
}
