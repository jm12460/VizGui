import QtQuick
import QtQuick.Layouts
import "."

// Media folders and network shares: this computer's (store: setup) or a
// connected server's (store: serverSources). Both stores offer the same
// actions; shares are added and edited in the flow window.
ColumnLayout {
    id: list
    property bool compact: false          // first-run: no Browse / Edit / Remove
    property var store: setup
    readonly property bool server: store === serverSources
    // (A server's folders need its admin code first, on another computer.)
    readonly property bool canAdd: !store.busy && !flow.active && (!server || store.loaded)
    signal browse(int source)
    spacing: 12

    Repeater {
        model: list.store.sources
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
                Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: row.modelData.name; elide: Text.ElideRight
                       color: Theme.text; font.family: Theme.font; font.pixelSize: 15; font.weight: Font.Bold }
                Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: row.modelData.detail; elide: Text.ElideMiddle
                       color: Theme.textDim; font.family: Theme.mono; font.pixelSize: 12 }
            }
            PillButton { visible: !list.compact && !row.confirmRemove; text: "Browse"; pillHeight: 38
                         onClicked: list.browse(row.index) }
            PillButton { visible: !list.compact && !row.confirmRemove && row.modelData.editable === true
                         text: "Edit"; outlined: true; pillHeight: 38; enabled: !list.store.busy && !flow.active
                         onClicked: list.store.editShare(row.index) }
            PillButton { visible: !list.compact
                         text: row.confirmRemove ? "Remove " + row.modelData.name + "?" : "Remove"
                         outlined: !row.confirmRemove; pillHeight: 38; enabled: !list.store.busy
                         onClicked: row.confirmRemove ? list.store.removeFolder(row.index) : (row.confirmRemove = true) }
            IconButton { visible: row.confirmRemove; glyph: "close"; tip: "Cancel"; flat: true; size: 38
                         onClicked: row.confirmRemove = false }
        }
    }
    Text { textFormat: Text.PlainText;
        visible: list.store.loaded && list.store.sources.length === 0
        text: list.server ? "The server has no media folders yet." : "No media folders yet."
        color: Theme.textDim; font.family: Theme.font; font.pixelSize: 14
    }
    RowLayout {
        Layout.fillWidth: true
        spacing: 10
        PillButton { text: list.server ? "Add a server folder" : "Add a folder"; glyph: "folder"
                     primary: list.compact; pillHeight: 42
                     enabled: list.canAdd; onClicked: list.store.chooseFolder() }
        PillButton { text: "Network share"; outlined: true; pillHeight: 42
                     enabled: list.canAdd; onClicked: list.store.addShare() }
        Item { Layout.fillWidth: true }
    }
    Text { textFormat: Text.PlainText;
        visible: list.server && serverSources.status !== ""
        Layout.fillWidth: true
        wrapMode: Text.WordWrap
        text: serverSources.status
        color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 13
    }
}
