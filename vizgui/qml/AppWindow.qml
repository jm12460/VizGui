import QtQuick
import QtQuick.Window
import "."

// The base for VizGui's extra windows (setup flows, Diagnostics, the startup
// question): a dialog window on the app's ground colour, with an explicit
// arrow cursor (on Hyprland the pointer vanishes over any part of a window
// that doesn't set a cursor of its own; Main.qml does the same), opened in
// the middle of the main window, or of the screen when there's none. Under
// X11 / XWayland and on Windows the app places its windows, and Qt put new
// ones at the top-left; on native Wayland the compositor places them.
Window {
    id: appWindow
    flags: Qt.Dialog
    color: Theme.ground
    HoverHandler { cursorShape: Qt.ArrowCursor }

    function centre() {
        const p = appWindow.transientParent
        const s = appWindow.screen
        let x = p ? p.x + (p.width - width) / 2 : s.virtualX + (s.width - width) / 2
        let y = p ? p.y + (p.height - height) / 2 : s.virtualY + (s.height - height) / 2
        // Keep it on the screen it opens on.
        x = Math.max(s.virtualX, Math.min(x, s.virtualX + s.width - width))
        y = Math.max(s.virtualY, Math.min(y, s.virtualY + s.height - height))
        appWindow.x = Math.round(x)
        appWindow.y = Math.round(y)
    }
    onVisibleChanged: if (visible) centre()
    Component.onCompleted: if (visible) centre()
}
