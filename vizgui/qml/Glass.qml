import QtQuick
import "."

// A see-through panel. The soft glow behind it (Backdrop) does the
// "frosted" look; with Glass effects off it's a plain solid panel.
Rectangle {
    property bool strong: false
    property bool menu: false            // opens over other panels: their text mustn't show through
    color: menu ? Theme.panelMenu : strong ? Theme.panelStrong : Theme.panel
    border.color: Theme.panelBorder
    border.width: 1
    radius: Theme.radius
}
