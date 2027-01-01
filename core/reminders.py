"""Reminders that Douglas speaks by itself, also while the microphone is off. They stay on this PC."""

import json
import re
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

import config
from core.privacy_guard import scrub
from core.vlm_client import VLMClient

Repeat = Literal["once", "every day", "weekdays", "every week"]
_NUMBERS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                       "fourteen fifteen sixteen seventeen eighteen nineteen".split())} | {
    "twenty": 20, "thirty": 30, "forty": 40, "forty five": 45, "fifty": 50, "sixty": 60, "ninety": 90, "a": 1, "an": 1}
_COUNT = r"(?P<n>\d+(?:\.\d+)?|" + "|".join(sorted(_NUMBERS, key=len, reverse=True)) + r")"
_UNIT = r"(?P<unit>seconds?|secs?|minutes?|mins?|hours?|days?)"
_AFTER = re.compile(rf"(?i)\b(?:in|after|for)\s+(?:(?P<half>half an hour|a quarter of an hour|an hour and a half)|"
                    rf"{_COUNT}[\s-]+{_UNIT}(?P<more>\s+and a half)?)\b")


@dataclass(frozen=True)
class Reminder:
    text: str
    at: str  # local time, 2027-01-31T17:00:00
    repeat: Repeat = "once"

    @property
    def when(self) -> datetime:
        return datetime.fromisoformat(self.at)


