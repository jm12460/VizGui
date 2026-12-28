"""The window's keys: what each one does, and which ones were changed.

Kept with this desktop's other interface settings, only where they differ
from the defaults. Main.qml turns them into shortcuts and does the work."""
from dataclasses import dataclass

from PySide6.QtCore import Property, QObject, QSettings, Qt, Signal, Slot
from PySide6.QtGui import QKeySequence


@dataclass(frozen=True)
class Action:
    id: str
    title: str
    group: str
    key: str                  # as QKeySequence writes it (PortableText)
    repeat: bool = False      # again and again while it's held down
    also: tuple = ()          # keys that do it too, and stay as they are


PLAYBACK, VOLUME, TV, WINDOW = "Playback", "Volume", "TV menus", "Window"
ACTIONS = (
    Action("play", "Play or pause", PLAYBACK, "Space",
           also=("Media Play", "Media Pause", "Toggle Media Play/Pause")),
    Action("back", "Back 10 seconds", PLAYBACK, "Left", repeat=True),
    Action("forward", "Forward 10 seconds", PLAYBACK, "Right", repeat=True),
    Action("back_far", "Back 1 minute", PLAYBACK, "Shift+Left", repeat=True),
    Action("forward_far", "Forward 1 minute", PLAYBACK, "Shift+Right", repeat=True),
    Action("next", "Next episode", PLAYBACK, "N", also=("Media Next",)),
    Action("prev", "Previous episode", PLAYBACK, "P", also=("Media Previous",)),
    Action("stop", "Stop", PLAYBACK, "X", also=("Media Stop",)),
    Action("subtitles", "Choose subtitles", PLAYBACK, "S"),
    Action("audio", "Choose the audio track", PLAYBACK, "A"),
    Action("volup", "Volume up", VOLUME, "Up", repeat=True),
    Action("voldown", "Volume down", VOLUME, "Down", repeat=True),
    Action("mute", "Mute", VOLUME, "M"),
    # The TV's own menus, as with its remote. Never the plain arrows: those are
    # always the video's, whatever was clicked last.
    Action("tv_up", "Up on the TV", TV, "Ctrl+Up", repeat=True),
    Action("tv_down", "Down on the TV", TV, "Ctrl+Down", repeat=True),
    Action("tv_left", "Left on the TV", TV, "Ctrl+Left", repeat=True),
    Action("tv_right", "Right on the TV", TV, "Ctrl+Right", repeat=True),
    Action("tv_ok", "OK on the TV", TV, "Ctrl+Return", also=("Ctrl+Enter",)),
    Action("tv_back", "Back on the TV", TV, "Ctrl+Backspace"),
    Action("screen", "Choose where to play", WINDOW, "T"),
    Action("search", "Search", WINDOW, "Ctrl+F"),
    Action("files", "Files", WINDOW, "Ctrl+O"),
    Action("settings", "Settings", WINDOW, "Ctrl+,"),
    Action("fullscreen", "Full screen", WINDOW, "F", also=("F11",)),
    Action("leave", "Back", WINDOW, "Esc"),
    Action("help", "Show the keys", WINDOW, "?"),
)
BY_ID = {a.id: a for a in ACTIONS}

ONLY_MODIFIERS = {Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt, Qt.Key_AltGr, Qt.Key_Meta, Qt.Key_Super_L,
                  Qt.Key_Super_R, Qt.Key_CapsLock, Qt.Key_NumLock, Qt.Key_ScrollLock}
NEEDED = {Qt.Key_Tab, Qt.Key_Backtab, Qt.Key_Return, Qt.Key_Enter}
# What a button, a menu or a list in the window uses itself.
MOVING = {Qt.Key_Space, Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down, Qt.Key_Escape, Qt.Key_Home,
          Qt.Key_End, Qt.Key_PageUp, Qt.Key_PageDown, Qt.Key_Backspace}
# These move or delete by the word in a text field when Ctrl is held.
EDITING = MOVING | {Qt.Key_Delete, Qt.Key_Return, Qt.Key_Enter}
NAMES = {"Left": "←", "Right": "→", "Up": "↑", "Down": "↓", "Return": "Enter"}


def _combination(sequence):
    return QKeySequence(sequence, QKeySequence.PortableText)[0]


def _with_ctrl(sequence):
    held = _combination(sequence).keyboardModifiers()
    return bool(held & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier))


def is_bare(sequence):
    """One that writes or moves in a text field: not while someone types there."""
    key = _combination(sequence).key()
    return key in EDITING or (not _with_ctrl(sequence) and not Qt.Key_F1 <= key <= Qt.Key_F35
                              and "Media" not in sequence)


def is_moving(sequence):
    return not _with_ctrl(sequence) and _combination(sequence).key() in MOVING


def shown(sequence):
    """As it's called on this system's keyboard, "" for none."""
    if not sequence:
        return ""
    text = QKeySequence(sequence, QKeySequence.PortableText).toString(QKeySequence.NativeText)
    before, plus, last = text.rpartition("+") if not text.endswith("+") else ("", "", text)
    return before + plus + NAMES.get(last, last)


def pressed(key, modifiers, text=""):
    """The sequence of a key press, "" when it's only Ctrl or so by now, and
    None for a key that can't be told apart."""
    try:
        key = Qt.Key(key)
    except ValueError:
        return None
    if key in ONLY_MODIFIERS:
        return ""
    if key in (Qt.Key_unknown, 0):
        return None
    held = Qt.KeyboardModifiers(modifiers) & ~(Qt.KeypadModifier | Qt.GroupSwitchModifier)
    # Shift that only makes the character ("?") isn't pressed as well.
    if held == Qt.ShiftModifier and 0x20 < key < 0x7f and not chr(key).isalpha():
        held = Qt.NoModifier
    return QKeySequence(held | key).toString(QKeySequence.PortableText) or None


