import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

// Fix a show or movie whose name was read wrong from its files (and its
// year, which helps TMDB find it). Saved like the classic library's Rename.
RowLayout {
    id: row
    property string kind
    property string key
    property string title
    property int year: 0
    property bool custom: false
    signal done()
    spacing: 10
    onVisibleChanged: if (visible) { titleField.text = title; yearField.text = year ? String(year) : ""
                                     titleField.forceActiveFocus(); titleField.selectAll() }

    component Field: TextField {
        color: Theme.text
        placeholderTextColor: Theme.textDim
        font.family: Theme.font; font.pixelSize: 15
        leftPadding: 14
        implicitHeight: 44
        background: Rectangle { radius: 12; color: Theme.subtle
                                border.color: parent.activeFocus ? Theme.accentSoft : Theme.panelBorder }
    }
    Field { id: titleField; Layout.fillWidth: true; Layout.maximumWidth: 360; placeholderText: "Name"
            Accessible.name: "Name"; onAccepted: row.save() }
    Field {
        id: yearField
        Layout.preferredWidth: 96
        placeholderText: "Year"
        inputMethodHints: Qt.ImhDigitsOnly
        validator: IntValidator { bottom: 1880; top: 2100 }
        Accessible.name: "Year"
        onAccepted: row.save()
    }
    function save() { library.rename(kind, key, titleField.text, yearField.text); done() }
    PillButton { text: "Save"; primary: true; pillHeight: 44; enabled: titleField.text.trim() !== ""; onClicked: row.save() }
    PillButton { visible: row.custom; text: "Use the files' name"; outlined: true; pillHeight: 44
                 onClicked: { library.rename(row.kind, row.key, "", ""); row.done() } }
    IconButton { glyph: "close"; tip: "Cancel"; flat: true; onClicked: row.done() }
}
