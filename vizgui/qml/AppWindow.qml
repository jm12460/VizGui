import QtQuick
import QtQuick.Window
import "."

// The base for VizGui's extra windows (setup flows, Diagnostics): a dialog
// window on the app's ground colour, with an explicit arrow cursor. On
// Hyprland the pointer vanishes over any part of a window that doesn't set a
// cursor of its own (Main.qml does the same for the main window).
Window {
    flags: Qt.Dialog
    color: Theme.ground
    HoverHandler { cursorShape: Qt.ArrowCursor }
}
