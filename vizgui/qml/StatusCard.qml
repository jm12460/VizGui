import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

// Health dots (TV · Server · NAS) and only the latest problem; History
// opens the full log.
Glass {
    id: card
    signal openHistory()
    radius: 20
    implicitHeight: column.implicitHeight + 28

    component Chip: Rectangle {
        id: chip
        property string label
        property string tone
        property string detail                // why it isn't "ok", e.g. "TV: not answering"
        implicitWidth: chipRow.implicitWidth + 20
        implicitHeight: 28
        radius: 14
        color: Theme.subtle
        Accessible.name: tone === "ok" ? label + " connected" : tone === "none" ? label + " not set up"
                         : detail !== "" ? detail : label + " has a problem"
        ToolTip.visible: chipHover.hovered && detail !== ""
        ToolTip.text: detail
        HoverHandler { id: chipHover }
        RowLayout {
            id: chipRow
            anchors.centerIn: parent
            spacing: 6
            StatusDot { tone: chip.tone === "none" ? "idle" : chip.tone; width: 7; height: 7 }
            Text { textFormat: Text.PlainText; text: chip.label; color: Theme.text; font.family: Theme.font; font.pixelSize: 12; font.weight: Font.Bold }
        }
    }

    ColumnLayout {
        id: column
        anchors.fill: parent
        anchors.margins: 14
        anchors.leftMargin: 16; anchors.rightMargin: 16
        spacing: 10
        RowLayout {
            Layout.fillWidth: true
            spacing: 6
            Chip { label: "TV"; tone: statusFeed.tvHealth; detail: statusFeed.tvDetail }
            Chip { label: "Server"; tone: statusFeed.serverHealth }
            Chip { label: "NAS"; tone: statusFeed.mediaHealth }
            Item { Layout.fillWidth: true }
            Text { textFormat: Text.PlainText;
                text: "History"
                color: historyArea.containsMouse ? Theme.text : Theme.textDim
                font.family: Theme.font; font.pixelSize: 12; font.weight: Font.Bold
                MouseArea { id: historyArea; anchors.fill: parent; hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor; onClicked: card.openHistory() }
            }
        }
        RowLayout {
            Layout.fillWidth: true
            visible: statusFeed.latest.text !== undefined
            spacing: 10
            Icon { Layout.alignment: Qt.AlignTop; name: statusFeed.latest.tone === "error" ? "error" : "warn"
                   color: Theme.tone(statusFeed.latest.tone || "warn"); size: 16 }
            Text { textFormat: Text.PlainText;
                Layout.fillWidth: true
                text: statusFeed.latest.text || ""
                wrapMode: Text.WordWrap
                color: Theme.textSoft; font.family: Theme.font; font.pixelSize: 13
            }
            Text { textFormat: Text.PlainText; Layout.alignment: Qt.AlignTop; text: statusFeed.latest.time || ""
                   color: Theme.textFaint; font.family: Theme.font; font.pixelSize: 11 }
        }
        Text { textFormat: Text.PlainText;
            visible: statusFeed.latest.text === undefined
            text: statusFeed.allGood ? "Everything connected" : "Check the dots above"
            color: Theme.textDim; font.family: Theme.font; font.pixelSize: 13
        }
    }
}
