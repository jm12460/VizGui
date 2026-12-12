"""The remote panel: SmartCast TV keys + media transport, wired to the window."""
from functools import partial

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (QFrame, QLabel, QPushButton, QVBoxLayout,
                               QHBoxLayout, QGridLayout, QScrollArea, QWidget)

from ..smartcast import sc_key, KEYS
from ..paths import log
from ..qtasync import run_async
from .dpad import DPad


class _KeysArea(QScrollArea):
    """Scrolls the TV keys only when the window is too short for them, and
    otherwise asks for their full height so tall windows never scroll."""

    def sizeHint(self):
        w = self.widget()
        return QSize(super().sizeHint().width(),
                     w.sizeHint().height() if w else 0)

    def minimumSizeHint(self):
        return QSize(super().minimumSizeHint().width(), 96)


class RemotePanel(QFrame):
    """TV keys on top (they scroll in a short window) and the media transport
    pinned underneath, so Play/Pause/Stop stay on screen at any window size."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setObjectName("remote")
        self.setFixedWidth(208)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 16, 20, 16)
        outer.setSpacing(10)
        keys = QWidget(); keys.setObjectName("remotekeys")
        v = QVBoxLayout(keys)
        v.setContentsMargins(0, 2, 0, 2)
        v.setSpacing(10)
        self.keys_area = _KeysArea()
        self.keys_area.setObjectName("flat")
        self.keys_area.setFrameShape(QFrame.NoFrame)
        self.keys_area.setWidgetResizable(True)
        self.keys_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.keys_area.setWidget(keys)
        outer.addWidget(self.keys_area, 1)
        self._tv = []   # TV-only widgets, disabled when no SmartCast TV is paired
        self._vol = []  # volume keys: SmartCast TV, or the Cast receiver itself

        def rkey(label, cmd, group=None):
            b = QPushButton(label); b.setProperty("class", "rkey")
            b.clicked.connect(partial(self.send, cmd))
            (self._tv if group is None else group).append(b)
            return b

        # power + input
        top = QHBoxLayout()
        self.b_power = QPushButton("⏻"); self.b_power.setObjectName("power")
        self.b_power.setFixedSize(46, 46); self.b_power.setToolTip("Power")
        self.b_power.setAccessibleName("TV power")
        self.b_power.clicked.connect(partial(self.send, "power"))
        self._tv.append(self.b_power)
        top.addWidget(self.b_power); top.addStretch(1); top.addWidget(rkey("Input", "input"))
        v.addLayout(top)

        # circular clickpad
        self.dpad = DPad(146)
        self.dpad.setAccessibleName("TV navigation: arrow keys move, Enter is OK")
        self.dpad.pressed.connect(self.send)
        self._tv.append(self.dpad)
        drow = QHBoxLayout(); drow.addStretch(1); drow.addWidget(self.dpad); drow.addStretch(1)
        v.addLayout(drow)

        # back / home / menu / exit
        grid = QGridLayout(); grid.setSpacing(10)
        for i, (lab, cmd) in enumerate([("Back", "back"), ("Home", "home"),
                                        ("Menu", "menu"), ("Exit", "exit")]):
            grid.addWidget(rkey(lab, cmd), i // 2, i % 2)
        v.addLayout(grid)

        # volume rocker (left) + mute/info (right), each a joined two-button column
        def rockered(top_btn, bot_btn):
            top_btn.setProperty("rocker", "top"); bot_btn.setProperty("rocker", "bottom")
            col = QVBoxLayout(); col.setSpacing(0)
            col.addWidget(top_btn); col.addWidget(bot_btn)
            return col
        volr = QHBoxLayout(); volr.setSpacing(10)
        volr.addLayout(rockered(rkey("Vol +", "volup", self._vol),
                                rkey("Vol −", "voldown", self._vol)), 1)
        volr.addLayout(rockered(rkey("Mute", "mute", self._vol), rkey("Info", "info")), 1)
        v.addLayout(volr)

        # ---- media transport (always enabled - drives the cast session) ----
        v = outer        # pinned below the scrolling keys: always on screen
        div = QFrame(); div.setObjectName("divider"); div.setFixedHeight(1)
        v.addWidget(div)
        self.tgt_lbl = QLabel(""); self.tgt_lbl.setObjectName("dim")
        self.tgt_lbl.setAlignment(Qt.AlignCenter); self.tgt_lbl.setWordWrap(True)
        v.addWidget(self.tgt_lbl)

        # \ufe0e asks for the plain text glyph, not a colour emoji, so all six
        # transport keys match
        def mbtn(glyph, fn, tip, cls=None):
            b = QPushButton(glyph); b.setToolTip(tip); b.setAccessibleName(tip)
            if cls:
                b.setProperty("class", cls)
            b.clicked.connect(fn)
            return b

        skip = QHBoxLayout(); skip.setSpacing(10)
        skip.addWidget(mbtn("⏮\ufe0e", win.go_prev, "Previous"))
        self.b_playpause = mbtn("⏯\ufe0e", lambda: win._transport(win._t_playpause), "Play / Pause", "accent")
        skip.addWidget(self.b_playpause)
        skip.addWidget(mbtn("⏭\ufe0e", win.go_next, "Next"))
        v.addLayout(skip)
        tr = QHBoxLayout(); tr.setSpacing(10)
        self.b_rewind = mbtn("⏪\ufe0e", lambda: win._transport(win._t_rewind), "Back 30s")
        tr.addWidget(self.b_rewind)
        self.b_stop = mbtn("⏹\ufe0e", lambda: win._transport(win._t_stop), "Stop")
        tr.addWidget(self.b_stop)
        self.b_forward = mbtn("⏩\ufe0e", lambda: win._transport(win._t_forward), "Forward 30s")
        tr.addWidget(self.b_forward)
        v.addLayout(tr)

    def set_tv_enabled(self, on, volume=None):
        """TV keys need a SmartCast TV; volume keys also work through a Cast
        receiver (``volume``; defaults to ``on``)."""
        for w in self._tv:
            w.setEnabled(on)
        volume = on if volume is None else volume
        for w in self._vol:
            w.setEnabled(volume)
            w.setToolTip("" if on or not volume else "Cast volume")

    def set_target_label(self, name):
        self.tgt_lbl.setText(f"▶ playback → {name}")

    def set_playback_capabilities(self, capabilities):
        capabilities = capabilities or {}
        self.b_playpause.setEnabled(capabilities.get("pause", True))
        self.b_stop.setEnabled(capabilities.get("stop", True))
        self.b_rewind.setEnabled(capabilities.get("seek", True))
        self.b_forward.setEnabled(capabilities.get("seek", True))

    def send(self, cmd):
        """Delegate TV commands to the owning window/controller."""
        self.win.send_tv_key(cmd)
