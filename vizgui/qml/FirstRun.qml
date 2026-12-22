import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

// First run (a fresh install): Welcome → Pair your TV → Add your media.
// Built from the same TV and folder lists as Settings; every step can be
// skipped and done later there.
Rectangle {
    id: wizard
    objectName: "firstRun"
    signal finished()
    property int step: 0
    readonly property var steps: ["Welcome", "Pick your TV", "Add your media"]
    color: Theme.ground
    focus: visible

    Backdrop { anchors.fill: parent }
    // Clicks don't fall through to the window behind.
    MouseArea { anchors.fill: parent; acceptedButtons: Qt.AllButtons; onWheel: wheel => wheel.accepted = true }

    onStepChanged: {
        if (step === 1 && setup.targets.length === 0 && !setup.scanning) setup.scan()
    }
    Component.onCompleted: if (!setup.loaded) setup.load()

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 32
        spacing: 28

        RowLayout {
            spacing: 10
            Rectangle { width: 28; height: 28; radius: 8; color: Theme.accent
                        Icon { anchors.centerIn: parent; name: "play"; size: 13; color: Theme.accentInk } }
            Text { textFormat: Text.PlainText; text: "VizGui"; color: Theme.text; font.family: Theme.font; font.pixelSize: 18; font.weight: Font.ExtraBold }
        }

        // Steps
        RowLayout {
            Layout.alignment: Qt.AlignHCenter
            spacing: 28
            Repeater {
                model: wizard.steps
                delegate: RowLayout {
                    required property string modelData
                    required property int index
                    spacing: 10
                    Accessible.name: modelData + (index < wizard.step ? ", done" : index === wizard.step ? ", current step" : "")
                    Rectangle {
                        width: 28; height: 28; radius: 14
                        color: index < wizard.step ? Theme.ok : index === wizard.step ? Theme.accent : "transparent"
                        border.color: index > wizard.step ? Qt.rgba(1, 1, 1, 0.35) : "transparent"
                        Icon { anchors.centerIn: parent; visible: index < wizard.step; name: "check"; size: 16; color: Theme.ground }
                        Text { textFormat: Text.PlainText; anchors.centerIn: parent; visible: index >= wizard.step; text: index + 1
                               color: index === wizard.step ? Theme.accentInk : Theme.textDim
                               font.family: Theme.font; font.pixelSize: 13; font.weight: Font.ExtraBold }
                    }
                    Text { textFormat: Text.PlainText; text: modelData; color: index === wizard.step ? Theme.text : Theme.textDim
                           font.family: Theme.font; font.pixelSize: 14; font.weight: Font.Bold }
                }
            }
        }

        Glass {
            strong: true
            Layout.alignment: Qt.AlignHCenter
            Layout.preferredWidth: Math.min(680, wizard.width - 64)
            Layout.maximumHeight: wizard.height - 200
            radius: 28
            implicitHeight: body.implicitHeight + 64
            clip: true

            Flickable {
                anchors.fill: parent
                anchors.margins: 32
                contentHeight: body.implicitHeight
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                ColumnLayout {
                    id: body
                    width: parent.width
                    spacing: 20

                    Text { textFormat: Text.PlainText;
                        Layout.fillWidth: true
                        text: ["Welcome to VizGui", "Pick your TV", "Add your media"][wizard.step]
                        wrapMode: Text.WordWrap
                        color: Theme.text; font.family: Theme.font; font.pixelSize: 32; font.weight: Font.ExtraBold
                    }
                    Text { textFormat: Text.PlainText;
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 15; lineHeight: 1.3
                        text: [
                            "VizGui plays your own shows and movies on your TV and gives you a remote for it. Two quick steps: pick your TV, then point VizGui at your media.",
                            "Make sure the TV is on. VizGui is looking for TVs on your network. Add yours; on a Vizio, Pair remote lets the remote here control the TV itself.",
                            "Pick the folders your shows and movies are in. VizGui sorts them into shows, seasons and movies by their names."
                        ][wizard.step]
                    }

                    TvList { visible: wizard.step === 1; Layout.fillWidth: true; compact: true }
                    FolderList { visible: wizard.step === 2; Layout.fillWidth: true; compact: true }

                    RowLayout {
                        Layout.fillWidth: true
                        Layout.topMargin: 8
                        spacing: 12
                        Text { textFormat: Text.PlainText;
                            text: "Skip setup"
                            visible: wizard.step < 2
                            color: skipArea.containsMouse ? Theme.text : Theme.accentSoft
                            font.family: Theme.font; font.pixelSize: 14; font.weight: Font.Bold
                            MouseArea { id: skipArea; anchors.fill: parent; hoverEnabled: true
                                        cursorShape: Qt.PointingHandCursor; onClicked: wizard.finished() }
                        }
                        Item { Layout.fillWidth: true }
                        PillButton { visible: wizard.step > 0; text: "Back"; pillHeight: 48; onClicked: wizard.step -= 1 }
                        PillButton {
                            primary: true; pillHeight: 48
                            text: wizard.step === 0 ? "Get started"
                                : wizard.step === 1 ? (setup.targets.length ? "Next" : "Skip for now")
                                : (setup.sources.length ? "Start watching" : "Skip for now")
                            onClicked: wizard.step < 2 ? wizard.step += 1 : wizard.finished()
                        }
                    }
                }
            }
        }
        Item { Layout.fillHeight: true }
    }
}
