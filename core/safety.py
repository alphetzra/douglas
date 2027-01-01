"""Kill-switch, risk classifier, confirmation gate and mouse-corner failsafe."""

import re
import threading
import time
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from typing import Any

import config

ABORT_EVENT = threading.Event()
"""Set by double-Esc or a screen corner. Stops the current task."""

INTERRUPT_EVENT = threading.Event()
"""Set when the user starts speaking. Pauses the task for a correction."""


# --- Risk classification ----------------------------------------------------
_RISK = re.compile(
    r"(?<!\w)(?:" + "|".join(config.HIGH_RISK_PATTERNS) + r")(?!\w)", re.IGNORECASE
)
_ALWAYS = re.compile(
    r"(?<!\w)(?:" + "|".join(config.ALWAYS_RISKY_PATTERNS) + r")(?!\w)", re.IGNORECASE)
_COMMAND = re.compile(
    r"\s*(" + "|".join(config.HIGH_RISK_COMMANDS) + r")(?:\s*$|\s+(?:[-/\"*.~]|\w:|\S*[.*\\/]))",
    re.IGNORECASE)
_INVISIBLE = re.compile(r"[\u00ad\u200b-\u200f\u2060\ufeff]")


def _normalise(text: str) -> str:
    text = _INVISIBLE.sub("", unicodedata.normalize("NFKC", text))
    text = re.sub(r"&(?=\w)", "", text)  # Win32 mnemonics such as "De&lete"
    text = re.sub(r"(?<=[a-zäöü])(?=[A-ZÄÖÜ])", " ", text)  # btnDelete
    return re.sub(r"[\s_]+", " ", text)


def find_risk(text: str) -> str | None:
    """Return the high-risk term contained in ``text``, or None."""
    text = _normalise(text)
    match = _RISK.search(text)
    if match:
        return match.group().lower()
    command = _COMMAND.match(text)
    return command.group(1).lower() if command else None


def find_entry_risk(label: str) -> str | None:
    """Risk of selecting a list entry, whose words often are a title and not a command."""
    text = _normalise(label).strip()
    always = _ALWAYS.search(text)
    if always:
        return always.group().lower()
    start = _RISK.match(text)
    if start and len(text.split()) <= 4 and not re.match(r"(?i)payment|zahlung", text):
        return start.group().lower()
    return None


def find_label_risk(labels: Iterable[str]) -> str | None:
    for label in labels:
        risk = find_risk(label)
        if risk:
            return risk
    return None


def find_command_risk(path: str) -> str | None:
    """Risk of a menu command such as "Edit > Delete". "Format Cells" formats no disk."""
    name = path.split(" > ")[-1]
    risk = find_entry_risk(name)
    if risk and risk.startswith("format") and not re.search(r"(?i)disk|drive|volume|card", name):
        return None
    return risk


_KEY_ALIASES = {
    "ctrlleft": "ctrl", "ctrlright": "ctrl", "shiftleft": "shift",
    "shiftright": "shift", "altleft": "alt", "altright": "alt",
    "winleft": "win", "winright": "win", "return": "enter", "del": "delete",
}


def canonical_key(key: str) -> str:
    return _KEY_ALIASES.get(key.strip().lower(), key.strip().lower())


def keys_are_risky(keys: Iterable[str]) -> bool:
    return frozenset(canonical_key(k) for k in keys) in config.HIGH_RISK_KEYS


# --- Human confirmation -----------------------------------------------------
_DENY_WORDS = re.compile(r"\b(?:no|nope|cancel|stop|abort|deny|don't)\b", re.IGNORECASE)


