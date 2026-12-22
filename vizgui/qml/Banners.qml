import QtQuick
import QtQuick.Layouts
import "."

// Problems and offers at the top of the window, until handled: an update,
// interrupted playback, missing tools, a reset watch history.
ColumnLayout {
    spacing: 10
    visible: notices.banners.length > 0
    Repeater {
        model: notices.banners
        delegate: Rectangle {
            id: banner
            required property var modelData
            readonly property color tint: Theme.tone(modelData.tone)
            Layout.fillWidth: true
            implicitHeight: row.implicitHeight + 28
            radius: 16
            color: Qt.rgba(tint.r * 0.35, tint.g * 0.35, tint.b * 0.35, 0.55)
            border.color: Qt.rgba(tint.r, tint.g, tint.b, 0.45)
            Accessible.role: Accessible.AlertMessage
            Accessible.name: modelData.title + ". " + modelData.body
            RowLayout {
                id: row
                anchors.fill: parent
                anchors.margins: 14
                anchors.leftMargin: 16
                spacing: 14
                Icon {
                    Layout.alignment: Qt.AlignTop
                    name: banner.modelData.tone === "error" ? "error" : banner.modelData.tone === "warn" ? "warn"
                        : banner.modelData.tone === "ok" ? "check" : "info"
                    color: banner.tint; size: 20
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: banner.modelData.title; wrapMode: Text.WordWrap
                           color: Theme.text; font.family: Theme.font; font.pixelSize: 15; font.weight: Font.ExtraBold }
                    Text { textFormat: Text.PlainText; Layout.fillWidth: true; visible: text !== ""; text: banner.modelData.body
                           wrapMode: Text.WordWrap; color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 13 }
                }
                Repeater {
                    model: banner.modelData.actions
                    delegate: PillButton {
                        required property var modelData
                        text: modelData.label
                        primary: modelData.primary
                        pillHeight: 38
                        onClicked: notices.act(banner.modelData.id, modelData.id)
                    }
                }
            }
        }
    }
}
