import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import QtQuick.Window
import "."

// The window for a step-by-step setup flow (pairing a TV's remote keys, and
// later shares, the server, diagnostics). It knows nothing about any one
// flow: it shows whatever step `flow` (qmlbridge/flows.py) is on.
Window {
    id: win
    title: flow.title || "VizGui"
    visible: flow.active
    modality: Qt.WindowModal
    flags: Qt.Dialog
    width: 540
    height: Math.max(260, card.implicitHeight + 48)
    minimumWidth: 420
    color: Theme.ground
    onClosing: flow.cancel()

    readonly property bool asking: flow.kind === "ask"
    readonly property bool finished: flow.kind === "done" || flow.kind === "failed"

    function submit() { if (win.asking && flow.choices.length === 0) flow.submit(field.text) }

    Connections {
        target: flow
        function onStepIdChanged() {
            field.text = flow.fieldDefault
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
            Text {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                text: flow.kind === "done" ? "Done" : flow.kind === "failed" ? "That didn't work"
                      : flow.kind === "work" ? flow.text : flow.heading
                color: Theme.text; font.family: Theme.font; font.pixelSize: 20; font.weight: Font.ExtraBold
            }
        }

        Text {
            visible: flow.error !== ""
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            text: flow.error
            color: Theme.error; font.family: Theme.font; font.pixelSize: 14; font.weight: Font.DemiBold
        }

        Text {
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
            Text { text: flow.fieldLabel; color: Theme.textDim; font.family: Theme.font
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
                        Text { Layout.fillWidth: true; leftPadding: 16; text: choice.modelData; color: Theme.text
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
                visible: win.asking && flow.choices.length === 0
                text: flow.action; primary: true; pillHeight: 44
                enabled: flow.fieldLabel === "" || field.text.trim() !== ""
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
