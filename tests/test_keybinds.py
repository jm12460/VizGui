"""The window's keys: what they do, when they're someone else's, changing them."""
import pytest
from PySide6.QtCore import QMetaObject, QObject, QPoint, QPointF, QSettings, Qt
from PySide6.QtTest import QTest

from test_qml_interface import FakeBackend, interface, settle, _items  # noqa: F401
from vizgui.qmlbridge import keybinds
from vizgui.qmlbridge.keybinds import ACTIONS, KeybindsModel
from vizgui.qmlbridge.playback import PlaybackModel


@pytest.fixture
def model(tmp_path, qapp=None):
    return KeybindsModel(QSettings(str(tmp_path / "keys.ini"), QSettings.IniFormat))


def again(model):
    model._settings.sync()
    return KeybindsModel(QSettings(model._settings.fileName(), QSettings.IniFormat))


def press(model, action, key, held=Qt.NoModifier):
    model.capture(action)
    model.press(int(key), held.value)


# ── which key does what ───────────────────────────────────────────────────

def test_every_key_is_understood_and_used_once():
    from PySide6.QtGui import QKeySequence
    every = [k for a in ACTIONS for k in (a.key, *a.also)]
    assert len(every) == len(set(every))
    for key in every:
        assert QKeySequence(key).toString(QKeySequence.PortableText) == key, key


def test_a_new_key_is_kept_and_reset(model):
    press(model, "next", Qt.Key_J)
    assert model.keys()["next"] == "J" and not model.capturing and again(model).keys()["next"] == "J"
    press(model, "next", Qt.Key_N)                       # the one it came with: nothing is kept
    assert not model.anyChanged and again(model)._own == {}
    press(model, "next", Qt.Key_J); press(model, "stop", Qt.Key_K, Qt.ControlModifier)
    model.reset("next")
    assert model.keys()["next"] == "N" and again(model).keys()["stop"] == "Ctrl+K"
    model.resetAll()
    assert not again(model).anyChanged


def test_a_key_that_was_something_elses_moves(model):
    press(model, "stop", Qt.Key_N)
    assert model.keys()["stop"] == "N" and model.keys()["next"] == "" and "Next episode" in model.said
    assert again(model).keys()["next"] == ""
    model.reset("next")                                  # its own again, and Stop's no more
    assert model.keys()["next"] == "N" and model.keys()["stop"] == "" and "Stop" in model.said
    assert [s["id"] for s in model.sequences if s["sequence"] == "N"] == ["next"]


def test_a_later_versions_new_key_doesnt_take_yours(model, monkeypatch):
    press(model, "stop", Qt.Key_J)
    monkeypatch.setattr(keybinds, "ACTIONS", (*ACTIONS, keybinds.Action("new", "New", "Window", "J")))
    found = again(model)
    assert found.keys()["stop"] == "J" and found.keys()["new"] == ""


@pytest.mark.parametrize("key,held,says", [
    (Qt.Key_Tab, Qt.NoModifier, "Tab and Enter"), (Qt.Key_Return, Qt.NoModifier, "Tab and Enter"),
    (Qt.Key_unknown, Qt.NoModifier, "can't use"), (Qt.Key_Control, Qt.ControlModifier, "")])
def test_keys_that_cant_be_used_leave_it_waiting(model, key, held, says):
    press(model, "play", key, held)
    assert model.capturing and says in model.said and model.keys()["play"] == "Space"
    model.press(int(Qt.Key_Escape), 0)
    assert not model.capturing and not model.anyChanged


def test_no_key(model):
    press(model, "play", Qt.Key_Backspace)
    assert model.keys()["play"] == "" and again(model).keys()["play"] == ""
    assert next(r for r in model.rows if r["id"] == "play")["key"] == ""


@pytest.mark.parametrize("key,held,kept,shown", [
    (Qt.Key_Question, Qt.ShiftModifier, "?", "?"), (Qt.Key_J, Qt.ShiftModifier, "Shift+J", "Shift+J"),
    (Qt.Key_1, Qt.ControlModifier | Qt.KeypadModifier, "Ctrl+1", "Ctrl+1"),
    (Qt.Key_Left, Qt.AltModifier, "Alt+Left", "Alt+←"), (Qt.Key_Plus, Qt.ControlModifier, "Ctrl++", "Ctrl++")])
