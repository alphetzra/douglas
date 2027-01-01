"""Live control: the user can speak, type or take the mouse at any moment.

A pause keeps the plan. Work stops between two steps, within a few hundredths of a second, and
goes on exactly there. Only a new instruction makes Douglas think again.
"""

import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

import config

Intent = Literal["nothing", "stop", "pause", "go_on", "undo", "status", "later", "change"]
_POLITE = r"^\W*(?:(?:hey|ok|okay|please|douglass?|duglas|no|oh|um|uh|and|now|just|can you|could you)\W+)*"
_END = r"(?:\W+(?:please|now|douglas|for me|a (?:moment|second|minute|sec|bit)|there|here|it|that|this|" \
       r"right (?:now|there)|then))*\W*$"
_COMMANDS: tuple[tuple[Intent, str], ...] = (
    ("go_on", r"(?:go on|continue|carry on|resume|proceed|keep going|go ahead|unpause|you can go on|"
              r"that'?s? (?:fine|ok|okay|good)|never ?mind,? (?:go on|continue))"),
    ("pause", r"(?:pause|wait|hold on|hang on|hold it|one (?:moment|second|sec|minute)|"
              r"(?:give me|just) a (?:moment|second|minute|sec)|stop for a (?:moment|second|minute)|"
              r"don'?t move|freeze)"),
    ("stop", r"(?:stop|cancel|abort|quit|never ?mind|forget (?:it|about it)|stop (?:it|that|everything|"
             r"working|the task)|cancel (?:it|that|everything|the task)|enough|that'?s enough)"),
    ("undo", r"(?:undo|undo (?:it|that|this|the last (?:step|one|thing))|go back|go back (?:a|one) step|"
             r"take (?:it|that) back|revert|that(?:'s| is| was) (?:wrong|not (?:right|what i (?:want(?:ed)?"
             r"|meant?|said)))|wrong|not like that)"),
    ("status", r"(?:(?:what are you|what'?re you) (?:doing|up to)|how far are you|how (?:is|'s) it going|"
               r"what'?s? (?:is )?(?:the status|happening|taking so long)|are you (?:done|finished|ready|"
               r"there|still working)|how (?:much )?long(?:er)?(?: (?:will|does) it take)?|status|progress)"),
)
_LATER = re.compile(
    r"(?i)^\W*(?:and |ok |okay )*(?:(?:after|once|when) (?:that|this|you'?re (?:done|finished|ready)|"
    r"you are (?:done|finished)|you finish(?:ed)?)|afterwards|then|next|later)\b[\s,:]*(?P<what>.{4,})$",
    re.DOTALL)


def intent_of(text: str) -> tuple[Intent, str]:
    """What the user means by something said during a task. Decided at once, without the model."""
    if not re.search(r"\w", text):
        return "nothing", ""
    for intent, pattern in _COMMANDS:
        if re.match(f"(?i){_POLITE}{pattern}{_END}", text):
            return intent, ""
    later = _LATER.match(text)
    if later:
        return "later", later["what"].strip()
    return "change", text.strip()


@dataclass
class _Hold:
    since: float
    limit_s: float | None


class Control:
    """Whether work may go on right now. Safe to use from every thread."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._holds: dict[str, _Hold] = {}
        self._free = threading.Event()
        self._free.set()
        self.on_change: Callable[[set[str]], None] = lambda reasons: None

    def hold(self, reason: str, limit_s: float | None = None) -> None:
        """Pause for ``reason``. Holding again only renews the time limit."""
        with self._lock:
            new = reason not in self._holds
            self._holds[reason] = _Hold(self._clock(), limit_s)
            self._free.clear()
            reasons = set(self._holds)
        if new:
            if limit_s is not None:  # it must also end if nobody asks whether it is over
                threading.Thread(target=self._until_over, args=(reason,), name="pause", daemon=True).start()
            self.on_change(reasons)

    def _until_over(self, reason: str) -> None:
        while True:
            with self._lock:
                if reason not in self._holds:
                    return
            time.sleep(0.1)
            self.held  # noqa: B018  this ends what is over

    def release(self, reason: str | None = None) -> None:
        with self._lock:
            before = set(self._holds)
            if reason is None:
                self._holds.clear()
            else:
                self._holds.pop(reason, None)
            reasons = set(self._holds)
            if not reasons:
                self._free.set()
        if reasons != before:
            self.on_change(reasons)

    @property
    def held(self) -> bool:
        if self._free.is_set():
            return False
        with self._lock:
            over = [name for name, hold in self._holds.items()
                    if hold.limit_s is not None and self._clock() - hold.since >= hold.limit_s]
        for name in over:  # the user let go of the mouse, or a noise was no speech
            self.release(name)
        return not self._free.is_set()

    def wait(self, stop: Callable[[], bool]) -> float:
        """Return as soon as work may go on or ``stop`` is true; the seconds waited."""
        start = self._clock()
        while self.held and not stop():
            self._free.wait(0.02)
        return self._clock() - start


CONTROL = Control()


class HandsOn:
    """Notices the user's own hand on the mouse. Movements that a program made never count."""

    def __init__(self, busy: Callable[[], bool], control: Control = CONTROL,
                 on_island: Callable[[int, int], bool] = lambda x, y: False) -> None:
        self._busy = busy
        self._on_island = on_island  # a click there is meant for Douglas
        self._control = control
        self._from: tuple[int, int, float] | None = None
        self._listener = None

    def moved(self, x: int, y: int, now: float) -> None:
        """A bump of the table is not a hand: it takes a real movement within a short time."""
        if not self._busy() or self._on_island(x, y):
            self._from = None
            return
        if self._from is None or now - self._from[2] > 0.4:
            self._from = (x, y, now)
            return
        far = abs(x - self._from[0]) + abs(y - self._from[1])
        if far >= config.HANDS_ON_PIXELS or "hands" in self._control._holds:
            self._control.hold("hands", config.HANDS_OFF_S)
            self._from = (x, y, now)

    def pressed(self) -> None:
        if self._busy():
            self._control.hold("hands", config.HANDS_OFF_S)

    def start(self) -> None:
        from pynput import mouse

        def on_move(x: int, y: int, injected: bool = False) -> None:
            if not injected:
                self.moved(x, y, time.monotonic())

        def on_click(x: int, y: int, button: object, pressed: bool, injected: bool = False) -> None:
            if not injected and pressed and not self._on_island(x, y):
                self.pressed()

        self._listener = mouse.Listener(on_move=on_move, on_click=on_click)
        self._listener.daemon = True
        self._listener.start()

    def stop(self) -> None:
        if self._listener is not None:
            self._listener.stop()
            self._listener = None
