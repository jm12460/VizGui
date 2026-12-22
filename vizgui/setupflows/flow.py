"""Step-by-step setup flows that know nothing about the interface.

A flow is a generator. It yields what it needs next and gets the answer
back from ``yield``:

* ``Ask``: a question for the person; the answer is the typed text (when
  the step has a field), the index of the chosen option (when it has
  choices), or ``None`` (just Continue).
* ``Work``: a slow call (network, pairing); the driver runs it away from
  the interface thread and sends back its return value, or throws its
  exception into the flow at the ``yield``.

It ends by returning ``Done`` (with the result to save) or ``Failed``.
Cancelling closes the generator, so ``finally`` blocks run.

Drivers: ``run_sync`` below (tests, scripts) and the QML one in
``vizgui.qmlbridge.flows``. A classic-window driver would be a third; the
flows don't change.
"""
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass(frozen=True)
class Ask:
    heading: str
    text: str = ""
    field: str = ""                 # label of a text field; "" = no field
    default: str = ""               # the field's starting text
    placeholder: str = ""
    secret: bool = False            # password-style field
    choices: tuple = ()             # option labels; the answer is the chosen index
    action: str = "Continue"        # the main button (unused with choices)
    error: str = ""                 # shown above the step, e.g. after a wrong code


@dataclass(frozen=True)
class Work:
    text: str                       # what's happening, e.g. "Connecting to the TV…"
    call: Callable[[], Any] = field(repr=False)


@dataclass(frozen=True)
class Done:
    text: str
    result: Any = None


@dataclass(frozen=True)
class Failed:
    text: str


def outcome(stop):
    """The Done/Failed a finished flow returned (``StopIteration.value``);
    a flow that just returns counts as done."""
    value = stop.value
    return value if isinstance(value, (Done, Failed)) else Done("", value)


def run_sync(flow, answers=()):
    """Drive ``flow`` to the end with scripted ``answers`` (one per Ask),
    running Work calls inline. Returns ``(outcome, asked)``, where ``asked``
    lists the Ask steps seen. Runs out of answers -> the flow is cancelled
    and ``(None, asked)`` comes back."""
    answers = list(answers)
    asked = []
    send, error = None, None
    while True:
        try:
            step = flow.throw(error) if error is not None else flow.send(send)
        except StopIteration as stop:
            return outcome(stop), asked
        send, error = None, None
        if isinstance(step, Work):
            try:
                send = step.call()
            except Exception as exc:          # noqa: BLE001 - handed to the flow
                error = exc
        elif isinstance(step, Ask):
            asked.append(step)
            if not answers:
                flow.close()
                return None, asked
            send = answers.pop(0)
        else:
            raise TypeError(f"a flow yielded {step!r}, not Ask or Work")