class When(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event: str = Field(max_length=120)  # first, so that the date is worked out from it
    what: str = Field(max_length=160)
    date: str = Field(max_length=10)
    time: str = Field(max_length=5)
    repeat: Repeat


_PROMPT = """You note a reminder for the user. NOW tells you the present date and time.
what: what to remind of, as a short phrase that fits after "Remember to" or "Reminder:", in the words of the user, from the user's view ("call your mother", not "call my mother"). Without the time.
event: if the day depends on an event that is written below, such as a birthday, that event with its date and the number of days before or after, for example "birthday 3 May, 1 day before: 2 May"; otherwise "".
date: the day as YYYY-MM-DD, worked out from NOW, the list of the next days or the event, always the next one that is still to come; "" if the user said no day. Say in what who or what is meant, with the name if it is known ("buy Laura a present").
time: the time of day as HH:MM in 24 hours. Morning is 09:00, noon 12:00, afternoon 15:00, evening 19:00, tonight 20:00. "" if the user said neither a time nor a part of the day.
repeat: "every day", "weekdays", "every week" only if the user says so, otherwise "once"."""


def seconds_until(text: str) -> float | None:
    """"in ten minutes" and "for 1.5 hours", counted by code and not by the model."""
    m = _AFTER.search(text)
    if m is None:
        return None
    if m["half"]:
        return {"half": 1800.0, "a qu": 900.0, "an h": 5400.0}[m["half"].lower()[:4]]
    number = m["n"].lower()
    count = float(_NUMBERS[number]) if number in _NUMBERS else float(number)
    size = {"s": 1, "m": 60, "h": 3600, "d": 86400}[m["unit"][0].lower()]
    return (count + (0.5 if m["more"] else 0)) * size


def understand_reminder(vlm: VLMClient, said: str, now: datetime, cancelled: Callable[[], bool], context: str = ""
                        ) -> Reminder | str | None:
    """The reminder, or a question to the user if the time is missing. None if cancelled."""
    after = seconds_until(said)
    is_timer = re.search(r"(?i)\b(?:timer|countdown)\b", said) is not None
    if is_timer and after is not None:
        m = _AFTER.search(said)
        assert m is not None
        return Reminder(f"Your timer of {re.sub(r'(?i)^(?:in|after|for) ', '', m[0])} is up",
                        (now + timedelta(seconds=after)).isoformat(timespec="seconds"))
    days = ", ".join(f"{(now + timedelta(days=i)):%A} {(now + timedelta(days=i)):%Y-%m-%d}" for i in range(8))
    note = vlm.ask(When, _PROMPT, f"NOW: {now:%A %Y-%m-%d %H:%M}\nNEXT DAYS: {days}\n{context}\nTHE USER SAID NOW: {said}", cancelled)
    if note is None:
        return None
    what = scrub(note.what.strip(" .")) or "what you wanted to do"
    if after is not None:
        return Reminder(what, (now + timedelta(seconds=after)).isoformat(timespec="seconds"), "once")
    try:
        clock = datetime.strptime(note.time, "%H:%M").time() if note.time else None
        day = datetime.strptime(note.date, "%Y-%m-%d").date() if note.date else None
    except ValueError:
        return "When shall I remind you?"
    if clock is None:
        if day is None or day == now.date():
            return "At what time shall I remind you?"
        clock = datetime.strptime("09:00", "%H:%M").time()
    at = datetime.combine(day or now.date(), clock)
    if at <= now:
        if day is not None and day < now.date():
            return "That time is already over. When shall I remind you?"
        at += timedelta(days=1)
    while note.repeat == "weekdays" and at.weekday() > 4:
        at += timedelta(days=1)
    return Reminder(what, at.isoformat(timespec="seconds"), note.repeat)


def spoken_time(at: datetime, now: datetime) -> str:
    clock = f"{at:%H:%M}"
    left = (at - now).total_seconds()
    if 0 <= left < 3600 and at.second != 0 or 0 <= left < 90:
        minutes = round(left / 60)
        return f"in {minutes} minute{'s' if minutes != 1 else ''}" if minutes else "in a moment"
    days = (at.date() - now.date()).days
    if days == 0:
        return f"at {clock}"
    if days == 1:
        return f"tomorrow at {clock}"
    if 1 < days < 7:
        return f"on {at:%A} at {clock}"
    return f"on {at.day} {at:%B} at {clock}"


def _next(reminder: Reminder, now: datetime) -> Reminder | None:
    if reminder.repeat == "once":
        return None
    at = reminder.when
    while at <= now or (reminder.repeat == "weekdays" and at.weekday() > 4):
        at += timedelta(days=7 if reminder.repeat == "every week" else 1)
    return replace(reminder, at=at.isoformat(timespec="seconds"))


class Reminders:
    """Kept in one small file, so that they survive a restart."""

    def __init__(self, path: Path = config.REMINDERS_FILE, clock: Callable[[], datetime] = datetime.now) -> None:
        self._path = path
        self._clock = clock
        self._lock = threading.Lock()
        self._all: list[Reminder] = []
        self._stop = threading.Event()
        try:
            self._all = [Reminder(**entry) for entry in json.loads(path.read_text("utf-8"))]
            for reminder in self._all:
                _ = reminder.when
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError):
            path.replace(path.with_suffix(".unreadable"))  # never overwritten silently
            self._all = []

    def _save(self) -> None:
        fresh = self._path.with_suffix(".new")
        fresh.write_text(json.dumps([asdict(r) for r in self._all], indent=1, ensure_ascii=False), "utf-8")
        fresh.replace(self._path)

    def now(self) -> datetime:
        return self._clock()

    def add(self, reminder: Reminder) -> None:
        with self._lock:
            self._all.append(reminder)
            self._all.sort(key=lambda r: r.at)
            self._save()

    def upcoming(self, within: timedelta | None = None) -> list[Reminder]:
        with self._lock:
            now = self._clock()
            return [r for r in self._all if within is None or r.when <= now + within]

    def matching(self, words: str) -> list[Reminder]:
        wanted = {w for w in re.findall(r"\w+", words.lower()) if len(w) > 2 and w not in _FILLER}
        found = [(len(wanted & set(re.findall(r"\w+", r.text.lower()))), r) for r in self.upcoming()]
        best = max((n for n, _ in found), default=0)
        return [r for n, r in found if n == best and n > 0]

    def remove(self, gone: list[Reminder]) -> None:
        with self._lock:
            self._all = [r for r in self._all if r not in gone]
            self._save()

    def take_due(self) -> list[Reminder]:
        """What is due now. Repeated ones move on to their next time."""
        with self._lock:
            now = self._clock()
            due = [r for r in self._all if r.when <= now]
            if due:
                self._all = [r for r in self._all if r.when > now] + [n for r in due if (n := _next(r, now)) is not None]
                self._all.sort(key=lambda r: r.at)
                self._save()
            return due

    def watch(self, tell: Callable[[list[Reminder]], None], may_speak: Callable[[], bool]) -> None:
        """Look at the clock once a second on a thread of its own."""
        def run() -> None:
            while not self._stop.wait(1.0):
                if may_speak():
                    due = self.take_due()
                    if due:
                        tell(due)
        threading.Thread(target=run, name="reminders", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()


_FILLER = frozenset("the that this about reminder reminders remind cancel delete remove forget please for and with".split())


def announcement(due: list[Reminder], now: datetime) -> str:
    """What to say, also for reminders that were missed because Douglas was not running."""
    parts = []
    for reminder in due[:5]:
        late = (now - reminder.when).total_seconds()
        text = reminder.text if reminder.text.startswith("Your timer") else f"Reminder: {reminder.text}"
        if late > 300:
            text += f". That was for {spoken_time(reminder.when, now).removeprefix('at ')}" if (
                reminder.when.date() == now.date()) else f". That was for {reminder.when:%A} at {reminder.when:%H:%M}"
        parts.append(text)
    if len(due) > 5:
        parts.append(f"And {len(due) - 5} more")
    return ". ".join(parts) + "."


def listed(reminders: list[Reminder], now: datetime) -> str:
    if not reminders:
        return "You have no reminders."
    items = [f"{spoken_time(r.when, now)}{', ' + r.repeat if r.repeat != 'once' else ''}, {r.text}" for r in reminders[:6]]
    more = f" And {len(reminders) - 6} more." if len(reminders) > 6 else ""
    count = "one reminder" if len(reminders) == 1 else f"{len(reminders)} reminders"
    return f"You have {count}: {'; '.join(items)}.{more}"
