import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import QtQuick.Window
import "."

// The window for a step-by-step setup flow (pairing a TV's remote keys, and
// later shares, the server, diagnostics). It knows nothing about any one
// flow: it shows whatever step `flow` (qmlbridge/flows.py) is on.
AppWindow {
    id: win
    objectName: "flowWindow"            // qtdiag logs when it's shown and first drawn
    title: flow.title || "VizGui"
    visible: flow.active
    modality: Qt.WindowModal
    width: 540
    height: Math.max(260, card.implicitHeight + 48)
    minimumWidth: 420
    onClosing: flow.cancel()
    // Esc is Cancel (or Close once it's done): nothing is saved.
    Shortcut { sequence: "Escape"; enabled: win.visible; onActivated: flow.cancel() }

    readonly property bool asking: flow.kind === "ask"
    readonly property bool form: flow.kind === "form"
    readonly property bool finished: flow.kind === "done" || flow.kind === "failed"
    // A form's answers so far, by field key (kept if it comes back with an error).
    property var values: ({})

    function submit() {
        if (win.form) flow.submitForm(win.values)
        else if (win.asking && flow.choices.length === 0) flow.submit(field.text)
    }
    function setValue(key, value) {
        const next = Object.assign({}, win.values)
        next[key] = value
        win.values = next
    }
    function showsField(f) { return f.showIfKey === "" || win.values[f.showIfKey] === f.showIfValue }

    Connections {
        target: flow
        // Ended (Done, Cancel, closed): forget what was typed, passwords included.
        function onActiveChanged() {
            if (!flow.active) { win.values = ({}); field.text = "" }
        }
        function onStepIdChanged() {
            field.text = flow.fieldDefault
            const start = {}
            for (const f of flow.fields) start[f.key] = f.default
            win.values = start
            if (flow.fieldLabel !== "") field.forceActiveFocus()
        }
    }

    Rectangle {
        anchors.fill: parent
        gradient: Gradient {
            GradientStop { position: 0; color: Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, 0.10) }
            GradientStop { position: 0.6; color: Theme.ground }
        }
    }

    ColumnLayout {
        id: card
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        anchors.margins: 28
        spacing: 16

        // Heading, with a mark for how it ended.
        RowLayout {
            Layout.fillWidth: true
            spacing: 12
            Rectangle {
                visible: win.finished || flow.kind === "work"
                width: 36; height: 36; radius: 18
                color: flow.kind === "done" ? Qt.rgba(Theme.ok.r, Theme.ok.g, Theme.ok.b, 0.16)
                     : flow.kind === "failed" ? Qt.rgba(Theme.error.r, Theme.error.g, Theme.error.b, 0.16)
                     : "transparent"
                Icon { visible: win.finished; anchors.centerIn: parent; size: 18
                       name: flow.kind === "done" ? "check" : "warn"
                       color: flow.kind === "done" ? Theme.ok : Theme.error }
                BusyIndicator { visible: flow.kind === "work"; running: visible; anchors.fill: parent }
            }
            Text { textFormat: Text.PlainText;
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                text: flow.kind === "done" ? "Done" : flow.kind === "failed" ? "That didn't work"
                      : flow.kind === "work" ? flow.text : flow.heading
                color: Theme.text; font.family: Theme.font; font.pixelSize: 20; font.weight: Font.ExtraBold
            }
        }

        Text { textFormat: Text.PlainText;
            visible: flow.error !== ""
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            text: flow.error
            color: Theme.error; font.family: Theme.font; font.pixelSize: 14; font.weight: Font.DemiBold
        }

        Text { textFormat: Text.PlainText;
            visible: text !== "" && flow.kind !== "work"
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            text: flow.text
            color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 14
            lineHeight: 1.2
        }

        // A typed answer (an address, a code).
        ColumnLayout {
            visible: win.asking && flow.fieldLabel !== ""
            Layout.fillWidth: true
            spacing: 6
            Text { textFormat: Text.PlainText; text: flow.fieldLabel; color: Theme.textDim; font.family: Theme.font
                   font.pixelSize: 12; font.weight: Font.Bold }
            TextField {
                id: field
                Layout.fillWidth: true
                implicitHeight: 44
                leftPadding: 14
                color: Theme.text
                placeholderText: flow.placeholder
                placeholderTextColor: Theme.textFaint
                echoMode: flow.secret ? TextInput.Password : TextInput.Normal
                font.family: Theme.font; font.pixelSize: 16
                Accessible.name: flow.fieldLabel
                onAccepted: win.submit()
                background: Rectangle { radius: 12; color: Theme.subtle
                                        border.color: field.activeFocus ? Theme.accentSoft : Theme.panelBorder }
            }
        }

        // A form: several fields; some show only for another field's choice.
        ColumnLayout {
            visible: win.form
            Layout.fillWidth: true
            spacing: 12
            Repeater {
                model: win.form ? flow.fields : []
                delegate: ColumnLayout {
                    id: formField
                    required property var modelData
                    readonly property var value: win.values[modelData.key]
                    visible: win.showsField(modelData)
                    Layout.fillWidth: true
                    spacing: 6
                    Text { textFormat: Text.PlainText; text: formField.modelData.label + (formField.modelData.optional && formField.modelData.kind !== "choice" ? "  (optional)" : "")
                           color: Theme.textDim; font.family: Theme.font; font.pixelSize: 12; font.weight: Font.Bold }
                    TextField {
                        visible: formField.modelData.kind !== "choice"
                        Layout.fillWidth: true
                        implicitHeight: 42
                        leftPadding: 14
                        color: Theme.text
                        text: formField.value !== undefined ? String(formField.value) : ""
                        placeholderText: formField.modelData.placeholder
                        placeholderTextColor: Theme.textFaint
                        echoMode: formField.modelData.kind === "password" ? TextInput.Password : TextInput.Normal
                        font.family: Theme.font; font.pixelSize: 15
                        Accessible.name: formField.modelData.label
                        onTextEdited: win.setValue(formField.modelData.key, text)
                        onAccepted: win.submit()
                        background: Rectangle { radius: 12; color: Theme.subtle
                                                border.color: parent.activeFocus ? Theme.accentSoft : Theme.panelBorder }
                    }
                    Flow {
                        visible: formField.modelData.kind === "choice"
                        Layout.fillWidth: true
                        spacing: 6
                        Repeater {
                            model: formField.modelData.options
                            delegate: AbstractButton {
                                id: option
                                required property var modelData
                                readonly property bool active: formField.value === modelData.index
                                implicitHeight: 38
                                implicitWidth: optionLabel.implicitWidth + 28
                                hoverEnabled: true
                                Accessible.role: Accessible.RadioButton
                                Accessible.name: modelData.label
                                onClicked: win.setValue(formField.modelData.key, modelData.index)
                                background: Rectangle { radius: 19
                                    color: option.active ? "white" : option.hovered ? Theme.hover : Theme.subtle
                                    border.color: option.visualFocus ? Theme.accentSoft : "transparent" }
                                contentItem: Text { textFormat: Text.PlainText; id: optionLabel; text: option.modelData.label
                                    color: option.active ? Theme.ground : Theme.textSoft
                                    font.family: Theme.font; font.pixelSize: 13; font.weight: Font.Bold
                                    horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                            }
                        }
                    }
                    Text { textFormat: Text.PlainText;
                        readonly property string line: formField.modelData.kind === "choice"
                            ? (formField.modelData.hints[formField.value] || "") : formField.modelData.hint
                        visible: line !== ""
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        text: line
                        color: Theme.textDim; font.family: Theme.font; font.pixelSize: 12
                    }
                }
            }
        }

        // Options to pick from (e.g. the TV's brand).
        ColumnLayout {
            visible: win.asking && flow.choices.length > 0
            Layout.fillWidth: true
            spacing: 8
            Repeater {
                model: flow.choices
                delegate: AbstractButton {
                    id: choice
                    required property var modelData
                    required property int index
                    Layout.fillWidth: true
                    implicitHeight: 50
                    hoverEnabled: true
                    Accessible.name: modelData
                    onClicked: flow.choose(index)
                    background: Rectangle {
                        radius: 14
                        color: choice.hovered ? Theme.hover : Theme.subtle
                        border.color: choice.visualFocus ? Theme.accentSoft : Theme.panelBorder
                    }
                    contentItem: RowLayout {
                        spacing: 10
                        Text { textFormat: Text.PlainText; Layout.fillWidth: true; leftPadding: 16; text: choice.modelData; color: Theme.text
                               font.family: Theme.font; font.pixelSize: 15; font.weight: Font.Bold }
                        Icon { Layout.rightMargin: 14; name: "chevronRight"; size: 16; color: Theme.textDim }
                    }
                }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            Layout.topMargin: 6
            spacing: 10
            Item { Layout.fillWidth: true }
            PillButton {
                visible: !win.finished
                text: "Cancel"; outlined: true; pillHeight: 44
                onClicked: flow.cancel()
            }
            PillButton {
                visible: (win.asking && flow.choices.length === 0) || win.form
                text: flow.action; primary: true; pillHeight: 44
                enabled: win.form || flow.fieldLabel === "" || field.text.trim() !== ""
                onClicked: win.submit()
            }
            PillButton {
                visible: win.finished
                text: "Close"; primary: true; pillHeight: 44
                onClicked: flow.cancel()
            }
        }
    }
}
