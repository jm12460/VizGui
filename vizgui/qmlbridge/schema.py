"""Settings described as data, drawn by one QML row (SettingsPage's DataRow).

A ``Setting`` says where it goes, what it says and how to read and change
it; ``SchemaModel`` serves the rows to QML grouped by section and applies
changes. Adding a simple setting means adding one entry (see
``settings_rows``), with no QML. Flows with several steps use
``vizgui.setupflows`` and the flow window instead.
"""
from dataclasses import dataclass, field
from typing import Callable

from PySide6.QtCore import Property, QObject, Signal, Slot


def _always():
    return True


@dataclass(frozen=True)
class Button:
    label: str
    run: Callable[[], None]
    primary: bool = False
    outlined: bool = False
    when: Callable[[], bool] = _always


@dataclass(frozen=True)
class Setting:
    key: str                          # unique, e.g. "appearance.glass"
    section: str                      # the SettingsPage section it's listed in
    title: str
    detail: object = ""               # text, or a function returning it
    kind: str = "toggle"              # toggle | choice | text | buttons
    keywords: str = ""                # extra words the Find box matches
    get: Callable = None              # toggle: bool; choice: the chosen index
    set: Callable = None              # (new value)
    options: tuple = ()               # choice: the labels
    placeholder: str = ""             # text: shown while empty
    secret: bool = False              # text: hidden as you type (an API key)
    wide: bool = False                # text: take the row's width (else a short field)
    problem: Callable = None          # text: (typed) -> why it can't be saved, or None
    buttons: tuple = field(default=())   # Buttons after the control
    when: Callable[[], bool] = _always   # listed only while this is true

    def row(self, error=""):
        value = self.get() if self.get else None
        detail = self.detail() if callable(self.detail) else self.detail
        return {"key": self.key, "title": self.title, "detail": detail, "kind": self.kind,
                "keywords": self.keywords, "value": value,
                "valueLabel": self.options[value] if self.kind == "choice"
                and isinstance(value, int) and 0 <= value < len(self.options) else "",
                "options": [{"index": i, "label": label} for i, label in enumerate(self.options)],
                "placeholder": self.placeholder, "secret": self.secret, "wide": self.wide,
                "error": error,
                "buttons": [{"index": i, "label": b.label, "primary": b.primary, "outlined": b.outlined}
                            for i, b in enumerate(self.buttons) if b.when()]}


class SchemaModel(QObject):
    """``layout``: section -> the keys listed there (changes only when a row
    appears or goes, so QML doesn't rebuild rows on every value change).
    ``rows``: key -> the row's current title, value, buttons…

    Rows are built once per refresh and kept: every row in SettingsPage reads
    ``rows``, so building them on each read ran every setting's getters once
    per row, and ``changed`` is emitted only when a row really changed (the
    watched models, playback above all, change far more often than settings
    do)."""
    changed = Signal()
    layoutChanged = Signal()

    def __init__(self, settings=(), watch=(), parent=None):
        """``settings``: the Setting entries. ``watch``: signals after which
        their values are read again (the models they read from)."""
        super().__init__(parent)
        self._settings = list(settings)
        keys = [s.key for s in self._settings]
        if len(keys) != len(set(keys)):
            raise ValueError("two settings share a key")
        self._by_key = dict(zip(keys, self._settings))
        self._errors = {}                 # text rows: key -> why the typed value wasn't saved
        self._layout, self._rows = self._compute()
        for signal in watch:
            signal.connect(self._refresh)

    def _compute(self):
        """(layout, rows) for the settings listed now; each setting's
        ``when``, getters and button checks run once."""
        layout, rows = {}, {}
        for setting in self._settings:
            if setting.when():
                layout.setdefault(setting.section, []).append(setting.key)
                rows[setting.key] = setting.row(self._errors.get(setting.key, ""))
        return layout, rows

    def _refresh(self, *_):
        layout, rows = self._compute()
        if layout != self._layout:
            self._layout = layout
            self.layoutChanged.emit()
        if rows != self._rows:
            self._rows = rows
            self.changed.emit()

    layout = Property("QVariantMap", lambda self: self._layout, notify=layoutChanged)
    rows = Property("QVariantMap", lambda self: self._rows, notify=changed)

    @Slot(str, "QVariant")
    def setValue(self, key, value):
        setting = self._by_key.get(key)
        if setting is None or setting.set is None:
            return
        if setting.kind == "toggle":
            value = bool(value)
        elif setting.kind == "choice":
            value = int(value)
            if not 0 <= value < len(setting.options):
                return
        elif setting.kind == "text":
            value = str(value if value is not None else "")
            problem = setting.problem(value) if setting.problem else None
            if problem:
                self._errors[setting.key] = problem
                self._refresh()
                return
        self._errors.pop(setting.key, None)
        setting.set(value)
        self._refresh()

    @Slot(str, int)
    def press(self, key, index):
        setting = self._by_key.get(key)
        buttons = [b for b in setting.buttons if b.when()] if setting else []
        if 0 <= index < len(buttons):
            buttons[index].run()
            self._refresh()