class KeybindsModel(QObject):
    changed = Signal()

    def __init__(self, settings=None, parent=None):
        super().__init__(parent)
        self._settings = settings if settings is not None else QSettings("vizgui", "vizgui-qml")
        self._capturing, self._said = "", ""
        self._own = self._stored()           # what was changed: {action: its key, or ""}

    def _stored(self):
        """What's in the settings, also what another window put there since."""
        self._settings.sync()
        own, taken = {}, set()
        for action in ACTIONS:
            saved = self._settings.value(f"keys/{action.id}")
            if isinstance(saved, str) and (saved == "" or QKeySequence(saved, QKeySequence.PortableText).count() == 1):
                own[action.id] = "" if saved in taken else saved      # one action for each key
                taken.add(saved)
        return own

    def keys(self):
        """{action: its key or ""}. A key of your own is that action's, also
        when a later version has something else on it."""
        taken = {key for key in self._own.values() if key}
        return {a.id: self._own[a.id] if a.id in self._own else "" if a.key in taken else a.key
                for a in ACTIONS}

    def _rows(self):
        keys, group, out = self.keys(), None, []
        for a in ACTIONS:
            out.append({"id": a.id, "title": a.title, "group": a.group, "first": a.group != group,
                        "key": shown(keys[a.id]), "changed": a.id in self._own,
                        "capturing": a.id == self._capturing})
            group = a.group
        return out

    def _sequences(self):
        keys, out = self.keys(), []
        used = {key for key in keys.values() if key}
        for a in ACTIONS:
            for key in (keys[a.id], *(k for k in a.also if k not in used)):
                if key:
                    out.append({"id": a.id, "sequence": key, "bare": is_bare(key), "moving": is_moving(key),
                                "repeat": a.repeat})
        return out

    count = Property(int, lambda self: len(ACTIONS), constant=True)
    rows = Property("QVariantList", _rows, notify=changed)
    sequences = Property("QVariantList", _sequences, notify=changed)
    capturing = Property(bool, lambda self: bool(self._capturing), notify=changed)
    backMoved = Property(bool, lambda self: self.keys()["leave"] != BY_ID["leave"].key, notify=changed)
    anyChanged = Property(bool, lambda self: bool(self._own), notify=changed)
    said = Property(str, lambda self: self._said, notify=changed)

    def _remote_hint(self):
        keys = self.keys()
        if any(keys[a.id] != a.key for a in ACTIONS if a.group == TV):
            return ""                            # (the list has them)
        return "On the keyboard: Ctrl with the arrows, Enter or Backspace"
    remoteHint = Property(str, _remote_hint, notify=changed)

    @Slot(str)
    def capture(self, action):
        """The next key is for this one."""
        self._capturing, self._said = action if action in BY_ID else "", ""
        self._own = self._stored()
        self.changed.emit()

    @Slot()
    def cancel(self):
        if self._capturing:
            self._capturing = ""
            self.changed.emit()

    @Slot(int, int)
    def press(self, key, modifiers):
        """A key, while one is asked for."""
        action = BY_ID.get(self._capturing)
        if action is None:
            return
        held = Qt.KeyboardModifiers(modifiers) & ~Qt.KeypadModifier
        if key == Qt.Key_Escape and held == Qt.NoModifier:
            return self.cancel()
        if key in (Qt.Key_Backspace, Qt.Key_Delete) and held == Qt.NoModifier:
            return self._save({action.id: ""}, f"{action.title} has no key now")
        sequence = pressed(key, modifiers)
        if sequence == "":
            return                               # Ctrl or Shift: the key itself is still to come
        if sequence is None:
            return self._say("VizGui can't use that key")
        if key in NEEDED and not _with_ctrl(sequence):
            return self._say("Tab and Enter are for moving around the window")
        self._own = self._stored()
        others = [a for a in ACTIONS if a.id != action.id and self.keys()[a.id] == sequence]
        self._save({**{a.id: "" for a in others}, action.id: sequence}, "".join(
            f"{shown(sequence)} was “{a.title}”, which has no key now" for a in others))

    @Slot(str)
    def reset(self, action):
        """The key it came with. Whoever has that by now loses it."""
        if action not in BY_ID:
            return
        default, self._own = BY_ID[action].key, self._stored()
        self._own.pop(action, None)
        self._settings.remove(f"keys/{action}")
        others = [a for a in ACTIONS if self._own.get(a.id) == default]
        self._save({a.id: "" for a in others}, "".join(
            f"{shown(default)} was “{a.title}”, which has no key now" for a in others))

    @Slot()
    def resetAll(self):
        for action in self._stored():
            self._settings.remove(f"keys/{action}")
        self._own.clear()
        self._save({}, "All keys are as they came")

    def _save(self, keys, said):
        for action, key in keys.items():
            if key == BY_ID[action].key:
                self._own.pop(action, None)
                self._settings.remove(f"keys/{action}")
            else:
                self._own[action] = key
                self._settings.setValue(f"keys/{action}", key)
        self._settings.sync()
        self._capturing = ""
        self._say(said)

    def _say(self, text):
        self._said = text
        self.changed.emit()
