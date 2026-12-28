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
    property int at: -1                   // the one the arrow keys went to, of `among`
    property int among: 0
    // What a choice says can change while the menu is open, and then it's a new one.
    onChoicesChanged: if (at >= 0) Qt.callLater(stay)
    onVisibleChanged: if (!visible) at = -1
    // (The keys go to what the menu is in, once the choice they were at is gone.)
    function stay() {
        if (at < 0 || !visible || choices.length !== among || !choices[at].visible || !choices[at].enabled) return
        for (let i = menu; i; i = i.parent)
            if (i === menu.Window.activeFocusItem) return choices[at].forceActiveFocus(Qt.TabFocusReason)
    }
    function go(choice) { choice.forceActiveFocus(Qt.TabFocusReason); at = choices.indexOf(choice); among = choices.length }
    function able() { return choices.filter(c => c.visible && c.enabled) }
    function start() {
        const all = able(), at = all.indexOf(choices[picked])
        if (all.length) go(all[Math.max(0, at)])
    }
    function step(by) {
        const all = able(), at = all.findIndex(c => c.activeFocus)
        if (all.length) go(all[at < 0 ? (by > 0 ? 0 : all.length - 1) : (at + by + all.length) % all.length])
    }
    function pick() { const it = able().find(c => c.activeFocus); if (it) it.click() }
    Keys.onUpPressed: step(-1)
    Keys.onDownPressed: step(1)
    Keys.onReturnPressed: pick()
    Keys.onEnterPressed: pick()
}