class ConfirmationGate:
    """Blocks the agent until a human answers. Every doubt resolves to "no"."""

    def __init__(
        self,
        notify: Callable[[str | None], None],
        timeout_s: float = config.CONFIRM_TIMEOUT_S,
        arm_delay_s: float = config.CONFIRM_ARM_DELAY_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._notify = notify
        self._timeout_s = timeout_s
        self._arm_delay_s = arm_delay_s
        self._clock = clock
        self._lock = threading.Lock()
        self._answered = threading.Event()
        self._approved = False
        self._armed_at: float | None = None
        self.practising = False  # nothing that needs a confirmation is ever part of an exercise

    @property
    def pending(self) -> bool:
        with self._lock:
            return self._armed_at is not None

    def request(self, description: str, timeout_s: float | None = None) -> bool:
        """Show ``description`` and wait for Y / N, voice, abort or timeout."""
        if ABORT_EVENT.is_set() or self.practising:
            return False
        with self._lock:
            self._approved = False
            self._answered.clear()
            # The delay stops a "y" the user was already typing from counting.
            self._armed_at = self._clock() + self._arm_delay_s
        try:
            self._notify(description)
            deadline = self._clock() + (timeout_s or self._timeout_s)
            while self._clock() < deadline and not ABORT_EVENT.is_set():
                if self._answered.wait(0.05):
                    break
            with self._lock:
                return self._approved and not ABORT_EVENT.is_set()
        finally:
            with self._lock:
                self._armed_at = None
            self._notify(None)

    def _answer(self, approved: bool) -> None:
        # Caller holds the lock. The first answer wins.
        if not self._answered.is_set():
            self._approved = approved
            self._answered.set()

    def offer_key(self, char: str, injected: bool = False) -> bool:
        """Handle a key press; True if it answered. Synthetic keys never can."""
        with self._lock:
            if self._armed_at is None or injected or self._clock() < self._armed_at:
                return False
            if char.lower() not in ("y", "n"):
                return False
            self._answer(char.lower() == "y")
            return True

    def offer_click(self, approved: bool) -> bool:
        """Handle a click on the island, which passes on clicks from a real mouse only."""
        with self._lock:
            if self._armed_at is None or (approved and self._clock() < self._armed_at):
                return False
            self._answer(approved)
            return True

    def offer_voice(self, text: str, started_at: float, during_playback: bool) -> None:
        """Handle speech. The agent's own voice must never approve anything."""
        words = re.sub(r"[^\w' ]+", "", text).strip().lower()
        with self._lock:
            if self._armed_at is None:
                return
            if _DENY_WORDS.search(words):
                self._answer(False)
            elif (words == config.CONFIRM_PHRASE and not during_playback
                  and started_at >= self._armed_at):
                self._answer(True)


# --- Kill switch ------------------------------------------------------------
class KillSwitch:
    """Global keyboard listener: double-Esc aborts, Y / N answers the gate."""

    def __init__(self, gate: ConfirmationGate, on_abort: Callable[[], None],
                 on_typing: Callable[[], None] = lambda: None) -> None:
        self._gate = gate
        self._on_typing = on_typing
        self._on_abort = on_abort
        self._last_esc = float("-inf")
        self._esc_down = False
        self._listener: Any = None

    def press_escape(self, now: float) -> bool:
        """Register one physical Esc press; True when it completes a double tap."""
        if self._esc_down:  # auto-repeat while the key is held
            return False
        self._esc_down = True
        if now - self._last_esc <= config.DOUBLE_ESC_WINDOW_S:
            self._last_esc = float("-inf")
            ABORT_EVENT.set()
            self._on_abort()
            return True
        self._last_esc = now
        return False

    def release_escape(self) -> None:
        self._esc_down = False

    def start(self) -> None:
        from pynput import keyboard

        def on_press(key: Any, injected: bool = False) -> None:
            if injected:
                return
            if key == keyboard.Key.esc:
                self.press_escape(time.monotonic())
            elif self._gate.pending:
                if getattr(key, "char", None):
                    self._gate.offer_key(key.char, injected)
            else:
                self._on_typing()

        def on_release(key: Any, injected: bool = False) -> None:
            if key == keyboard.Key.esc and not injected:
                self.release_escape()

        def windows_filter(message: int, data: Any) -> bool:
            # Swallow the answering Y / N so it is not typed into the active app.
            if message in (0x100, 0x104) and data.vkCode in (0x59, 0x4E):
                if self._gate.offer_key(chr(data.vkCode), bool(data.flags & 0x10)):
                    self._listener.suppress_event()
            return True

        options = {"win32_event_filter": windows_filter} if config.IS_WINDOWS else {}
        self._listener = keyboard.Listener(on_press=on_press, on_release=on_release, **options)
        self._listener.daemon = True
        self._listener.start()
        self._listener.wait()

    def stop(self) -> None:
        if self._listener is not None:
            self._listener.stop()
            self._listener = None


# --- Mouse-corner failsafe --------------------------------------------------
def in_corner(
    position: tuple[int, int],
    monitors: Sequence[tuple[int, int, int, int]],
    margin: int = config.CORNER_MARGIN_PX,
) -> bool:
    """True if the pointer sits in a corner of any (left, top, width, height)."""
    x, y = position
    return any(
        (abs(x - left) <= margin or abs(x - (left + width - 1)) <= margin)
        and (abs(y - top) <= margin or abs(y - (top + height - 1)) <= margin)
        for left, top, width, height in monitors
    )
