"""Runs a setup flow (vizgui.setupflows) for QML: one at a time, shown by
FlowWindow.qml. The window reads the current step from these properties and
answers with submit(text) / choose(index) / submitForm(values) / cancel()."""
import time
from dataclasses import replace

from PySide6.QtCore import Property, QObject, Signal, Slot

from ..paths import log
from ..qtasync import run_async
from ..setupflows.flow import Ask, Done, Failed, Form, Work, blanks, outcome


class FlowModel(QObject):
    changed = Signal()

    def __init__(self, parent=None, run=run_async):
        super().__init__(parent)
        self._run = run
        self._flow = None
        self._title = ""
        self._step = None                 # Ask, Work, Done or Failed
        self._on_done = None
        self._seq = 0                     # a cancelled flow's late Work result is ignored
        self._steps = 0                   # counts steps, so the window resets its field

    # ── what the window shows ──────────────────────────────────────────────

    def _kind(self):
        return {Ask: "ask", Form: "form", Work: "work", Done: "done",
                Failed: "failed"}.get(type(self._step), "")

    def _ask(self, name, default):
        return getattr(self._step, name, default) if isinstance(self._step, Ask) else default

    def _fields(self):
        if not isinstance(self._step, Form):
            return []
        return [{"key": f.key, "label": f.label, "kind": f.kind, "default": f.default,
                 "placeholder": f.placeholder, "hint": f.hint, "optional": f.optional,
                 "options": [{"index": i, "label": label} for i, label in enumerate(f.options)],
                 "hints": list(f.hints),
                 "showIfKey": f.show_if[0] if f.show_if else "",
                 "showIfValue": f.show_if[1] if f.show_if else None}
                for f in self._step.fields]

    active = Property(bool, lambda self: self._step is not None, notify=changed)
    stepId = Property(int, lambda self: self._steps, notify=changed)
    title = Property(str, lambda self: self._title, notify=changed)
    kind = Property(str, _kind, notify=changed)
    heading = Property(str, lambda self: getattr(self._step, "heading", ""), notify=changed)
    text = Property(str, lambda self: getattr(self._step, "text", ""), notify=changed)
    error = Property(str, lambda self: getattr(self._step, "error", "")
                     if isinstance(self._step, (Ask, Form)) else "", notify=changed)
    fields = Property("QVariantList", _fields, notify=changed)
    fieldLabel = Property(str, lambda self: self._ask("field", ""), notify=changed)
    fieldDefault = Property(str, lambda self: self._ask("default", ""), notify=changed)
    placeholder = Property(str, lambda self: self._ask("placeholder", ""), notify=changed)
    secret = Property(bool, lambda self: self._ask("secret", False), notify=changed)
    choices = Property("QVariantList", lambda self: list(self._ask("choices", ())), notify=changed)
    action = Property(str, lambda self: getattr(self._step, "action", "Continue")
                      if isinstance(self._step, (Ask, Form)) else "Continue", notify=changed)

    # ── driving ────────────────────────────────────────────────────────────

    def start(self, title, flow, on_done=None):
        """Run ``flow``; ``on_done(result)`` gets Done's result (not on
        Failed or cancel). A flow already running is cancelled first."""
        self.cancel()
        self._title, self._flow, self._on_done = title, flow, on_done
        self._seq += 1
        self._started_at = time.monotonic()
        log.info("flow %r started", title)
        self._advance(None, None)

    def _since(self):
        return time.monotonic() - getattr(self, "_started_at", time.monotonic())

    def _advance(self, send, error):
        try:
            step = self._flow.throw(error) if error is not None else self._flow.send(send)
        except StopIteration as stop:
            self._finish(outcome(stop))
            return
        except Exception as exc:              # noqa: BLE001 - a flow bug shouldn't hang the window
            self._finish(Failed(f"Something went wrong: {exc}"))
            return
        self._step = step
        self._steps += 1
        # Timings for slow-window reports: each step as it's shown, and for
        # work, how long the call took and how long its result then waited
        # for the window's thread.
        log.info("flow %r: %s step shown at +%.3f s", self._title, self._kind(), self._since())
        self.changed.emit()
        if isinstance(step, Work):
            seq = self._seq
            finished = {}

            def work():
                began = time.monotonic()
                try:
                    return False, step.call()
                except Exception as exc:          # noqa: BLE001 - thrown into the flow
                    return True, exc
                finally:
                    finished["at"] = time.monotonic()
                    log.info("flow %r: work %r returned after %.3f s", self._title, step.text,
                             finished["at"] - began)

            def done(result):
                if "at" in finished:
                    log.info("flow %r: work result reached the window %.3f s later",
                             self._title, time.monotonic() - finished["at"])
                if seq != self._seq or self._flow is None:
                    return                         # cancelled meanwhile
                failed, value = result
                self._advance(None, value) if failed else self._advance(value, None)
            self._run(work, done)

    def _finish(self, end):
        self._flow = None
        self._step = end
        self._steps += 1
        callback, self._on_done = self._on_done, None
        self.changed.emit()
        if isinstance(end, Done) and callback is not None:
            callback(end.result)

    @Slot(str)
    def submit(self, text):
        if isinstance(self._step, Ask) and not self._step.choices:
            self._advance(text if self._step.field else None, None)

    @Slot("QVariantMap")
    def submitForm(self, values):
        """The form's answers. A required field left blank asks again, naming it."""
        if not isinstance(self._step, Form):
            return
        values = {f.key: values.get(f.key, f.default) for f in self._step.fields}
        for f in self._step.fields:
            if f.kind == "choice":
                values[f.key] = int(values[f.key] or 0)
        missing = blanks(self._step, values)
        if missing:
            self._step = replace(self._step, error=f"Fill in {', '.join(missing)}.")
            self.changed.emit()
            return
        self._advance(values, None)

    @Slot(int)
    def choose(self, index):
        if isinstance(self._step, Ask) and 0 <= index < len(self._step.choices):
            self._advance(index, None)

    @Slot()
    def cancel(self):
        """Stop the flow (if running) and close the window."""
        flow, self._flow, self._on_done = self._flow, None, None
        self._seq += 1
        if flow is not None:
            flow.close()
        if self._step is not None:
            self._step = None
            self.changed.emit()
