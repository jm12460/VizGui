import QtQuick
import "."

// A time that counts. Digits differ in width ("1" is much narrower), so each
// gets the same room, and the whole has room for its `longest`: what's beside
// it stays where it is.
Item {
    id: label
    property string text: ""
    property string longest: ""
    property int pixelSize: 12
    property bool alignRight: false
    readonly property real digit: {
        let widest = 0
        for (const d of "0123456789") widest = Math.max(widest, metrics.advanceWidth(d))
        return Math.ceil(widest)
    }

    function isDigit(c) { return c >= "0" && c <= "9" }
    function room(time) {
        let sum = 0
        for (const c of time) sum += isDigit(c) ? digit : metrics.advanceWidth(c)
        return Math.ceil(sum)
    }

    implicitWidth: Math.max(room(text), room(longest))
    implicitHeight: metrics.height
    Accessible.role: Accessible.StaticText
    Accessible.name: text

    FontMetrics { id: metrics; font.family: Theme.font; font.pixelSize: label.pixelSize }
    Row {
        x: label.alignRight ? label.width - width : 0
        Repeater {
            model: label.text.length
            Text { textFormat: Text.PlainText;
                required property int index
                readonly property string character: label.text.charAt(index)
                width: label.isDigit(character) ? label.digit : implicitWidth
                horizontalAlignment: Text.AlignHCenter
                text: character
                color: Theme.textDim; font.family: Theme.font; font.pixelSize: label.pixelSize
            }
        }
    }
}
