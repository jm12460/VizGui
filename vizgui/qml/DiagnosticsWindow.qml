import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import QtQuick.Window
import "."

// Diagnostics, in its own window: Test connection (every TV and source, with
// why one failed) and the redacted report to attach to a bug report.
AppWindow {
    id: win
    title: "Diagnostics"
    visible: diagnostics.open
    width: 720
    height: 760
    minimumWidth: 520
    minimumHeight: 480
    onClosing: diagnostics.close()
    Shortcut { sequence: "Escape"; enabled: win.visible; onActivated: diagnostics.close() }

    component Card: Rectangle {
        default property alias content: inner.data
        Layout.fillWidth: true
        implicitHeight: inner.implicitHeight + 40
        radius: 18
        color: Theme.panel
        border.color: Theme.panelBorder
        ColumnLayout {
            id: inner
            anchors.fill: parent; anchors.margins: 20
            spacing: 12
        }
    }
    component Heading: Text { textFormat: Text.PlainText;
        color: Theme.text; font.family: Theme.font; font.pixelSize: 18; font.weight: Font.ExtraBold
    }
    component Note: Text { textFormat: Text.PlainText;
        Layout.fillWidth: true
        wrapMode: Text.WordWrap
        color: Theme.textDim; font.family: Theme.font; font.pixelSize: 13
    }

    Rectangle {
        anchors.fill: parent
        gradient: Gradient {
            GradientStop { position: 0; color: Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, 0.08) }
            GradientStop { position: 0.5; color: Theme.ground }
        }
    }

    Flickable {
        anchors.fill: parent
        contentHeight: column.implicitHeight + 56
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar {}

        ColumnLayout {
            id: column
            x: 28; y: 28
            width: parent.width - 56
            spacing: 18

            Text { textFormat: Text.PlainText; text: "Diagnostics"; color: Theme.text; font.family: Theme.font
                   font.pixelSize: 30; font.weight: Font.ExtraBold }

            Card {
                RowLayout {
                    Layout.fillWidth: true
                    Heading { Layout.fillWidth: true; text: "Test connection" }
                    BusyIndicator { visible: diagnostics.testing; running: visible; implicitWidth: 30; implicitHeight: 30 }
                    PillButton { text: diagnostics.tested ? "Test again" : "Run the test"; primary: !diagnostics.tested
                                 pillHeight: 40; enabled: !diagnostics.testing; onClicked: diagnostics.test() }
                }
                Note { text: "Checks that each TV answers and each folder or share opens, and says what to do about anything that doesn't." }
                Text { textFormat: Text.PlainText;
                    visible: diagnostics.tested
                    text: diagnostics.headline
                    color: diagnostics.results.some(r => r.status === "fail") ? Theme.error : Theme.ok
                    font.family: Theme.font; font.pixelSize: 15; font.weight: Font.Bold
                }
                Repeater {
                    model: diagnostics.results
                    delegate: RowLayout {
                        id: result
                        required property var modelData
                        Layout.fillWidth: true
                        spacing: 12
                        Rectangle {
                            Layout.alignment: Qt.AlignTop
                            width: 26; height: 26; radius: 13
                            readonly property color tone: result.modelData.status === "ok" ? Theme.ok
                                                        : result.modelData.status === "warn" ? Theme.warn : Theme.error
                            color: Qt.rgba(tone.r, tone.g, tone.b, 0.16)
                            Icon { anchors.centerIn: parent; size: 14; color: parent.tone
                                   name: result.modelData.status === "ok" ? "check" : result.modelData.status === "warn" ? "warn" : "error" }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 2
                            Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: result.modelData.name; wrapMode: Text.WordWrap
                                   color: Theme.text; font.family: Theme.font; font.pixelSize: 14; font.weight: Font.Bold }
                            Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: result.modelData.detail; wrapMode: Text.WordWrap
                                   color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 13 }
                        }
                    }
                }
            }

            Card {
                RowLayout {
                    Layout.fillWidth: true
                    Heading { Layout.fillWidth: true; text: "Report for a bug report" }
                    BusyIndicator { visible: diagnostics.collecting; running: visible; implicitWidth: 30; implicitHeight: 30 }
                    PillButton { text: diagnostics.report ? "Collect again" : "Collect"; pillHeight: 40
                                 primary: !diagnostics.report; enabled: !diagnostics.collecting
                                 onClicked: diagnostics.collect() }
                }
                Note { text: "Passwords, keys, PINs, your user and computer names and public IP addresses are removed. "
                             + "File names from the log stay in, so read it before you share it." }
                Rectangle {
                    visible: diagnostics.report !== ""
                    Layout.fillWidth: true
                    implicitHeight: 260
                    radius: 12
                    color: Qt.rgba(0, 0, 0, 0.35)
                    border.color: Theme.panelBorder
                    ScrollView {
                        anchors.fill: parent; anchors.margins: 10
                        TextArea {
                            text: diagnostics.report
                            readOnly: true; selectByMouse: true
                            wrapMode: TextEdit.Wrap
                            color: Theme.textSoft; font.family: Theme.mono; font.pixelSize: 12
                            background: null
                            Accessible.name: "Diagnostics report"
                        }
                    }
                }
                Flow {
                    Layout.fillWidth: true
                    spacing: 10
                    PillButton { visible: diagnostics.report !== ""; text: "Copy"; glyph: "copy"; primary: true
                                 pillHeight: 40; onClicked: diagnostics.copy() }
                    PillButton { visible: diagnostics.report !== ""; text: "Save as a file"; outlined: true
                                 pillHeight: 40; onClicked: diagnostics.saveReport() }
                    PillButton { text: "Open logs folder"; glyph: "folder"; outlined: true; pillHeight: 40
                                 onClicked: diagnostics.openLogs() }
                }
                Note { visible: diagnostics.note !== ""; text: diagnostics.note; color: Theme.textSoft }
            }

            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                PillButton { text: "Close"; outlined: true; pillHeight: 44; onClicked: diagnostics.close() }
            }
        }
    }
}
