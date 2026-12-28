import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

// Settings → People: everyone with their own history, and adding someone.
ColumnLayout {
    id: list
    objectName: "peopleList"
    spacing: 12

    component Label_: Text { textFormat: Text.PlainText;
        color: Theme.textDim; font.family: Theme.font; font.pixelSize: 13; wrapMode: Text.WordWrap
        Layout.fillWidth: true
    }
    component Field: TextField {
        color: Theme.text
        placeholderTextColor: Theme.textDim
        font.family: Theme.font; font.pixelSize: 15
        leftPadding: 14
        implicitHeight: 44
        maximumLength: 24
        Layout.fillWidth: true
        Layout.maximumWidth: 260
        Accessible.name: placeholderText
        background: Rectangle { radius: 12; color: Theme.subtle
                                border.color: parent.activeFocus ? Theme.accentSoft : Theme.panelBorder }
    }

    Label_ {
        text: people.locked ? "This computer was paired for " + people.current.name + ". Everyone else is changed on the computer VizGui runs on."
            : people.several ? "Everyone has their own history and Continue watching. What plays counts for whoever started it. A phone or computer that was paired for someone is always theirs; on the others, anyone can pick anyone."
                             : "Add someone to give each of you your own history and Continue watching. What was watched so far stays yours."
    }

    Repeater {
        model: people.people
        delegate: ColumnLayout {
            id: person
            required property var modelData
            property string doing: ""            // "", "edit" or "remove"
            property string color: modelData.color
            property bool keep: modelData.noTakeover
            visible: !people.locked || modelData.mine
            Layout.fillWidth: true
            spacing: 10
            RowLayout {
                spacing: 14
                PersonDot { size: 38; color: person.color; initial: person.modelData.initial }
                ColumnLayout {
                    visible: person.doing !== "edit"
                    Layout.fillWidth: true
                    spacing: 1
                    Text { textFormat: Text.PlainText; Layout.fillWidth: true; elide: Text.ElideRight; text: person.modelData.name
                           color: Theme.text; font.family: Theme.font; font.pixelSize: 15; font.weight: Font.DemiBold }
                    Label_ { visible: person.modelData.mine; text: "Watching on this computer" }
                }
                Field { id: nameField; visible: person.doing === "edit"; placeholderText: "Name"
                        onAccepted: person.save(); Keys.onEscapePressed: person.stop() }
                Item { visible: person.doing === "edit"; Layout.fillWidth: true }
                PillButton { visible: person.doing === "" && !person.modelData.mine; text: "Switch to"; outlined: true; pillHeight: 40
                             Accessible.name: "Switch to " + person.modelData.name; onClicked: people.pick(person.modelData.id) }
                PillButton { visible: person.doing === ""; text: "Edit"; outlined: true; pillHeight: 40
                             Accessible.name: "Edit " + person.modelData.name
                             onClicked: { nameField.text = person.modelData.name; person.doing = "edit"
                                          nameField.forceActiveFocus(); nameField.selectAll() } }
                // (Nothing to press for the first person, but the buttons stay in line.)
                IconButton { visible: person.doing === "" && people.canRemove; enabled: person.modelData.id !== "main"; opacity: enabled ? 1 : 0
                             glyph: "close"; flat: true
                             tip: "Remove " + person.modelData.name; onClicked: person.doing = "remove" }
                PillButton { visible: person.doing === "edit"; text: "Save"; primary: true; pillHeight: 40
                             enabled: nameField.text.trim() !== ""; onClicked: person.save() }
                IconButton { visible: person.doing === "edit"; glyph: "close"; tip: "Cancel"; flat: true; onClicked: person.stop() }
            }
            function save() { people.edit(modelData.id, nameField.text, color, keep); doing = "" }
            function stop() { color = modelData.color; keep = modelData.noTakeover; doing = "" }
            Flow {
                visible: person.doing === "edit"
                Layout.fillWidth: true
                Layout.leftMargin: 52
                spacing: 8
                Repeater {
                    model: people.colors
                    delegate: AbstractButton {
                        id: swatch
                        required property string modelData
                        width: 32; height: 32
                        Accessible.role: Accessible.RadioButton
                        Accessible.name: "Color " + (people.colors.indexOf(modelData) + 1)
                        checked: person.color === modelData
                        onClicked: person.color = modelData
                        background: Rectangle { radius: 16; color: swatch.modelData
                                                border.width: swatch.checked || swatch.visualFocus ? 3 : 0; border.color: Theme.text }
                    }
                }
            }
            RowLayout {
                visible: person.doing === "edit" && people.several
                Layout.leftMargin: 52
                spacing: 14
                Toggle { objectName: "personKeep"; checked: person.keep; label: "Don't let others take over"
                         onToggled: person.keep = checked }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 1
                    Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: "Don't let others take over"; wrapMode: Text.WordWrap
                           color: Theme.text; font.family: Theme.font; font.pixelSize: 14; font.weight: Font.DemiBold }
                    Label_ { text: "While they're watching, or paused for up to 30 minutes, others can only pick another screen." }
                }
            }
            RowLayout {
                visible: person.doing === "remove"
                Layout.leftMargin: 52
                spacing: 10
                Label_ { color: Theme.textSoft; text: "Remove " + person.modelData.name + " and everything they've watched? Phones and computers paired for them are signed out. This can't be undone." }
                PillButton { text: "Keep"; outlined: true; pillHeight: 40; onClicked: person.doing = "" }
                PillButton { text: "Remove"; primary: true; pillHeight: 40; onClicked: people.remove(person.modelData.id) }
            }
        }
    }

    RowLayout {
        visible: !people.locked
        Layout.topMargin: people.several ? 4 : 0
        spacing: 10
        Field { id: first; objectName: "personFirst"; visible: !people.several; placeholderText: "Your name"; onAccepted: next.forceActiveFocus() }
        Field { id: next; objectName: "personNew"; placeholderText: people.several ? "Another name" : "Their name"; onAccepted: list.addPerson() }
        PillButton { text: "Add"; primary: true; pillHeight: 44; onClicked: list.addPerson()
                     enabled: next.text.trim() !== "" && (people.several || first.text.trim() !== "") }
    }
    function addPerson() {
        if (next.text.trim() === "" || (!people.several && first.text.trim() === "")) return
        people.add(next.text, people.several ? "" : first.text)
        next.clear()
    }
}
