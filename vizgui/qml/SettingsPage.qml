import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

Flickable {
    id: page
    contentHeight: column.implicitHeight
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.vertical: ScrollBar {}

    component Row_: RowLayout {
        id: r
        property string title
        property string detail
        default property alias control: holder.data
        Layout.fillWidth: true
        spacing: 16
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 2
            Text { text: r.title; color: Theme.text; font.family: Theme.font; font.pixelSize: 15; font.weight: Font.Bold }
            Text { Layout.fillWidth: true; text: r.detail; wrapMode: Text.WordWrap; color: Theme.textDim
                   font.family: Theme.font; font.pixelSize: 13 }
        }
        Item { id: holder; implicitWidth: childrenRect.width; implicitHeight: childrenRect.height }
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

    ColumnLayout {
        id: column
        width: page.width
        spacing: 16
        Text { Layout.bottomMargin: 8; text: "Settings"; color: Theme.text; font.family: Theme.font
               font.pixelSize: 40; font.weight: Font.ExtraBold }
        Section {
            title: "Playback"
            Row_ { title: "Play the next episode automatically"; detail: "Starts the next one when an episode ends"
                   Toggle { checked: playback.autoNext; label: "Autoplay next episode"; onToggled: on => playback.setAutoNext(on) } }
        }
        Section {
            title: "Appearance"
            Row_ { title: "Glass effects"; detail: "Soft glow and see-through panels. Turn off on slower computers."
                   Toggle { checked: Theme.glass; label: "Glass effects"; onToggled: on => appState.setGlass(on) } }
        }
        Section {
            title: "TVs, media folders, server and phone"
            Row_ { title: "Still in the classic window"
                   detail: "Pairing TVs, adding media folders, the server and phone remote haven't moved to the new interface yet. Start VizGui without --ui=qml to change them." }
        }
    }
}
