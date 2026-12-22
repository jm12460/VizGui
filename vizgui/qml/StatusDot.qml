import QtQuick
import "."

Rectangle {
    property string tone: "ok"
    width: 8; height: 8; radius: 4
    color: Theme.tone(tone)
}
