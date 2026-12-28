import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

// The choices of a menu, one below the other: the arrow keys go through them
// and Enter picks one. `start()` when it was opened with the keyboard.
ColumnLayout {
    id: menu
    focus: true
    property int picked: -1               // which choice has the check mark
    readonly property var choices: Array.from(children).filter(c => c instanceof AbstractButton)
    function able() { return choices.filter(c => c.visible && c.enabled) }
    function start() {
        const all = able(), at = all.indexOf(choices[picked])
        if (all.length) all[Math.max(0, at)].forceActiveFocus(Qt.TabFocusReason)
    }
    function step(by) {
        const all = able(), at = all.findIndex(c => c.activeFocus)
        if (all.length) all[at < 0 ? (by > 0 ? 0 : all.length - 1) : (at + by + all.length) % all.length].forceActiveFocus(Qt.TabFocusReason)
    }
    function pick() { const it = able().find(c => c.activeFocus); if (it) it.click() }
    Keys.onUpPressed: step(-1)
    Keys.onDownPressed: step(1)
    Keys.onReturnPressed: pick()
    Keys.onEnterPressed: pick()
}
