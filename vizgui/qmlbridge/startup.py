"""The question VizGui asks when it starts and finds a VizGui server
running: connect to it, run standalone, or quit. Shown in the new style
(StartupWindow.qml) before the main window exists; "remember" saves the
answer (Settings → Server and phone → When a VizGui server is running)."""
import logging

from PySide6.QtCore import Property, QObject, QUrl, Signal, Slot
from PySide6.QtQml import QQmlApplicationEngine

from .app import QML_DIR, load_fonts

log = logging.getLogger(__name__)
CHOICES = ("connect", "standalone", "quit")


class StartupChoice(QObject):
    chosen = Signal(str)

    def __init__(self, where, parent=None, remember=None):
        super().__init__(parent)
        self._where = where
        self._remember = remember          # (choice) -> None; None: appearance.set_startup_choice

    where = Property(str, lambda self: self._where, constant=True)

    @Slot(str, bool)
    def choose(self, choice, remember=False):
        if choice not in CHOICES:
            return
        if remember and choice != "quit":
            save = self._remember
            if save is None:
                from ..appearance import set_startup_choice as save
            try:
                save(choice)
            except Exception:              # noqa: BLE001 - asked again next time
                log.warning("couldn't save the startup choice", exc_info=True)
        self.chosen.emit(choice)


def ask(app, where, done, qml_dir=QML_DIR):
    """Show the question; ``done(choice)`` once answered (closing it is
    "quit"). Returns the engine (keep it alive), or None if the window
    couldn't load, so the caller can ask the classic way."""
    load_fonts(qml_dir)
    engine = QQmlApplicationEngine(app)
    choice = StartupChoice(where, engine)
    engine.rootContext().setContextProperty("startup", choice)
    engine.load(QUrl.fromLocalFile(str(qml_dir / "StartupWindow.qml")))
    if not engine.rootObjects():
        log.error("the startup window didn't load; asking the classic way")
        engine.deleteLater()
        return None
    window = engine.rootObjects()[0]
    answered = []

    def finish(kind):
        if answered:
            return
        answered.append(kind)
        # The main window opens before this one closes, so the app (which
        # quits when its last window closes) keeps running.
        done(kind)
        window.close()
        engine.deleteLater()
    choice.chosen.connect(finish)
    window.closing.connect(lambda *_: finish("quit"))
    app._startup_engine = engine
    return engine