def test_what_a_press_is_called(model, key, held, kept, shown):
    press(model, "stop", key, held)
    assert model.keys()["stop"] == kept and keybinds.shown(kept) == shown


def test_a_damaged_setting_is_ignored(tmp_path):
    settings = QSettings(str(tmp_path / "keys.ini"), QSettings.IniFormat)
    settings.setValue("keys/play", "Ctrl+K, Ctrl+J"); settings.setValue("keys/next", ["a", "b"])
    model = KeybindsModel(settings)
    assert model.keys()["play"] == "Space" and model.keys()["next"] == "N"


# ── in the window ─────────────────────────────────────────────────────────

PLAYING = {"title": "Show S01E01.mkv", "path": "/m/e1.mkv", "pos": 600, "dur": 1300, "state": "PLAYING"}


@pytest.fixture
def window(interface):  # noqa: F811
    ui, root, warnings = interface
    status = dict(ui.backend.status, now=PLAYING, subs={"tracks": [{"i": 0, "label": "English"}, {"i": 1, "label": "Dutch"}]}, audio={"tracks": [{"label": "One"}]})
    ui.backend._set_status(status)
    ui.playback._nudged.setInterval(30)
    root.requestActivate()
    settle(100)
    ui.backend.sent.clear()

    def hit(key, held=Qt.NoModifier):
        QTest.keyClick(root, key, held)
        settle(60)
        said, ui.backend.sent[:] = list(ui.backend.sent), []
        return said
    yield ui, root, hit
    assert warnings == []


def find(root, name):
    return root.findChild(QObject, name) or next(o for o in _items(root) if o.objectName() == name)


def click(root, item):
    at = item.mapToScene(QPointF(item.width() / 2, item.height() / 2))
    QTest.mouseClick(root, Qt.LeftButton, Qt.NoModifier, QPoint(int(at.x()), int(at.y())))
    settle(60)


def test_the_keys_do_what_they_say(window):
    ui, root, hit = window
    assert hit(Qt.Key_Space) == [("transport", {"action": "playpause"})]
    assert hit(Qt.Key_N) == [("transport", {"action": "next"})]
    assert hit(Qt.Key_P) == [("transport", {"action": "prev"})]
    assert hit(Qt.Key_X) == [("transport", {"action": "stop"})]
    assert hit(Qt.Key_Up) == [("key", {"cmd": "volup"})]
    assert hit(Qt.Key_Down) == [("key", {"cmd": "voldown"})]
    assert hit(Qt.Key_M) == [("key", {"cmd": "mute"})]
    assert hit(Qt.Key_MediaNext) == [("transport", {"action": "next"})]
    assert hit(Qt.Key_F, Qt.ControlModifier) == [] and root.property("page") == "search"
    assert hit(Qt.Key_Comma, Qt.ControlModifier) == [] and root.property("page") == "settings"
    hit(Qt.Key_O, Qt.ControlModifier)
    assert root.property("page") == "files"


def test_what_the_player_cant_do_isnt_sent(window):
    ui, root, hit = window
    ui.backend._set_status(dict(ui.backend.status, volume=False, capabilities={"pause": False, "seek": False}))
    settle()
    assert [hit(k) for k in (Qt.Key_Space, Qt.Key_Right, Qt.Key_Up, Qt.Key_M)] == [[], [], [], []]


def test_arrows_go_on_and_back_in_one_jump(window):
    ui, root, hit = window
    for _ in range(3):
        QTest.keyClick(root, Qt.Key_Right)
    assert ui.playback.position == 630                    # shown right away
    settle(80)
    assert ui.backend.sent == [("jump", {"secs": 630, "path": PLAYING["path"]})]
    ui.backend._set_status(dict(ui.backend.status, now=dict(PLAYING, pos=602)))      # not there yet
    assert ui.playback.position in (630, 631)
    ui.backend.sent.clear()
    assert hit(Qt.Key_Left, Qt.ShiftModifier)[0][1]["secs"] in (570, 571)            # from there, not from 602
    ui.backend._set_status(dict(ui.backend.status, now=dict(PLAYING, pos=572)))
    assert ui.playback.position == 572


