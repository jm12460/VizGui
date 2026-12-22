import QtQuick
import QtQuick.Layouts
import "."

// This computer's media folders (standalone): add with the folder picker,
// remove, browse. Network shares open the classic window's share form.
ColumnLayout {
    id: list
    property bool compact: false          // first-run: no Browse / Remove
    signal browse(int source)
    spacing: 12

    Repeater {
        model: setup.sources
        delegate: RowLayout {
            id: row
            required property var modelData
            required property int index
            property bool confirmRemove: false
            Layout.fillWidth: true
            spacing: 10
            Icon { name: "folder"; size: 20; color: "#7aa7ff" }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 2
                Text { Layout.fillWidth: true; text: row.modelData.name; elide: Text.ElideRight
                       color: Theme.text; font.family: Theme.font; font.pixelSize: 15; font.weight: Font.Bold }
                Text { Layout.fillWidth: true; text: row.modelData.detail; elide: Text.ElideMiddle
                       color: Theme.textDim; font.family: Theme.mono; font.pixelSize: 12 }
            }
            PillButton { visible: !list.compact && !row.confirmRemove; text: "Browse"; pillHeight: 38
                         onClicked: list.browse(row.index) }
            PillButton { visible: !list.compact
                         text: row.confirmRemove ? "Remove " + row.modelData.name + "?" : "Remove"
                         outlined: !row.confirmRemove; pillHeight: 38; enabled: !setup.busy
                         onClicked: row.confirmRemove ? setup.removeFolder(row.index) : (row.confirmRemove = true) }
            IconButton { visible: row.confirmRemove; glyph: "close"; tip: "Cancel"; flat: true; size: 38
                         onClicked: row.confirmRemove = false }
        }
    }
    Text {
        visible: setup.loaded && setup.sources.length === 0
        text: "No media folders yet."
        color: Theme.textDim; font.family: Theme.font; font.pixelSize: 14
    }
    RowLayout {
        Layout.fillWidth: true
        spacing: 10
        PillButton { text: "Add a folder"; glyph: "folder"; primary: list.compact; pillHeight: 42
                     enabled: !setup.busy; onClicked: setup.chooseFolder() }
        PillButton { text: "Network share"; outlined: true; pillHeight: 42; onClicked: settings.openSetup("sources") }
        Item { Layout.fillWidth: true }
    }
}
