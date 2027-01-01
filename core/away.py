"""Deep study of the programs the user works with, only while nobody is at the PC.

A task never waits for this. As soon as the user touches the mouse or keyboard, it ends.
"""

import ctypes
import re
import sqlite3
import threading
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import config
from core.safety import INTERRUPT_EVENT
from core.screen_som import Desktop, covers_monitor

STUDIED = "studied in depth"
# Known well enough, or nothing to study in them.
_SKIP = frozenset({"explorer", "claude", "python", "pythonw", "cmd", "powershell", "windowsterminal",
                   "searchhost", "applicationframehost", "lockapp", "", "started", "unknown"})
_NAMES = {"mspaint": "Paint", "winword": "Microsoft Word", "excel": "Microsoft Excel",
          "powerpnt": "Microsoft PowerPoint", "chrome": "Google Chrome", "msedge": "Microsoft Edge",
          "calculatorapp": "Calculator", "photos": "Microsoft Photos", "code": "Visual Studio Code"}


def seconds_away() -> float:
    """How long nobody has touched the mouse or keyboard."""
    if not config.IS_WINDOWS:
        return 0.0

    class LastInput(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint), ("time", ctypes.c_uint)]

    info = LastInput(ctypes.sizeof(LastInput), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    return ((ctypes.windll.kernel32.GetTickCount() - info.time) & 0xFFFFFFFF) / 1000


_TRIES = "CREATE TABLE IF NOT EXISTS away_tries (app TEXT PRIMARY KEY, times INTEGER NOT NULL, last REAL NOT NULL)"


def note_try(app: str, path: Path = config.MEMORY_DB, now: float | None = None) -> None:
    """Written down BEFORE it starts: an interruption, an error or a restart must never begin it all over again."""
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(_TRIES)
        db.execute("INSERT INTO away_tries VALUES (?, 1, ?) ON CONFLICT(app) DO UPDATE SET times = times + 1, last = excluded.last", (app.lower(), now if now is not None else time.time()))


def next_program(path: Path = config.MEMORY_DB, now: float | None = None) -> str | None:
    """The program used most in tasks that has not been studied in depth yet. None if it was tried often enough, or something was studied lately."""
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(_TRIES)
        tried = {app: times for app, times in db.execute("SELECT app, times FROM away_tries")}
        last = db.execute("SELECT MAX(last) FROM away_tries").fetchone()[0]
        if last is not None and 0 <= (now if now is not None else time.time()) - last < config.AWAY_PAUSE_H * 3600:
            return None
        used = db.execute("SELECT app_name, COUNT(*) FROM episodes GROUP BY app_name "
                          "ORDER BY COUNT(*) DESC").fetchall()
        done = {app for app, in db.execute("SELECT app FROM app_topics WHERE topic = ?", (STUDIED,))}
    for process, _ in used:
        if process.lower() in _SKIP:
            continue
        name = _NAMES.get(process.lower(), process)
        if tried.get(name.lower(), 0) >= config.AWAY_TRIES:
            continue
        words = set(re.findall(r"\w+", name.lower()))
        if not any(set(app.split()) <= words for app in done):
            return name
    return None


class AwayStudy:
    """Runs one program per absence, on the thread that would otherwise wait for a request."""

    def __init__(self, desktop: Desktop, study: Callable[[str], None],
                 away: Callable[[], float] = seconds_away,
                 program: Callable[[], str | None] = next_program, begun: Callable[[str], None] = note_try) -> None:
        self._desktop = desktop
        self._study = study
        self._away = away
        self._program = program
        self._begun = begun
        self._rested = True  # one program per absence

    def maybe(self) -> bool:
        """Study now if it disturbs nobody. True if it did."""
        away = self._away()
        if away < config.AWAY_S:
            self._rested = True
            return False
        if not config.LEARN_WHILE_AWAY or not self._rested:
            return False
        if covers_monitor(self._desktop.active_window()):
            return False  # a film or a presentation: somebody may be watching
        self._rested = False
        program = self._program()
        if program is None:
            return False
        self._begun(program)
        over = threading.Event()

        def watch() -> None:
            while not over.wait(0.1):
                if self._away() < 1.0:
                    INTERRUPT_EVENT.set()  # the user is back
                    return

        watcher = threading.Thread(target=watch, name="user back", daemon=True)
        watcher.start()
        window = self._desktop.active_window()
        try:
            self._study(program)
        finally:
            over.set()
            watcher.join(1)
            INTERRUPT_EVENT.clear()
            self._desktop.restore(window)
        return True