def test_arrows_near_the_end(window):
    ui, root, hit = window
    length = PLAYING["dur"]
    ui.backend._set_status(dict(ui.backend.status, now=dict(PLAYING, pos=length - 8, state="PAUSED")))
    assert hit(Qt.Key_Right) == [("jump", {"secs": length - 5, "path": PLAYING["path"]})]          # its very end would be the next one
    ui.backend._set_status(dict(ui.backend.status, now=dict(PLAYING, pos=length - 2, state="PAUSED")))
    assert hit(Qt.Key_Right) == []                                        # and never back
    assert hit(Qt.Key_Left) == [("jump", {"secs": length - 12, "path": PLAYING["path"]})]


@pytest.mark.parametrize("change", [{"target_index": 1}, {"now": dict(PLAYING, path="/media/other.mkv")}])
def test_a_jump_is_for_what_it_was_pressed_for(window, change):
    ui, root, hit = window
    status = ui.backend.status
    ui.backend._set_status(dict(status, targets=[{"name": "Den TV", "type": "cast"}] * 2, target_index=0))
    ui.backend.sent.clear()
    QTest.keyClick(root, Qt.Key_Right)
    ui.backend._set_status(dict(ui.backend.status, **change))             # before it was sent
    settle(80)
    assert ui.backend.sent == [] and ui.playback.position < 610


def test_typing_is_typing(window):
    ui, root, hit = window
    hit(Qt.Key_F, Qt.ControlModifier)
    field = next(o for o in _items(root) if o.property("cursorPosition") is not None and o.property("visible"))
    field.forceActiveFocus()
    settle()
    assert hit(Qt.Key_N) == hit(Qt.Key_Space) == hit(Qt.Key_M) == hit(Qt.Key_Left) == []
    assert field.property("text") == "n m"
    hit(Qt.Key_Escape)                                     # done typing (its own: clears it)
    hit(Qt.Key_Escape)
    if root.property("typing"):
        hit(Qt.Key_Escape)
    assert not root.property("typing") and hit(Qt.Key_N) == [("transport", {"action": "next"})]


def test_space_presses_the_button_the_tab_key_went_to(window):
    ui, root, hit = window
    button = next(o for o in _items(root) if o.property("tip") == "Next episode" and o.property("visible"))
    button.forceActiveFocus(Qt.TabFocusReason)
    settle()
    assert root.property("tabbed") and hit(Qt.Key_Space) == [("transport", {"action": "next"})]
    assert hit(Qt.Key_Return) == hit(Qt.Key_Enter) == [("transport", {"action": "next"})]
    stop = next(o for o in _items(root) if o.property("tip") == "Stop" and o.property("visible"))
    click(root, stop); ui.backend.sent.clear()             # with the mouse: it doesn't get the keys
    assert hit(Qt.Key_Space) == [("transport", {"action": "playpause"})]


def test_the_arrows_are_the_videos_also_after_a_click_on_the_remote(window):
    ui, root, hit = window
    remote = next(o for o in _items(root) if o.objectName() == "remotePanel" and o.property("visible"))
    for what in (next(o for o in _items(remote) if o.property("tip") == "Up"), remote):
        click(root, what); ui.backend.sent.clear()
        assert hit(Qt.Key_Left)[0][0] == "jump" and hit(Qt.Key_Down) == [("key", {"cmd": "voldown"})]
        assert hit(Qt.Key_Space) == [("transport", {"action": "playpause"})]


@pytest.mark.parametrize("key,cmd", [
    (Qt.Key_Up, "up"), (Qt.Key_Down, "down"), (Qt.Key_Left, "left"), (Qt.Key_Right, "right"),
    (Qt.Key_Return, "ok"), (Qt.Key_Enter, "ok"), (Qt.Key_Backspace, "back")])
def test_the_tvs_menus_have_keys_of_their_own(window, key, cmd):
    ui, root, hit = window
    assert hit(key, Qt.ControlModifier) == [("key", {"cmd": cmd})]
    hit(Qt.Key_F, Qt.ControlModifier)
    field = next(o for o in _items(root) if o.property("cursorPosition") is not None and o.property("visible"))
    field.forceActiveFocus(); settle()
    assert root.property("typing") and hit(key, Qt.ControlModifier) == []      # there it's the text field's


def test_without_a_paired_remote_those_keys_say_so(window):
    ui, root, hit = window
    said = []
    ui.status.toast.connect(lambda tone, text: said.append(text))
    ui.backend._set_status(dict(ui.backend.status, tv="", tv_keys=False))
    assert hit(Qt.Key_Up, Qt.ControlModifier) == [] and len(said) == 1 and "paired" in said[0]


def test_the_remote_says_which_keys_unless_theyre_changed(model):
    assert "Ctrl" in model.remoteHint
    press(model, "tv_ok", Qt.Key_J, Qt.ControlModifier)
    assert model.remoteHint == ""
    press(model, "tv_ok", Qt.Key_Return, Qt.ControlModifier)     # with Ctrl it can be chosen
    assert model.remoteHint and not model.anyChanged
    assert next(r["key"] for r in model.rows if r["id"] == "tv_ok") == "Ctrl+Enter"


def test_escape_goes_back_and_leaves_full_screen(window):
    ui, root, hit = window
    hit(Qt.Key_O, Qt.ControlModifier)
    hit(Qt.Key_F)
    assert root.visibility().name == "FullScreen"
    hit(Qt.Key_Escape)
    assert root.visibility().name != "FullScreen" and root.property("page") == "files"
    hit(Qt.Key_Escape)
    assert root.property("page") == "home"


def test_subtitles_are_chosen_with_the_arrows(window):
    ui, root, hit = window
    said = []
    ui.status.toast.connect(lambda tone, text: said.append(text))
    hit(Qt.Key_A)
    assert said == ["There's only one audio track"] and root.property("page") == "home"
    assert hit(Qt.Key_S) == [] and root.property("page") == "nowplaying"
    settle(100)
    assert hit(Qt.Key_Down) == [] and hit(Qt.Key_Down) == []       # Off, English, Dutch
    assert hit(Qt.Key_Return) == [("sub", {"i": 1})]
    settle(200)
    assert hit(Qt.Key_Down) == [("key", {"cmd": "voldown"})]       # closed: the volume again


def test_the_screen_is_chosen_with_the_arrows(window):
    ui, root, hit = window
    ui.backend._set_status(dict(ui.backend.status, target_index=1, targets=[
        {"name": "Den TV", "selectable": True}, {"name": "Loft TV", "selectable": True},
        {"name": "Private screen", "selectable": False, "hidden": True}, {"name": "VLC", "selectable": True}]))
    settle()
    assert hit(Qt.Key_T) == [] and hit(Qt.Key_Down) == []
    assert hit(Qt.Key_Return) == [("target", {"index": 3})]


def test_the_help_lists_them_and_leads_to_changing_one(window):
    ui, root, hit = window
    hit(Qt.Key_Question)                                   # (the test display doesn't take the Shift off, as real ones do)
    help_ = find(root, "keysHelp")
    assert help_.property("visible")
    texts = [o.property("text") for o in _items(root) if o.property("text")]
    assert "Play or pause" in texts and "Space" in texts and "Shift+→" in texts
    assert hit(Qt.Key_N) == []                              # (its window has the keys)
    QMetaObject.invokeMethod(find(root, "changeKeys"), "click")
    settle(500)
    assert not help_.property("visible") and root.property("page") == "settings"
    cap = find(root, "keyCap-next")
    click(root, cap)
    assert ui.keys.capturing and hit(Qt.Key_Space) == [] and ui.keys.keys()["next"] == "Space"
    assert ui.keys.keys()["play"] == "" and hit(Qt.Key_Space) == [("transport", {"action": "next"})]
    click(root, find(root, "keyCap-play"))
    assert hit(Qt.Key_Escape) == [] and not ui.keys.capturing and root.property("page") == "settings"
