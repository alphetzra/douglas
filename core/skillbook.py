"""The book of Windows: what an expert can do, each skill done directly and checked by reading the result back.

A skill either did what it says, or it raises Trouble and says what is wrong. It never hopes. What can be taken
back is remembered, so that "put it back" works. What cannot be undone asks first.
"""

import json
import os
import re
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import config
from core import consent, filework, tidy, winfacts as facts
from core.apps import find_app
from core.board import Board, Table
from core.windows_pages import PAGES
from core.winparts import Box, Win


class Trouble(RuntimeError):
    """What did not work, in words for the user."""


@dataclass
class Told:
    text: str
    rows: list[tuple[str, str]] = field(default_factory=list)
    aloud: bool = False  # an answer; a change is seen and needs no words


@dataclass
class Ask:
    """One step of a request, filled in completely."""

    programs: list[str] = field(default_factory=list)
    where: str = ""
    screen: str = ""
    number: int = -1
    text: str = ""
    folder: str = ""  # where to look for files
    place: str = ""  # the folder they are in, or where something new shall be
    to: str = ""  # the folder they go to, or the new name


Do = Callable[["Hand", Ask], Told]


@dataclass(frozen=True)
class Skill:
    name: str
    chapter: str
    what: str
    say: str  # an example
    do: Do
    needs: str = ""  # "program", "programs", "number", "text"


BOOK: dict[str, Skill] = {}
CHAPTERS = ("Windows on the screen", "Desktops", "Sound and music", "Screen and looks", "Files and folders", "Programs", "Starting with Windows", "Storage",
            "Network", "Printers and power", "The PC itself", "Finding and fixing problems", "Quick tools", "Scenes and undo", "Understanding files")


def skill(name: str, chapter: int, what: str, say: str, needs: str = "") -> Callable[[Do], Do]:
    def add(do: Do) -> Do:
        BOOK[name] = Skill(name, CHAPTERS[chapter], what, say, do, needs)
        return do
    return add


# --- The hand that does it ------------------------------------------------------------------
_PROCESS = {"word": "winword", "powerpoint": "powerpnt", "edge": "msedge", "paint": "mspaint", "file explorer": "explorer", "files": "explorer", "explorer": "explorer",
            "terminal": "windowsterminal", "vs code": "code", "visual studio code": "code", "teams": "ms-teams", "whatsapp": "whatsapp.root", "browser": "chrome",
            "google chrome": "chrome", "task manager": "taskmgr", "calculator": "calculator", "settings": "settings", "outlook": "outlook", "onenote": "onenote"}


class Hand:
    def __init__(self, parts: Any, desktop: Any, confirm: Callable[[str], bool], folders: Callable[[], dict[str, Path]],
                 stop: Callable[[], bool] = lambda: False, scenes: Path | None = None) -> None:
        self.parts, self.desktop, self.confirm, self.folders, self.stop = parts, desktop, confirm, folders, stop
        self.scenes_file = scenes or config.SCENES_FILE
        self.back: list[tuple[str, Callable[[], None]]] = []  # how to undo, the newest last
        self.made: list[Path] = []  # new folders
        self.mind: Any = None  # reads files and knows what they are about
        self.ask: Callable[[str], str] = lambda question: ""  # a harmless question to the user
        self.say: Callable[[str], None] = lambda text: None  # what is being done
        self.know_how: Callable[[str], str] = lambda work: ""  # how the best do a kind of work
        self.judge: consent.Judge = lambda question, answer, proposed: consent.plain(answer) or consent.Meaning(means="unclear", wish="", reply="")
        self.show: Callable[[Board], bool] = lambda board: False  # in the window; whether there is one
        self.think: Callable[[str, str], None] = lambda what, more: None  # remembers a thought for the user to see
        self.thoughts: Callable[[], Board | None] = lambda: None  # what was thought and done for the last request
        self.plan: tuple[Path, frozenset[Path], tidy.Plan, float] | None = None  # shown, but not answered yet
        self.reading: list[Path] = []  # the files that were just talked about
        self.context = ""  # what was said before
        self.copied = False  # whether those are copies, so that the originals could be meant as well
        self.given: list[Path] = []  # handed over with the present request: that is what "this" means
        self.touched: list[Path] = []  # what "it" and "them" mean after something was done with files

    def agrees(self, question: str, proposed: str = "") -> bool:
        """Whether the user says yes, in whatever words."""
        return consent.agreed(lambda q: self.ask(q), self.judge, question, proposed)

    # Finding windows
    def windows(self, name: str) -> list[Win]:
        """The windows of a program by the name people use, the one in front first."""
        wanted = re.sub(r"(?i)^(?:the |my |microsoft |google )+|\s+(?:window|app|program)$", "", name.strip()).lower()
        every = self.parts.windows()
        if wanted in ("", "this", "it", "current", "active", "this window", "here"):
            return [win for win in every if not win.minimized][:1]
        process = _PROCESS.get(wanted, wanted.replace(" ", ""))
        return ([win for win in every if win.process in (process, wanted)]
                or [win for win in every if re.split(r"\s[-–—|]\s", win.title)[-1].strip().lower() == wanted]
                or [win for win in every if len(wanted) > 3 and re.search(rf"\b{re.escape(wanted)}\b", win.title.lower())])

    def window(self, name: str, start: bool = True) -> Win:
        """One window of a program, started if it is not open."""
        found = self.windows(name)
        if found:
            return found[0]
        if not start:
            raise Trouble(f"{name or 'That'} is not open")
        try:
            app = find_app(name, self.desktop.installed_apps())
        except ValueError as error:
            raise Trouble(str(error)) from error
        before = {win.handle for win in self.parts.windows()}
        self.desktop.launch(app)
        until = time.monotonic() + config.APP_START_TIMEOUT_S
        while time.monotonic() < until and not self.stop():
            new = [win for win in self.parts.windows() if win.handle not in before]
            named = [win for win in new if win in self.windows(name)]
            if named or new and time.monotonic() > until - config.APP_START_TIMEOUT_S / 2:
                time.sleep(0.25)  # it still finds its own size
                return (named or new)[0]
            time.sleep(0.1)
        raise Trouble(f"{app.name} did not open")

    # Places on the screen
    def screen(self, win: Win | None, which: str = "") -> Box:
        every = self.parts.screens()
        def share(box: Box) -> int:
            if win is None:
                return 0
            a, b = box, win.box
            return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
        now = every[0] if win is None or win.minimized else max(every, key=share)
        if which == "main screen":
            return every[0]
        if which == "left screen":
            return min(every)
        if which == "right screen":
            return max(every)
        if which == "other screen":
            if len(every) < 2:
                raise Trouble("There is only one screen")
            return every[(every.index(now) + 1) % len(every)]
        return now

    def place(self, moves: Sequence[tuple[Win, Box]]) -> None:
        """Move windows together and make sure that they really are there."""
        before = [(win.handle, win.box, win.minimized, win.maximized) for win, _ in moves]

        def back() -> None:
            self.parts.glide([(handle, box) for handle, box, small, _ in before if not small and self.parts.exists(handle)])
            for handle, _, small, big in before:
                if (small or big) and self.parts.exists(handle):
                    self.parts.show(handle, "minimize" if small else "maximize")
        self.parts.glide([(win.handle, box) for win, box in moves])
        for win, box in moves:
            wrong = self._off(win.handle, box)
            if wrong:  # some programs need a second push after they were maximised
                self.parts.glide([(win.handle, box)], 0.0)
                time.sleep(0.12)
                wrong = self._off(win.handle, box)
            if wrong:
                self.back.append(("the windows", back))
                raise Trouble(f"{title(win)} {wrong}")
        self.back.append(("the windows", back))

    def _off(self, handle: int, box: Box) -> str:
        until = time.monotonic() + 0.6
        while time.monotonic() < until:
            now = self.parts.box(handle)
            if all(abs(a - b) <= 16 for a, b in zip(now, box)):
                return ""
            time.sleep(0.03)
        near = abs(now[0] - box[0]) <= 16 and abs(now[1] - box[1]) <= 16
        return "cannot be made that small" if near and now[2] - now[0] > box[2] - box[0] else "did not let itself be moved"


def called(name: str) -> str:
    return "my own thinking (llama-server)" if name.startswith(("llama", "ollama")) else name


def title(win: Win) -> str:
    known = {"winword": "Word", "powerpnt": "PowerPoint", "msedge": "Edge", "mspaint": "Paint", "explorer": "File Explorer", "windowsterminal": "Terminal", "code": "Visual Studio Code",
             "ms-teams": "Teams", "whatsapp.root": "WhatsApp", "taskmgr": "Task Manager", "onenote": "OneNote"}
    return known.get(win.process, win.process.title())


PLACES: dict[str, tuple[float, float, float, float]] = {
    "left": (0, 0, .5, 1), "right": (.5, 0, 1, 1), "top": (0, 0, 1, .5), "bottom": (0, .5, 1, 1), "top left": (0, 0, .5, .5), "top right": (.5, 0, 1, .5),
    "bottom left": (0, .5, .5, 1), "bottom right": (.5, .5, 1, 1), "left third": (0, 0, 1 / 3, 1), "middle third": (1 / 3, 0, 2 / 3, 1), "right third": (2 / 3, 0, 1, 1),
    "left two thirds": (0, 0, 2 / 3, 1), "right two thirds": (1 / 3, 0, 1, 1), "middle": (.15, .1, .85, .9), "whole screen": (0, 0, 1, 1)}
SCREENS = ("", "this screen", "other screen", "left screen", "right screen", "main screen")


def part_of(area: Box, share: Sequence[float]) -> Box:
    wide, high = area[2] - area[0], area[3] - area[1]
    return (round(area[0] + wide * share[0]), round(area[1] + high * share[1]), round(area[0] + wide * share[2]), round(area[1] + high * share[3]))


def grid(count: int, wide: bool = True) -> list[tuple[float, float, float, float]]:
    """Fair shares for any number of windows, without a gap."""
    if count == 3:
        return [(0, 0, .5, 1), (.5, 0, 1, .5), (.5, .5, 1, 1)]
    rows = max(1, round((count / 1.8) ** .5)) if wide else count
    found, left = [], count
    for row in range(rows):
        here = -(-left // (rows - row))
        found += [(i / here, row / rows, (i + 1) / here, (row + 1) / rows) for i in range(here)]
        left -= here
    return found


def _several(hand: Hand, ask: Ask, least: int = 2) -> list[Win]:
    if ask.programs:
        found: list[Win] = []
        for name in ask.programs:
            fresh = [win for win in hand.windows(name) if win.handle not in {f.handle for f in found}]
            found.append(fresh[0] if fresh else hand.window(name))
    else:
        found = [win for win in hand.parts.windows() if not win.minimized]
    if len(found) < least:
        raise Trouble("There are not enough open windows for that")
    return found


# --- 1 Windows on the screen -------------------------------------------------------------------
@skill("put", 0, "put one program at a place of the screen or on another screen (where, screen)", "Put Chrome on the left", "program")
def _put(hand: Hand, ask: Ask) -> Told:
    win = hand.window(ask.programs[0])
    where = ask.where or "whole screen"
    if where == "whole screen":
        return _maximize(hand, ask)
    hand.place([(win, part_of(hand.screen(win, ask.screen), PLACES[where]))])
    hand.parts.activate(win.handle)
    return Told(f"{title(win)} is {'in the ' if where == 'middle' else 'on the '}{where}{f', {ask.screen}' if ask.screen not in ('', 'this screen') else ''}")


@skill("side_by_side", 0, "two or more programs next to each other", "Excel and Chrome side by side", "programs")
def _side(hand: Hand, ask: Ask) -> Told:
    wins = _several(hand, ask)[:4]
    area = hand.screen(None if ask.screen == "main screen" else wins[0], ask.screen)
    hand.place([(win, part_of(area, (i / len(wins), 0, (i + 1) / len(wins), 1))) for i, win in enumerate(wins)])
    for win in reversed(wins):
        hand.parts.activate(win.handle)
    return Told(" and ".join(title(win) for win in wins) + " are side by side")


@skill("arrange_all", 0, "arrange all open windows neatly without overlap, on every screen", "Arrange my windows")
def _grid(hand: Hand, ask: Ask) -> Told:
    wins = _several(hand, ask)[:12]
    groups: dict[Box, list[Win]] = {}
    for win in wins:
        groups.setdefault(hand.screen(win, ask.screen), []).append(win)
    hand.place([(win, part_of(area, share)) for area, group in groups.items() for win, share in zip(group, grid(len(group)))])
    return Told(f"{len(wins)} windows are in order")


@skill("one_big_rest_small", 0, "one program large on the left, the other windows stacked beside it", "Chrome big and the rest beside it", "program")
def _main(hand: Hand, ask: Ask) -> Told:
    big = hand.window(ask.programs[0])
    area = hand.screen(big, ask.screen)
    rest = [w for w in hand.parts.windows() if not w.minimized and w.handle != big.handle and hand.screen(w) == hand.screen(big)][:4]
    hand.place([(big, part_of(area, (0, 0, .66 if rest else 1, 1))), *[(w, part_of(area, (.66, i / len(rest), 1, (i + 1) / len(rest)))) for i, w in enumerate(rest)]])
    hand.parts.activate(big.handle)
    return Told(f"{title(big)} has the big place")


@skill("cascade", 0, "all windows overlapping like a fan", "Fan out my windows")
def _cascade(hand: Hand, ask: Ask) -> Told:
    wins = _several(hand, ask)[:10]
    area = hand.screen(wins[0], ask.screen)
    hand.place([(win, part_of(area, (.05 + .035 * i, .04 + .035 * i, .62 + .035 * i, .66 + .035 * i))) for i, win in enumerate(reversed(wins))])
    return Told(f"{len(wins)} windows are fanned out")


@skill("maximize", 0, "make a window fill its screen", "Make Excel full size", "program")
def _maximize(hand: Hand, ask: Ask) -> Told:
    win = hand.window(ask.programs[0] if ask.programs else "")
    if ask.screen not in ("", "this screen"):
        hand.place([(win, part_of(hand.screen(win, ask.screen), PLACES["middle"]))])
    _shown(hand, win, "maximize", lambda w: w.maximized)
    hand.parts.activate(win.handle)
    return Told(f"{title(win)} fills the screen")


def _shown(hand: Hand, win: Win, how: str, right: Callable[[Win], bool]) -> None:
    hand.parts.show(win.handle, how)
    until = time.monotonic() + 1.2
    while time.monotonic() < until:
        now = next((w for w in hand.parts.windows() if w.handle == win.handle), None)
        if now is not None and right(now):
            old = "minimize" if win.minimized else "maximize" if win.maximized else "restore"
            hand.back.append((title(win), lambda: hand.parts.show(win.handle, old)))
            return
        time.sleep(0.04)
    raise Trouble(f"{title(win)} did not react")


@skill("minimize", 0, "put a window away to the taskbar", "Minimise Teams", "program")
def _minimize(hand: Hand, ask: Ask) -> Told:
    wins = [w for name in ask.programs or [""] for w in (hand.windows(name) or [hand.window(name, start=False)]) if not w.minimized]
    for win in wins:
        _shown(hand, win, "minimize", lambda w: w.minimized)
    return Told(f"{title(wins[0])} is put away" if wins else "It was already put away")


@skill("restore", 0, "bring back a minimised window or make a full one normal again", "Bring Excel back", "program")
def _restore(hand: Hand, ask: Ask) -> Told:
    win = hand.window(ask.programs[0] if ask.programs else "")
    _shown(hand, win, "restore", lambda w: not w.minimized and (win.minimized or not w.maximized))
    hand.parts.activate(win.handle)
    return Told(f"{title(win)} is back")


@skill("focus_on", 0, "put everything away except one program", "Only leave Word open in front of me", "program")
def _focus(hand: Hand, ask: Ask) -> Told:
    keep = {hand.window(name).handle for name in ask.programs or [""]}
    away = [w for w in hand.parts.windows() if not w.minimized and w.handle not in keep]
    _put_away(hand, away)
    hand.parts.activate(next(iter(keep)))
    return Told(f"{len(away)} other window{'s are' if len(away) != 1 else ' is'} put away")


def _put_away(hand: Hand, wins: Sequence[Win]) -> None:
    for win in wins:
        hand.parts.show(win.handle, "minimize")
    hand.back.append(("the windows", lambda: [hand.parts.show(w.handle, "maximize" if w.maximized else "quietly") for w in reversed(wins) if hand.parts.exists(w.handle)]))
    until, away = time.monotonic() + 1.5, {w.handle for w in wins}
    while any(w.handle in away and not w.minimized for w in hand.parts.windows()):
        if time.monotonic() > until:
            raise Trouble("Not every window let itself be put away")
        time.sleep(0.05)


@skill("show_desktop", 0, "put all windows away and show the desktop", "Show my desktop")
def _desktop(hand: Hand, ask: Ask) -> Told:
    _put_away(hand, [w for w in hand.parts.windows() if not w.minimized])
    return Told("The desktop is free. Say put it back for your windows")


@skill("switch_to", 0, "bring an open program to the front, or open it", "Go to Excel", "program")
def _switch(hand: Hand, ask: Ask) -> Told:
    win = hand.window(ask.programs[0])
    if not hand.parts.activate(win.handle):
        raise Trouble(f"Windows did not let {title(win)} come to the front")
    return Told(f"{title(win)} is in front")


@skill("other_screen", 0, "move a window to the other screen and keep its place there", "Move this to the other screen", "program")
def _other(hand: Hand, ask: Ask) -> Told:
    win = hand.window(ask.programs[0] if ask.programs else "")
    old, new = hand.screen(win), hand.screen(win, ask.screen if ask.screen not in ("", "this screen") else "other screen")
    share = [(win.box[0] - old[0]) / (old[2] - old[0]), (win.box[1] - old[1]) / (old[3] - old[1]), (win.box[2] - old[0]) / (old[2] - old[0]), (win.box[3] - old[1]) / (old[3] - old[1])]
    if win.maximized or not all(-.05 <= s <= 1.05 for s in share):
        share = list(PLACES["middle"])
    hand.place([(win, part_of(new, [min(max(s, 0), 1) for s in share]))])
    if win.maximized:
        hand.parts.show(win.handle, "maximize")
    return Told(f"{title(win)} is on the other screen")


@skill("swap_places", 0, "two windows change places", "Swap Chrome and Excel", "programs")
def _swap(hand: Hand, ask: Ask) -> Told:
    a, b = _several(hand, ask)[:2]
    hand.place([(a, b.box), (b, a.box)])
    return Told(f"{title(a)} and {title(b)} have changed places")


@skill("swap_screens", 0, "everything from the left screen goes to the right one and the other way round", "Swap my two screens")
def _swap_screens(hand: Hand, ask: Ask) -> Told:
    screens = hand.parts.screens()
    if len(screens) != 2:
        raise Trouble("For that I need exactly two screens")
    moves = []
    for win in (w for w in hand.parts.windows() if not w.minimized):
        old = hand.screen(win)
        new = screens[1 - screens.index(old)]
        moves.append((win, tuple(v + (new[i % 2] - old[i % 2]) for i, v in enumerate(win.box))))
    big = [win for win, _ in moves if win.maximized]
    hand.place([(win, box if not win.maximized else part_of(hand.screen(None) if hand.screen(win) != screens[0] else screens[1], PLACES["middle"])) for win, box in moves])  # type: ignore[misc]
    for win in big:
        hand.parts.show(win.handle, "maximize")
    return Told("The screens have swapped their windows")


@skill("gather", 0, "bring all windows to one screen, for example when a monitor is off", "Bring all windows to the main screen")
def _gather(hand: Hand, ask: Ask) -> Told:
    area = hand.screen(None, ask.screen if ask.screen not in ("", "this screen", "other screen") else "main screen")
    wins = [w for w in hand.parts.windows() if not w.minimized and hand.screen(w) != area]
    if not wins:
        return Told("They are all there already")
    hand.place([(w, part_of(area, (.06 + .03 * (i % 8), .05 + .03 * (i % 8), .7 + .03 * (i % 8), .75 + .03 * (i % 8)))) for i, w in enumerate(wins)])
    return Told(f"{len(wins)} window{'s are' if len(wins) > 1 else ' is'} back on this screen")


@skill("keep_on_top", 0, "keep a window above all others", "Keep the calculator on top", "program")
def _on_top(hand: Hand, ask: Ask, on: bool = True) -> Told:
    win = hand.window(ask.programs[0] if ask.programs else "")
    before = hand.parts.on_top(win.handle)
    if hand.parts.on_top(win.handle, on) != on:
        raise Trouble(f"{title(win)} does not allow that")
    hand.back.append((title(win), lambda: hand.parts.on_top(win.handle, before)))
    return Told(f"{title(win)} {'stays on top' if on else 'is a normal window again'}")


@skill("not_on_top", 0, "a window no longer stays above the others", "The calculator needs not stay on top", "program")
def _not_on_top(hand: Hand, ask: Ask) -> Told:
    return _on_top(hand, ask, False)


@skill("what_is_open", 0, "say which windows are open", "What do I have open?")
def _open_list(hand: Hand, ask: Ask) -> Told:
    names = Counter(title(w) for w in hand.parts.windows())
    text = ", ".join(f"{name} {n} times" if n > 1 else name for name, n in names.most_common(12))
    return Told(f"Open are {text}." if names else "Nothing is open.", aloud=True)


# --- 2 Desktops ----------------------------------------------------------------------------------
def _desk(hand: Hand, keys: Sequence[str], right: Callable[[tuple[int, int], tuple[int, int]], bool], wrong: str) -> tuple[int, int]:
    before = hand.parts.desktops()
    hand.parts.keys(*keys)
    until = time.monotonic() + 1.5
    while time.monotonic() < until:
        now = hand.parts.desktops()
        if right(before, now):
            return now
        time.sleep(0.05)
    raise Trouble(wrong)


@skill("new_desktop", 1, "add an empty virtual desktop and go there", "Give me a fresh desktop")
def _new_desk(hand: Hand, ask: Ask) -> Told:
    count, _ = _desk(hand, ("ctrl", "win", "d"), lambda a, b: b[0] > a[0], "Windows did not add a desktop")
    return Told(f"This is a new, empty desktop, number {count}")


@skill("next_desktop", 1, "go to the desktop on the right", "Next desktop")
def _next_desk(hand: Hand, ask: Ask) -> Told:
    return Told(f"Desktop {_desk(hand, ('ctrl', 'win', 'right'), lambda a, b: b[1] > a[1], 'This is the last desktop')[1]}")


@skill("previous_desktop", 1, "go to the desktop on the left", "Back to the previous desktop")
def _previous_desk(hand: Hand, ask: Ask) -> Told:
    return Told(f"Desktop {_desk(hand, ('ctrl', 'win', 'left'), lambda a, b: b[1] < a[1], 'This is the first desktop')[1]}")


@skill("close_desktop", 1, "close this virtual desktop; its windows move to the one beside it", "Close this desktop")
def _close_desk(hand: Hand, ask: Ask) -> Told:
    if hand.parts.desktops()[0] < 2:
        raise Trouble("There is only one desktop")
    count, _ = _desk(hand, ("ctrl", "win", "f4"), lambda a, b: b[0] < a[0], "Windows did not close the desktop")
    return Told(f"Closed. {count} left, and no window is lost")


@skill("which_desktop", 1, "say which desktop is shown and how many there are", "Which desktop is this?")
def _which_desk(hand: Hand, ask: Ask) -> Told:
    count, now = hand.parts.desktops()
    return Told(f"This is desktop {now} of {count}." if now else f"There are {count} desktops.", aloud=True)


# --- 3 Sound and music ------------------------------------------------------------------------------
def _loud(hand: Hand, percent: int) -> Told:
    before = hand.parts.volume()
    percent = min(max(percent, 0), 100)
    if abs(hand.parts.volume(percent) - percent) > 1:
        raise Trouble("The sound device does not let its volume be changed")
    hand.back.append(("the volume", lambda: hand.parts.volume(before)))
    quiet = hand.parts.muted() and percent > 0
    return Told(f"Volume {percent}" + (", but the sound is muted. Say unmute" if quiet else ""))


@skill("volume", 2, "set the volume to a number from 0 to 100", "Volume to 30", "number")
def _volume(hand: Hand, ask: Ask) -> Told:
    return _loud(hand, ask.number)


@skill("louder", 2, "a bit louder, or by a number", "Louder")
def _louder(hand: Hand, ask: Ask) -> Told:
    return _loud(hand, hand.parts.volume() + (ask.number if 0 < ask.number <= 100 else 10))


@skill("quieter", 2, "a bit quieter, or by a number", "Turn it down a little")
def _quieter(hand: Hand, ask: Ask) -> Told:
    return _loud(hand, hand.parts.volume() - (ask.number if 0 < ask.number <= 100 else 10))


@skill("mute", 2, "switch the sound off", "Mute")
def _mute(hand: Hand, ask: Ask, on: bool = True) -> Told:
    before = hand.parts.muted()
    if hand.parts.muted(on) != on:
        raise Trouble("The sound device did not react")
    hand.back.append(("the sound", lambda: hand.parts.muted(before)))
    return Told("The sound is off" if on else f"The sound is on, volume {hand.parts.volume()}")


@skill("unmute", 2, "switch the sound on again", "Sound on")
def _unmute(hand: Hand, ask: Ask) -> Told:
    return _mute(hand, ask, False)


@skill("how_loud", 2, "say how loud it is", "How loud is it?")
def _how_loud(hand: Hand, ask: Ask) -> Told:
    return Told(f"The volume is {hand.parts.volume()}{', and the sound is muted' if hand.parts.muted() else ''}.", aloud=True)


@skill("play_pause", 2, "pause or go on with music or video in any program", "Pause the music")
def _play(hand: Hand, ask: Ask, key: str = "play_pause", text: str = "Pressed play and pause") -> Told:
    hand.parts.media_key(key)  # a player answers by itself; Windows does not say what it did
    return Told(text)


@skill("next_track", 2, "next song", "Next song")
def _next(hand: Hand, ask: Ask) -> Told:
    return _play(hand, ask, "next_track", "Next one")


@skill("previous_track", 2, "previous song", "Play the last song again")
def _previous(hand: Hand, ask: Ask) -> Told:
    return _play(hand, ask, "previous_track", "The one before")


# --- 4 Screen and looks ---------------------------------------------------------------------------------
def _light(hand: Hand, change: Callable[[int], int]) -> Told:
    before = hand.parts.brightness()
    if not before:
        raise Trouble("Your screen does not let programs change its brightness. Use the buttons on the screen")
    wanted = min(max(change(round(sum(before) / len(before))), 0), 100)
    now = hand.parts.brightness(wanted)
    if not any(abs(value - wanted) <= 3 for value in now):
        raise Trouble("The screen did not change its brightness")
    hand.back.append(("the brightness", lambda: hand.parts.brightness(round(sum(before) / len(before)))))
    return Told(f"Brightness {wanted}" + (f" on {len(now)} screens" if len(now) > 1 else ""))


@skill("brightness", 3, "set the brightness of the screens to a number from 0 to 100", "Brightness 60", "number")
def _brightness(hand: Hand, ask: Ask) -> Told:
    return _light(hand, lambda now: ask.number)


@skill("brighter", 3, "a bit brighter, or by a number", "Make the screen brighter")
def _brighter(hand: Hand, ask: Ask) -> Told:
    return _light(hand, lambda now: now + (ask.number if 0 < ask.number <= 100 else 15))


@skill("dimmer", 3, "a bit darker, or by a number", "The screen is too bright")
def _dimmer(hand: Hand, ask: Ask) -> Told:
    return _light(hand, lambda now: now - (ask.number if 0 < ask.number <= 100 else 15))


def _switch_setting(hand: Hand, name: str, wish: bool, yes: str, no: str) -> Told:
    setting = getattr(hand.parts, name)
    before = setting()
    if before != wish and setting(wish) != wish:
        raise Trouble("Windows did not keep that setting")
    if before != wish:
        hand.back.append((yes if wish else no, lambda: setting(before)))
    return Told(yes if wish else no)


@skill("dark_mode", 3, "dark colours for Windows and programs", "Dark mode")
def _dark(hand: Hand, ask: Ask) -> Told:
    return _switch_setting(hand, "dark", True, "Dark mode is on", "Light mode is on")


@skill("light_mode", 3, "light colours for Windows and programs", "Light mode")
def _light_mode(hand: Hand, ask: Ask) -> Told:
    return _switch_setting(hand, "dark", False, "Dark mode is on", "Light mode is on")


@skill("hide_taskbar", 3, "the taskbar hides until the mouse comes near", "Hide the taskbar")
def _hide_bar(hand: Hand, ask: Ask) -> Told:
    return _switch_setting(hand, "taskbar_hides", True, "The taskbar hides itself", "The taskbar stays")


@skill("show_taskbar", 3, "the taskbar is always visible", "Keep the taskbar visible")
def _show_bar(hand: Hand, ask: Ask) -> Told:
    return _switch_setting(hand, "taskbar_hides", False, "The taskbar hides itself", "The taskbar stays")


@skill("my_screens", 3, "say how many screens there are and how large", "What screens do I have?")
def _screens(hand: Hand, ask: Ask) -> Told:
    every = hand.parts.screens()
    return Told(f"You have {len(every)} screen{'s' if len(every) > 1 else ''}, with " + " and ".join(f"{b[2] - b[0]} by {b[3] - b[1]}" for b in every) + " points of room.", aloud=True)


def _wait(hand: Hand, what: str, minutes: int) -> Told:
    before = facts.waits(what)
    if facts.waits(what, minutes) != minutes:
        raise Trouble("Windows did not keep that. Perhaps your company decides it")
    if before is not None:
        hand.back.append(("the waiting time", lambda: facts.waits(what, before)))
    name = "The screen turns off" if what == "screen" else "The PC goes to sleep"
    return Told(f"{name} after {minutes} minutes" if minutes else f"{name.replace('turns', 'never turns').replace('goes', 'never goes')} by itself")


@skill("screen_off_after", 3, "after how many minutes the screen turns off; 0 for never", "Turn the screen off after 10 minutes", "number")
def _screen_off(hand: Hand, ask: Ask) -> Told:
    return _wait(hand, "screen", ask.number)


# --- 5 Files and folders ------------------------------------------------------------------------------------
_SHELL = {"recycle bin": "RecycleBinFolder", "this pc": "MyComputerFolder", "startup": "startup", "fonts": "fonts", "printers": "PrintersFolder", "network": "NetworkPlacesFolder",
          "screenshots": "Screenshots", "apps": "AppsFolder", "recent": "recent"}


def _places(hand: Hand, ask: Ask) -> list[Path]:
    known = hand.folders()
    named = [path for name, path in known.items() if re.search(rf"\b{name.rstrip('s')}s?\b", ask.folder.lower())] if ask.folder else []
    return named or [path for name, path in known.items() if name != "home"]


def _opened(hand: Hand, start: Callable[[], None], name: str) -> None:
    before = {(w.handle, w.title) for w in hand.parts.windows()}
    front = next(iter(hand.parts.windows()), None)
    start()
    until = time.monotonic() + 6
    while time.monotonic() < until:
        now = hand.parts.windows()
        if {(w.handle, w.title) for w in now} - before or (now and front and now[0].handle != front.handle):
            return
        time.sleep(0.08)
    raise Trouble(f"{name} did not open")


@skill("open_folder", 4, "open a folder (text: its name, always, such as downloads, recycle bin or Holiday; place: the folder it is in, if that is said): downloads, documents, desktop, pictures, music, videos, recycle bin, this pc, startup, fonts, screenshots or any other", "Open my downloads", "text")
def _folder(hand: Hand, ask: Ask) -> Told:
    wanted = re.sub(r"(?i)\b(?:my|the|folder)\b", "", ask.text).strip().lower()
    known = hand.folders()
    place = next((path for name, path in known.items() if wanted.rstrip("s") == name.rstrip("s")), None)
    if _THESE.match(wanted or "it") and hand.touched:
        place = hand.touched[0] if hand.touched[0].is_dir() else hand.touched[0].parent
    if place is None and wanted in _SHELL:
        _opened(hand, lambda: os.startfile(f"shell:{_SHELL[wanted]}"), wanted)
        return Told(f"{wanted.capitalize()} is open")
    if place is None:
        try:
            place = _where(hand, f"{ask.text} in {ask.place}" if ask.place and ask.place.lower() not in ask.text.lower() else ask.text)
        except filework.FileTrouble as error:
            raise Trouble(str(error)) from error
    _opened(hand, lambda: os.startfile(place), place.name)
    return Told(f"{place.name} is open")


def _rows(files: Sequence[facts.Found]) -> list[tuple[str, str]]:
    return [(f.path.name, f"{facts.size_said(f.size)}, {datetime.fromtimestamp(f.changed):%d %b %Y}, in {f.path.parent.name}") for f in files[:7]]


_KIND = re.compile(r"(?i)\b(pictures?|photos?|images?|videos?|films?|music|songs?|documents?|pdfs?|spreadsheets?|excel|presentations?|programs?|archives?|zips?)\b")
_KIND_NAME = {"photo": "pictures", "image": "pictures", "picture": "pictures", "film": "videos", "video": "videos", "song": "music", "music": "music", "document": "documents", "pdf": "documents",
              "spreadsheet": "spreadsheets", "excel": "spreadsheets", "presentation": "presentations", "program": "programs", "archive": "archives", "zip": "archives"}


@skill("find_files", 4, "find files by words of their name (text), a kind such as pictures or pdf (text), and how many days old at most (number)", "Find the pdf about insurance from this month", "text")
def _find(hand: Hand, ask: Ask) -> Told:
    kind = _KIND.search(ask.text)
    words = " ".join(w for w in re.findall(r"\w+", _KIND.sub("", ask.text)) if w.lower() not in ("the", "a", "my", "from", "about", "file", "files", "called", "named", "of", "with", "and"))
    name = _KIND_NAME.get(kind[1].lower().rstrip("s"), "") if kind else ""
    hits = facts.search(_places(hand, ask), words, name, max(ask.number, 0), hand.stop)
    if kind and kind[1].lower().startswith("pdf"):
        hits = [f for f in hits if f.path.suffix.lower() == ".pdf"]
    if not hits:
        return Told("I find no such file in your folders.", aloud=True)
    return Told(f"I found {len(hits)}. The newest is {hits[0].path.stem}, in {hits[0].path.parent.name}.", _rows(hits), aloud=True)


@skill("newest_files", 4, "the files that were changed or downloaded last", "What did I download last?")
def _newest(hand: Hand, ask: Ask) -> Told:
    downloads = re.search(r"(?i)download", ask.text) and hand.folders().get("downloads")
    hits = facts.search([downloads] if downloads else _places(hand, ask), "", "", 0, hand.stop)
    return Told(f"The newest is {hits[0].path.name}." if hits else "There are no files.", _rows(hits), aloud=True)


@skill("open_newest", 4, "open the file that was downloaded last", "Open my last download")
def _open_newest(hand: Hand, ask: Ask) -> Told:
    hits = [f for f in facts.search([hand.folders()["downloads"]], "", "", 0, hand.stop) if f.path.suffix.lower() not in (".crdownload", ".tmp", ".part")]
    if not hits:
        raise Trouble("There is nothing in your downloads")
    file = hits[0].path
    if file.suffix.lower() in (".exe", ".msi", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".scr", ".lnk", ".reg", ".com", ".hta", ".jar"):
        raise Trouble(f"{file.name} is a program. Start such a thing yourself if you trust it")
    _opened(hand, lambda: os.startfile(file), file.name)
    return Told(f"{file.name} is open")


@skill("biggest_files", 4, "the largest files in the user's folders", "Which files are the biggest?")
def _biggest(hand: Hand, ask: Ask) -> Told:
    files, _ = facts.biggest(_places(hand, ask), hand.stop)
    if not files:
        raise Trouble("I found no files")
    return Told(f"The largest is {files[0].path.name} with {facts.size_said(files[0].size)}.", _rows(files), aloud=True)


@skill("same_files", 4, "files that exist twice, byte for byte", "Do I have duplicate files?")
def _twins(hand: Hand, ask: Ask) -> Told:
    groups = facts.twins(_places(hand, ask), hand.stop)
    if not groups:
        return Told("I found no large file that exists twice.", aloud=True)
    waste = sum(g[0].size * (len(g) - 1) for g in groups)
    return Told(f"{len(groups)} files exist more than once. That wastes {facts.size_said(waste)}. I have not deleted anything.",
                [(g[0].path.name, f"{len(g)} times {facts.size_said(g[0].size)}: {', '.join(f.path.parent.name for f in g[:3])}") for g in groups[:7]], aloud=True)


@skill("show_file_endings", 4, "show endings such as .txt", "Show file extensions")
def _endings(hand: Hand, ask: Ask) -> Told:
    return _switch_setting(hand, "file_endings", True, "File endings are shown", "File endings are hidden")


@skill("hide_file_endings", 4, "hide endings such as .txt", "Hide file extensions")
def _no_endings(hand: Hand, ask: Ask) -> Told:
    return _switch_setting(hand, "file_endings", False, "File endings are shown", "File endings are hidden")


@skill("show_hidden_files", 4, "show hidden files and folders", "Show hidden files")
def _hidden(hand: Hand, ask: Ask) -> Told:
    return _switch_setting(hand, "hidden_files", True, "Hidden files are shown", "Hidden files are hidden again")


@skill("hide_hidden_files", 4, "do not show hidden files and folders", "Hide the hidden files again")
def _not_hidden(hand: Hand, ask: Ask) -> Told:
    return _switch_setting(hand, "hidden_files", False, "Hidden files are shown", "Hidden files are hidden again")


@skill("screenshot", 4, "save a picture of the screens or of one window", "Take a screenshot")
def _shot(hand: Hand, ask: Ask) -> Told:
    if hand.desktop.sensitive_rects():
        raise Trouble("Something private is on the screen, so I take no picture")
    from PIL import ImageGrab
    win = hand.window(ask.programs[0], start=False) if ask.programs else None
    picture = ImageGrab.grab(win.box if win else None, all_screens=True)
    place = hand.folders()["pictures"] / "Screenshots"
    place.mkdir(parents=True, exist_ok=True)
    file = place / f"Screenshot {datetime.now():%Y-%m-%d %H.%M.%S}.png"
    picture.save(file)
    if file.stat().st_size < 100:
        raise Trouble("The picture could not be saved")
    return Told(f"Saved as {file.name} in Pictures, Screenshots")


# Working with files -----------------------------------------------------------------------------------------------
_THESE = re.compile(r"(?i)^(?:(?:this|these|the|it|them|that|those|my|selected|marked|file|files|folder|folders|one|ones|picture|pictures|things?)\W*)+$")


def _front(hand: Hand) -> tuple[Path, list[Path]] | None:
    if hand.given:
        return hand.given[0].parent, [path for path in hand.given if path.exists()]
    try:
        shown = hand.parts.explorer()
    except OSError:
        return None
    return shown[0] if shown else None


def _where(hand: Hand, name: str, usual: str = "") -> Path:
    """The folder somebody means. "here" is the one that is open in File Explorer."""
    name = re.sub(r"(?i)^(?:in|into|to|on|onto|from|inside|at)\s+", "", name.strip()).strip(" .")
    for path in hand.given:  # a folder that was handed over, or the one of a file that was
        if path.is_dir() and name.lower() in (path.name.lower(), str(path).lower()):
            return path
    known = hand.folders()
    bare = re.sub(r"(?i)^(?:the |my |a |new )*|\s+(?:folder|directory)$", "", name).strip().lower()
    if bare in ("", "here", "this", "it", "same place", "open", "current", "this folder", "there"):
        front = _front(hand)
        if front is not None:
            return front[0]
        if not bare and usual:
            return known[usual]
        raise Trouble("No folder is open in File Explorer. Tell me its name")
    if re.search(r"\b(?:usb|stick|flash drive|memory card|sd card)\b", bare):
        place = filework.stick()
        if place is None:
            raise Trouble("I do not see exactly one USB stick or card")
        return place
    for made in reversed(hand.made):  # what was made a moment ago is meant first
        if made.name.lower() == bare and made.is_dir():
            return made
    for title_, path in known.items():
        if bare.rstrip("s") == title_.rstrip("s"):
            return path
    front = _front(hand)
    inside = re.match(r"(?i)^(.+?)\s+(?:in|on|inside|from)\s+(?:the |my )?(.+)$", name)
    roots = [_where(hand, inside[2])] if inside else [*([front[0]] if front else []), *[p for n, p in known.items() if n != "home"]]
    found = filework.folder_called(inside[1] if inside else name, roots)
    if found is None:
        raise Trouble(f"I do not find a folder called {bare}")
    return found


def _which(hand: Hand, ask: Ask) -> list[Path]:
    """The files meant: the selected ones for "these", otherwise by name or kind."""
    place_said = ask.place or ask.folder
    if place_said:  # "the files in downloads" and downloads: the place needs to be said once
        ask.text = re.sub(rf"(?i)\s*\b(?:in|from|on|of|inside)\s+(?:my |the )?{re.escape(place_said)}(?:\s+folder)?\s*$", "", ask.text).strip() or "all files"
    pointed = re.search(r"(?i)\b(?:this|these|that|those|it|them|selected|marked)\b", ask.text) is not None
    if not ask.text.strip() or _THESE.match(ask.text) and (pointed or not place_said):
        front = _front(hand)
        if front is not None and front[1]:
            return front[1]
        if hand.touched and not (front and front[1]):  # "it", right after something was done with it
            return [path for path in hand.touched if path.exists()] or _nothing(ask)
        raise Trouble("Select the files in File Explorer first, or tell me their names")
    front = _front(hand)
    places = [_where(hand, ask.place or ask.folder)] if ask.place or ask.folder else ([front[0]] if front else []) + [p for n, p in hand.folders().items() if n != "home"]
    if not (ask.place or ask.folder) and filework._ALL.search(ask.text):  # "all pictures" needs one place, never the whole PC
        if front is None:
            raise Trouble("From which folder? Tell me its name, or open it")
        places = [front[0]]
    if hand.mind is not None and _describes(ask.text) and filework._ALL.search(ask.text) and len(places) == 1:
        by_meaning = _all_by_meaning(hand, ask.text, places[0])
        if by_meaning is not None:
            return by_meaning
    for place in ([[p] for p in places] if not (ask.place or ask.folder) else [places]):
        found = filework.meant(ask.text, place)
        if found:
            return found
    if hand.mind is not None and _describes(ask.text):
        hit = _by_meaning(hand, ask.text, places if ask.place or ask.folder else [])
        if hand.agrees(f"You mean {hit.path.name} in {hit.path.parent.name}: {hit.about.rstrip('.')}. Is that right?"):
            return [hit.path]
        raise Trouble("Then tell me a little more about it")
    return _nothing(ask)


def _nothing(ask: Ask) -> list[Path]:
    raise Trouble(f"I do not find {ask.text or 'them'}{f' in {ask.place or ask.folder}' if ask.place or ask.folder else ''}")


def _some(paths: Sequence[Path]) -> str:
    return paths[0].name if len(paths) == 1 else f"{len(paths)} things" if any(p.is_dir() for p in paths) else f"{len(paths)} files"


def _files(do: Do) -> Do:
    def safe(hand: Hand, ask: Ask) -> Told:
        try:
            return do(hand, ask)
        except filework.FileTrouble as error:
            raise Trouble(str(error)) from error
        except PermissionError as error:
            raise Trouble("Windows does not allow that, or a file is open in a program") from error
    return safe


@skill("new_folder", 4, "make one new folder, or several (text: their names, several with ; between them; place: where)", "Create a folder called Holiday on my desktop", "text")
@_files
def _new_folder(hand: Hand, ask: Ask) -> Told:
    place = _where(hand, ask.place or ask.folder, "desktop")
    made = []
    for name in filter(None, (part.strip() for part in ask.text.split(";"))):
        made.append(filework.make_folder(place, name))
    hand.made += made
    hand.touched, hand.copied = made, False

    def back() -> None:
        for path in reversed(made):
            if path.is_dir() and not any(path.iterdir()):
                path.rmdir()  # only if it is still empty
    hand.back.append(("the new folder", back))
    return Told(f"{' and '.join(p.name for p in made)} {'are' if len(made) > 1 else 'is'} in {place.name or place}")


def _brought(hand: Hand, ask: Ask, copy: bool) -> Told:
    files = _which(hand, ask)
    place = _where(hand, ask.to)
    pairs = filework.bring(files, place, copy)
    hand.touched, hand.copied = [new for _, new in pairs], copy

    def back() -> None:
        if copy:
            filework.to_bin([new for _, new in pairs if new.exists()])
        else:
            for old, new in pairs:
                if new.exists() and not old.exists():
                    filework._windows_does(1, [new], [old])
    hand.back.append(("the files", back))
    numbered = [new.name for old, new in pairs if new.name != old.name]
    return Told(f"{_some(files)} {'copied' if copy else 'moved'} to {place.name or place}" + (
        f". {numbered[0] if len(numbered) == 1 else f'{len(numbered)} of them'} got a number, because that name was taken" if numbered else ""))


@skill("copy_files", 4, "copy files or folders to another folder or a USB stick (text: which ones, such as a name, all pdf files, or these for the selected ones; place: the folder they are in; to: the folder they go to)",
       "Copy the pdf files from my downloads to Documents")
@_files
def _copy(hand: Hand, ask: Ask) -> Told:
    return _brought(hand, ask, True)


@skill("move_files", 4, "move files or folders to another folder (text: which ones; place: the folder they are in; to: the folder they go to)", "Move these pictures to the Holiday folder")
@_files
def _move(hand: Hand, ask: Ask) -> Told:
    return _brought(hand, ask, False)


@skill("rename_file", 4, "give one file or folder a new name (text: which one; place: the folder it is in; to: the new name)", "Rename the folder Invoices to Bills")
@_files
def _rename(hand: Hand, ask: Ask) -> Told:
    files = _which(hand, ask)
    if len(files) != 1:
        raise Trouble("I rename one thing at a time")
    old, new = files[0], filework.rename(files[0], ask.to)
    hand.touched = [new]
    hand.back.append(("the name", lambda: new.rename(old)))
    return Told(f"{old.name} is now called {new.name}")


@skill("delete_files", 4, "put files or folders into the recycle bin (text: which ones; place: the folder they are in)", "Delete the file old notes")
@_files
def _delete(hand: Hand, ask: Ask) -> Told:
    if hand.copied and _THESE.match(ask.text or "these") and not (_front(hand) or (None, []))[1]:
        raise Trouble("The originals or the copies? Select them in File Explorer, or tell me the folder")
    files = _which(hand, ask)
    names = ", ".join(p.name for p in files[:5]) + (f" and {len(files) - 5} more" if len(files) > 5 else "")
    if not hand.confirm(f"Put {_some(files) if len(files) > 1 else files[0].name} from {files[0].parent.name} into the recycle bin?\n{names}, {facts.size_said(filework.size_of(files))}"):
        return Told("I leave them")
    filework.to_bin(files)
    hand.touched = []
    hand.back.append(("the files", lambda: _again(files)))
    return Told(f"{_some(files)} {'are' if len(files) > 1 else 'is'} in the recycle bin")


def _again(files: Sequence[Path]) -> None:
    if filework.out_of_bin(files) < len(files):
        raise Trouble("Not everything came back. The rest is in the recycle bin")


@skill("zip_files", 4, "pack files or folders into one zip file (text: which ones; place: the folder they are in; to: a name for it)", "Zip the Holiday folder")
@_files
def _zip(hand: Hand, ask: Ask) -> Told:
    files = _which(hand, ask)
    name = filework.good_name(ask.to or (files[0].stem if len(files) == 1 else files[0].parent.name or "Files"))
    made = filework.pack(files, files[0].parent / re.sub(r"(?i)\.zip$", "", name), hand.stop)
    hand.touched = [made]
    hand.back.append(("the zip file", lambda: filework.to_bin([made])))
    return Told(f"{made.name} is in {made.parent.name}, {facts.size_said(made.stat().st_size)}")


@skill("unzip", 4, "unpack a zip file into a folder beside it (text: which one; place: the folder it is in)", "Unzip my last download")
@_files
def _unzip(hand: Hand, ask: Ask) -> Told:
    if re.search(r"(?i)\blast|newest|latest", ask.text):
        zips = [f.path for f in facts.search([_where(hand, ask.place or ask.folder, "downloads")], "", "archives", 0, hand.stop) if f.path.suffix.lower() == ".zip"]
        files = zips[:1] or _nothing(ask)
    else:
        files = _which(hand, ask)
    if len(files) != 1:
        raise Trouble("I unpack one file at a time")
    made = filework.unpack(files[0], hand.stop)
    hand.made.append(made)
    hand.touched = [made]
    hand.back.append(("the unpacked folder", lambda: filework.to_bin([made])))
    return Told(f"Unpacked into the folder {made.name} in {made.parent.name}")


@skill("folder_size", 4, "how large a file or folder is (text: which one; place: the folder it is in)", "How big is my Holiday folder?")
@_files
def _how_big(hand: Hand, ask: Ask) -> Told:
    files = _which(hand, ask)
    count = sum(1 for p in files for f in (p.rglob("*") if p.is_dir() else [p]) if f.is_file())
    return Told(f"{_some(files)} {'have' if len(files) > 1 else 'has'} {facts.size_said(filework.size_of(files))} in {count} file{'s' if count != 1 else ''}.", aloud=True)


# --- 6 Programs ------------------------------------------------------------------------------------------------
@skill("open_program", 5, "open one or more programs", "Open Word and Excel", "programs")
def _open(hand: Hand, ask: Ask) -> Told:
    names = []
    for name in ask.programs:
        win = hand.window(name)
        hand.parts.activate(win.handle)
        names.append(title(win))
    return Told(f"{' and '.join(names)} {'are' if len(names) > 1 else 'is'} open")


@skill("close_program", 5, "close a program as with the X; it still asks about unsaved work", "Close Paint", "programs")
def _close(hand: Hand, ask: Ask) -> Told:
    names, waiting = [], []
    for name in ask.programs or [""]:
        wins = hand.windows(name) or [hand.window(name, start=False)]
        for win in wins:
            hand.parts.close(win.handle)
        until = time.monotonic() + 3
        while time.monotonic() < until and any(hand.parts.exists(w.handle) for w in wins):
            time.sleep(0.05)
        (waiting if any(w.handle in {x.handle for x in hand.parts.windows()} for w in wins) else names).append(title(wins[0]))
    if waiting:
        raise Trouble(f"{' and '.join(waiting)} still wants to know something from you, probably about unsaved work")
    return Told(f"{' and '.join(names)} {'are' if len(names) > 1 else 'is'} closed")


@skill("force_close", 5, "end a program that no longer reacts; unsaved work is lost", "Excel is frozen, kill it", "program")
def _kill(hand: Hand, ask: Ask) -> Told:
    win = hand.window(ask.programs[0], start=False)
    if win.process in ("explorer", "python", "ollama"):
        raise Trouble("That would hurt Windows or me, so I leave it")
    if not hand.confirm(f"End {title(win)} by force? Unsaved work in it is lost."):
        return Told("I leave it running")
    facts.tool("taskkill.exe", "/f", "/pid", str(hand.desktop._pid(win.handle)))
    until = time.monotonic() + 4
    while hand.parts.exists(win.handle):
        if time.monotonic() > until:
            raise Trouble(f"{title(win)} could not be ended. It may belong to the administrator")
        time.sleep(0.05)
    return Told(f"{title(win)} is ended")


@skill("busiest_programs", 5, "which programs use the processor most", "What is using my processor?")
def _busiest(hand: Hand, ask: Ask) -> Told:
    every = facts.running(1.2)
    if sum(r.cpu for r in every) < 5:
        return Told("Nothing is busy. All programs together use less than 5 percent of the processor.", aloud=True)
    return Told(f"Together your programs use {sum(r.cpu for r in every):.0f} percent. The most: {every[0].name} with {every[0].cpu:.0f} percent.",
                [(r.name, f"{r.cpu:.1f} % processor, {facts.size_said(r.memory)}") for r in every[:7]], aloud=True)


@skill("hungriest_programs", 5, "which programs use the most memory", "What eats my memory?")
def _hungriest(hand: Hand, ask: Ask) -> Told:
    every = sorted(facts.running(0.1), key=lambda r: -r.memory)
    free, whole = hand.parts.memory()
    return Told(f"{facts.size_said(free)} of {facts.size_said(whole)} memory are free. The most is used by {called(every[0].name)}, {facts.size_said(every[0].memory)}.",
                [(called(r.name), f"{facts.size_said(r.memory)} in {r.count} part{'s' if r.count > 1 else ''}") for r in every[:7]], aloud=True)


@skill("is_it_installed", 5, "whether a program is installed", "Do I have Photoshop?", "program")
def _installed(hand: Hand, ask: Ask) -> Told:
    try:
        return Told(f"Yes, {find_app(ask.programs[0], hand.desktop.installed_apps()).name} is installed.", aloud=True)
    except ValueError as error:
        return Told(f"No: {error}.", aloud=True)


# --- 7 Starting with Windows ---------------------------------------------------------------------------------------
def _starter(ask: Ask) -> facts.Starter:
    wanted = re.sub(r"\W", "", (ask.programs or [ask.text])[0]).lower()
    found = [s for s in facts.starters() if wanted and wanted in re.sub(r"\W", "", s.name).lower()]
    if not found:
        raise Trouble(f"{(ask.programs or [ask.text])[0]} is not among the programs that start with Windows")
    return found[0]


@skill("startup_list", 6, "which programs start together with Windows", "What starts with Windows?")
def _starters(hand: Hand, ask: Ask) -> Told:
    every = facts.starters()
    on = [s for s in every if s.on]
    return Told(f"{len(on)} programs start with Windows: {', '.join(s.name for s in on[:8])}.", [(s.name, "on" if s.on else "switched off") for s in every[:7]], aloud=True)


@skill("startup_off", 6, "a program no longer starts with Windows", "Teams should not start with Windows", "program")
def _start_off(hand: Hand, ask: Ask, on: bool = False) -> Told:
    entry = _starter(ask)
    if not entry.ours:
        raise Trouble(f"{entry.name} starts for all users, so only an administrator can change it: Task Manager, Startup apps")
    if entry.on != on:
        if not facts.switch_starter(entry, on):
            raise Trouble("Windows did not keep that")
        hand.back.append((entry.name, lambda: facts.switch_starter(entry, not on)))
    return Told(f"{entry.name} {'starts' if on else 'no longer starts'} with Windows")


@skill("startup_on", 6, "a program in the startup list starts with Windows again", "Let Steam start with Windows", "program")
def _start_on(hand: Hand, ask: Ask) -> Told:
    return _start_off(hand, ask, True)


# --- 8 Storage --------------------------------------------------------------------------------------------------------
@skill("disk_space", 7, "how much room is left on the drives", "How much space do I have left?")
def _space(hand: Hand, ask: Ask) -> Told:
    drives = hand.parts.drives()
    return Told(" ".join(f"Drive {letter} has {facts.size_said(free)} free of {facts.size_said(whole)}." for letter, free, whole in drives), aloud=True)


@skill("what_fills_the_disk", 7, "which of the user's folders take the most room", "What takes up all my space?")
def _fills(hand: Hand, ask: Ask) -> Told:
    files, folders = facts.biggest(list(hand.folders().values())[1:], hand.stop)
    items, size = hand.parts.bin()
    text = f"The most is in {folders[0][0].name}: {facts.size_said(folders[0][1])}." if folders else "Your folders are nearly empty."
    if size > 1024**3:
        text += f" The recycle bin holds {facts.size_said(size)}, which you could free at once."
    return Told(text, [(p.name, f"{facts.size_said(s)}, in {p.parent.name}") for p, s in folders[:7]], aloud=True)


@skill("recycle_bin_size", 7, "what is in the recycle bin", "How full is my recycle bin?")
def _bin(hand: Hand, ask: Ask) -> Told:
    items, size = hand.parts.bin()
    return Told(f"The recycle bin holds {items} things, {facts.size_said(size)}." if items else "The recycle bin is empty.", aloud=True)


@skill("empty_bin", 7, "empty the recycle bin for good", "Empty the recycle bin")
def _empty(hand: Hand, ask: Ask) -> Told:
    items, size = hand.parts.bin()
    if not items:
        return Told("The recycle bin is empty already")
    if not hand.confirm(f"Empty the recycle bin? {items} things, {facts.size_said(size)}, are deleted for good. This cannot be undone."):
        return Told("I leave it as it is")
    hand.parts.empty_bin()
    left = hand.parts.bin()[0]
    if left:
        raise Trouble(f"{left} things could not be deleted")
    return Told(f"The recycle bin is empty. {facts.size_said(size)} are free again")


@skill("clean_temporary", 7, "delete temporary files that no program has touched for a week", "Clean up temporary files")
def _clean(hand: Hand, ask: Ask) -> Told:
    old = facts.old_rubbish()
    size = sum(f.size for f in old)
    if size < 5 * 1024**2:
        return Told("There is next to nothing to clean up")
    if not hand.confirm(f"Delete {len(old)} temporary files that were not touched for a week, {facts.size_said(size)}? This cannot be undone."):
        return Told("I leave them")
    freed = 0
    for file in old:
        try:
            file.path.unlink()
            freed += file.size
        except OSError:
            continue  # still in use
    return Told(f"{facts.size_said(freed)} are free again")


# --- 9 Network --------------------------------------------------------------------------------------------------------------
@skill("am_i_online", 8, "whether there is internet, by cable or wifi and how strong", "Am I online?")
def _online(hand: Hand, ask: Ask) -> Told:
    net = facts.network()
    if net["online"] is None:
        raise Trouble("Windows does not say whether there is internet")
    way = f"by wifi {net['wifi']}, signal {net['signal']} percent" if net["wifi"] else "by cable"
    return Told(f"Yes, you are online {way}." if net["online"] else "No, Windows sees no internet." + ("" if net["address"] else " There is no connection to a router at all."), aloud=True)


@skill("my_address", 8, "the address of this PC in the home network", "What is my IP address?")
def _address(hand: Hand, ask: Ask) -> Told:
    address = facts.network()["address"]
    if not address:
        raise Trouble("This PC has no address, so it is not connected")
    return Told(f"In your network this PC has the address {address}.", aloud=True)


@skill("refresh_names", 8, "forget remembered internet addresses, which helps if single websites do not open", "One website does not open, flush the DNS")
def _dns(hand: Hand, ask: Ask) -> Told:
    if not facts.tool("ipconfig.exe", "/flushdns").strip():
        raise Trouble("Windows did not do it")
    return Told("Windows has forgotten all remembered addresses. Try the website again")


# --- 10 Printers and power ----------------------------------------------------------------------------------------------------
@skill("my_printers", 9, "which printers there are and which one is used", "Which printers do I have?")
def _printers(hand: Hand, ask: Ask) -> Told:
    names, usual = facts.printers()
    return Told(f"You have {len(names)}. {usual} is used if you say nothing." if names else "There is no printer.", [(n, "default" if n == usual else "") for n in names[:7]], aloud=True)


@skill("default_printer", 9, "use this printer from now on (text: its name)", "Print with the Canon from now on", "text")
def _printer(hand: Hand, ask: Ask) -> Told:
    names, before = facts.printers()
    words = [w for w in re.findall(r"\w+", (ask.text or " ".join(ask.programs)).lower()) if w not in ("the", "printer", "my")]
    fitting = [n for n in names if words and all(w in n.lower() for w in words)]
    if not fitting:
        raise Trouble(f"I find no printer like that. There are: {', '.join(names)}")
    if not facts.set_printer(fitting[0]):
        raise Trouble("Windows did not keep that. It may choose the printer itself: Settings, Printers")
    hand.back.append(("the printer", lambda: facts.set_printer(before)))
    return Told(f"{fitting[0]} is your printer now")


@skill("battery", 9, "how full the battery is", "How is my battery?")
def _battery(hand: Hand, ask: Ask) -> Told:
    left = hand.parts.battery()
    return Told("This PC has no battery." if left is None else f"The battery is at {left} percent.", aloud=True)


@skill("lock", 9, "lock the PC", "Lock my PC")
def _lock(hand: Hand, ask: Ask) -> Told:
    hand.parts.lock()
    return Told("Locked")


@skill("sleep", 9, "send the PC to sleep", "Go to sleep")
def _sleep(hand: Hand, ask: Ask) -> Told:
    if not hand.confirm("Send the PC to sleep now?"):
        return Told("I stay awake")
    hand.parts.sleep()
    return Told("Good morning")


@skill("sleep_after", 9, "after how many minutes without use the PC sleeps; 0 for never", "Never go to sleep by itself", "number")
def _sleep_after(hand: Hand, ask: Ask) -> Told:
    return _wait(hand, "sleep", ask.number)


def _leave(hand: Hand, how: str, question: str, text: str) -> Told:
    if not hand.confirm(question):
        return Told("Then we stay")
    hand.parts.end(how)
    return Told(text)


@skill("shut_down", 9, "turn the PC off", "Shut down the PC")
def _off_(hand: Hand, ask: Ask) -> Told:
    return _leave(hand, "shut_down", "Shut the PC down? Save your work first. It turns off after ten seconds.", "It turns off in ten seconds. Say cancel the shutdown to stop it")


@skill("restart", 9, "restart the PC", "Restart the PC")
def _restart(hand: Hand, ask: Ask) -> Told:
    return _leave(hand, "restart", "Restart the PC? Save your work first. It starts after ten seconds.", "It restarts in ten seconds. Say cancel the shutdown to stop it")


@skill("sign_out", 9, "sign out of Windows", "Sign me out")
def _sign_out(hand: Hand, ask: Ask) -> Told:
    return _leave(hand, "sign_out", "Sign you out? All programs are closed.", "Goodbye")


@skill("cancel_shutdown", 9, "stop a shutdown or restart that was started", "Cancel the shutdown")
def _stay(hand: Hand, ask: Ask) -> Told:
    facts.tool("shutdown.exe", "/a")
    return Told("The PC stays on")


# --- 11 The PC itself ------------------------------------------------------------------------------------------------------------
@skill("about_this_pc", 10, "processor, graphics card, memory and Windows version", "What PC do I have?")
def _about(hand: Hand, ask: Ask) -> Told:
    info, whole = facts.system(), hand.parts.memory()[1]
    return Told(f"{info['processor']}, {info['graphics']}, {facts.size_said(whole)} memory, {info['windows']}.",
                [("Processor", info["processor"]), ("Graphics", f"{info['graphics']}, driver {info['graphics_driver']}"), ("Memory", facts.size_said(whole)), ("Windows", info["windows"])], aloud=True)


@skill("how_long_on", 10, "how long the PC has been running", "How long has my PC been on?")
def _up(hand: Hand, ask: Ask) -> Told:
    return Told(f"Windows has been running for {_long(hand.parts.up_for())}.", aloud=True)


def _long(seconds: int) -> str:
    days, hours = seconds // 86400, seconds % 86400 // 3600
    return (f"{days} day{'s' if days != 1 else ''} and {hours} hours" if days else f"{hours} hours and {seconds % 3600 // 60} minutes")


@skill("restart_needed", 10, "whether Windows waits for a restart", "Do I have to restart?")
def _waits(hand: Hand, ask: Ask) -> Told:
    return Told("Yes, an update waits for a restart." if facts.restart_waits() else "No, nothing waits for a restart.", aloud=True)


# --- 12 Finding and fixing problems ---------------------------------------------------------------------------------------------------
@skill("health_check", 11, "why the PC is slow or behaves badly: checks processor, memory, disks, startup, updates and crashes, and says what to do", "Why is my PC so slow?")
def _health(hand: Hand, ask: Ask) -> Told:
    found: list[tuple[int, str, str]] = []  # how bad, what, what to do
    busy = facts.running(1.5)
    load = sum(r.cpu for r in busy)
    if load > 60:
        found.append((9, f"The processor is {load:.0f} percent busy, mostly with {busy[0].name}", f"Close {busy[0].name} if you do not need it"))
    free, whole = hand.parts.memory()
    if free < whole * .12:
        hungry = max(busy, key=lambda r: r.memory)
        found.append((8, f"Only {facts.size_said(free)} memory are free", f"{called(hungry.name)} uses {facts.size_said(hungry.memory)}; close it or restart it"))
    for letter, left, size in hand.parts.drives():
        if left < max(size * .08, 15 * 1024**3):
            found.append((8, f"Drive {letter} is nearly full, {facts.size_said(left)} left", "Say: what takes up all my space"))
    for t in facts.troubles():
        when = f"last on {t.last:%d %b at %H:%M}"
        if t.kind == "blue screen":
            graphics = t.what == "graphics driver"
            found.append((10, f"Windows crashed with a blue screen {_times(t.count)}, {when}", "It came from the graphics card. Install the newest driver from its maker" if graphics else "Look for updates and new drivers"))
        elif t.kind == "graphics driver":
            found.append((9 if t.count > 10 else 5, f"The graphics driver had an error {_times(t.count)} in 7 days, {when}", "Install the newest driver from the maker of the card"))
        elif t.kind == "disk":
            found.append((10, f"A disk reported errors {_times(t.count)}, {when}", "Back up your files soon and have the disk checked"))
        elif t.kind == "sudden shutdown":
            found.append((7, f"The PC went off without shutting down {_times(t.count)}, {when}", "Power, heat or a crash. Tell me if it happens again"))
        elif t.count >= 3:
            found.append((4, f"{t.what} {t.kind} {_times(t.count)}, {when}", f"Update {t.what} or install it again"))
    hung = [title(w) for w in hand.parts.windows() if hand.parts.hangs(w.handle)]
    if hung:
        found.append((8, f"{' and '.join(hung)} does not react", f"Say: force close {hung[0]}"))
    if facts.restart_waits():
        found.append((6, "An update waits for a restart", "Restart when it suits you"))
    if hand.parts.up_for() > 10 * 86400:
        found.append((5, f"Windows has been running for {_long(hand.parts.up_for())}", "A restart often helps"))
    starters = [s for s in facts.starters() if s.on]
    if len(starters) > 12:
        found.append((3, f"{len(starters)} programs start with Windows", "Say: what starts with Windows"))
    if hand.parts.muted():
        found.append((1, "The sound is muted", "Say: unmute"))
    found.sort(key=lambda f: -f[0])
    if not found:
        return Told(f"Your PC is healthy: {load:.0f} percent busy, {facts.size_said(free)} memory free, no crashes in 7 days.", aloud=True)
    worst = found[0]
    return Told(f"I found {len(found)} thing{'s' if len(found) > 1 else ''}. The most important: {worst[1]}. {worst[2]}.", [(what, advice) for _, what, advice in found[:7]], aloud=True)


def _times(count: int) -> str:
    return "once" if count == 1 else "twice" if count == 2 else f"{count} times"


@skill("what_crashed", 11, "which programs or drivers crashed in the last week", "What crashed lately?")
def _crashed(hand: Hand, ask: Ask) -> Told:
    every = facts.troubles()
    if not every:
        return Told("Nothing has crashed in the last 7 days.", aloud=True)
    def words(t: facts.Trouble) -> str:
        return {"blue screen": "Windows itself (blue screen)", "graphics driver": "The graphics driver", "disk": "A disk", "sudden shutdown": "The PC went off suddenly"}.get(t.kind, f"{t.what} ({t.kind})")
    return Told(f"In the last 7 days: {', '.join(f'{words(t)} {_times(t.count)}' for t in every[:4])}.", [(words(t), f"{_times(t.count)}, last {t.last:%d %b %H:%M}") for t in every[:7]], aloud=True)


@skill("frozen_programs", 11, "which programs do not react any more", "Is anything frozen?")
def _frozen(hand: Hand, ask: Ask) -> Told:
    hung = [title(w) for w in hand.parts.windows() if hand.parts.hangs(w.handle)]
    return Told(f"{' and '.join(hung)} does not react. Say force close {hung[0]} to end it." if hung else "No, everything reacts.", aloud=True)


@skill("restart_taskbar", 11, "start the taskbar, desktop and File Explorer afresh when they are stuck", "The taskbar is stuck")
def _shell(hand: Hand, ask: Ask) -> Told:
    if not hand.confirm("Start the taskbar and File Explorer afresh? Open folder windows are closed."):
        return Told("I leave it")
    facts.tool("taskkill.exe", "/f", "/im", "explorer.exe")
    time.sleep(1.0)
    if not any(r.name.lower() == "explorer" for r in facts.running(0.05)):
        os.startfile(Path(os.environ["SystemRoot"]) / "explorer.exe")
    until = time.monotonic() + 8
    while not any(r.name.lower() == "explorer" for r in facts.running(0.05)):
        if time.monotonic() > until:
            raise Trouble("It did not come back. Press Ctrl, Shift and Esc, then run explorer")
        time.sleep(0.3)
    return Told("The taskbar is fresh again")


# --- 13 Quick tools ---------------------------------------------------------------------------------------------------------------------------
_PANELS = {"task view": ("win", "tab"), "clipboard history": ("win", "v"), "emoji": ("win", "."), "quick settings": ("win", "a"), "notifications": ("win", "n"), "snipping": ("win", "shift", "s"),
           "projection": ("win", "p"), "cast": ("win", "k"), "run": ("win", "r"), "start menu": ("win",), "widgets": ("win", "w"), "search": ("win", "s"), "snap layouts": ("win", "z")}
_TOOLS = {"task manager": "taskmgr.exe", "device manager": "devmgmt.msc", "disk management": "diskmgmt.msc", "event viewer": "eventvwr.msc", "services": "services.msc", "control panel": "control.exe",
          "resource monitor": "resmon.exe", "system information": "msinfo32.exe", "programs and features": "appwiz.cpl", "network connections": "ncpa.cpl", "sound devices": "mmsys.cpl",
          "power options": "powercfg.cpl", "character map": "charmap.exe", "screen keyboard": "osk.exe", "magnifier": "magnify.exe", "disk cleanup": "cleanmgr.exe", "computer management": "compmgmt.msc",
          "performance monitor": "perfmon.msc", "task scheduler": "taskschd.msc", "mouse": "main.cpl", "date and time": "timedate.cpl", "system properties": "sysdm.cpl", "memory test": "mdsched.exe",
          "steps recorder": "psr.exe", "directx": "dxdiag.exe", "text to speech": "narrator.exe"}
# Only opened for the user to look at; Douglas changes nothing there.
_LOOK = {"windows update": "windowsupdate", "update history": "windowsupdate-history", "camera privacy": "privacy-webcam", "microphone privacy": "privacy-microphone", "location": "privacy-location",
         "vpn": "network-vpn", "proxy": "network-proxy", "hotspot": "network-mobilehotspot", "flight mode": "network-airplanemode", "data usage": "datausage", "usb": "usb", "autoplay": "autoplay",
         "themes": "themes", "game mode": "gaming-gamemode", "projecting": "project", "troubleshooting": "troubleshoot", "graphics": "display-advancedgraphics", "advanced display": "display-advanced",
         "text cursor": "easeofaccess-cursor", "mouse pointer": "easeofaccess-mousepointer", "contrast": "easeofaccess-highcontrast", "colour filters": "easeofaccess-colorfilter",
         "captions": "easeofaccess-closedcaptioning", "narrator": "easeofaccess-narrator", "nearby sharing": "crossdevice", "optional features": "optionalfeatures"}


def _named(text: str, known: Sequence[str]) -> str:
    """The entry somebody means. Only if it is clear."""
    wanted = set(re.findall(r"\w+", text.lower())) - {"the", "my", "windows", "settings", "setting", "page", "open", "panel", "tool", "show", "me", "please", "can", "you", "for"}
    exact = [name for name in known if set(re.findall(r"\w+", name)) == wanted or name == text.lower().strip()]
    near = [name for name in known if wanted and (wanted <= set(re.findall(r"\w+", name)) or set(re.findall(r"\w+", name)) - {"and", "windows"} <= wanted)]
    return exact[0] if exact else near[0] if len(near) == 1 else ""


@skill("settings_page", 12, f"open a page of the Windows settings (text: its name): {', '.join([*PAGES, *_LOOK])}", "Open the bluetooth settings", "text")
def _page(hand: Hand, ask: Ask) -> Told:
    every = {**PAGES, **_LOOK}
    name = _named(ask.text, list(every))
    if not name:
        raise Trouble(f"I do not know a settings page called {ask.text}")
    if name in PAGES:
        _opened(hand, lambda: hand.desktop.open_settings(PAGES[name]), "Settings")
    else:
        hand.desktop._allow_foreground()
        _opened(hand, lambda: os.startfile(f"ms-settings:{_LOOK[name]}"), "Settings")
    return Told(f"The settings for {name} are open")


@skill("windows_tool", 12, f"open a tool of Windows (text: its name): {', '.join(_TOOLS)}", "Open the device manager", "text")
def _tool(hand: Hand, ask: Ask) -> Told:
    name = _named(ask.text, list(_TOOLS))
    if not name:
        raise Trouble(f"I do not know a Windows tool called {ask.text}")
    file = facts._SYSTEM / _TOOLS[name]
    if not file.exists():
        raise Trouble(f"This Windows has no {name} any more")
    hand.desktop._allow_foreground()
    _opened(hand, lambda: os.startfile(file), name)
    return Told(f"The {name} is open")


@skill("quick_panel", 12, f"open a small panel of Windows (text: its name): {', '.join(_PANELS)}", "Show my clipboard history", "text")
def _panel(hand: Hand, ask: Ask) -> Told:
    name = _named(ask.text, list(_PANELS))
    if not name:
        raise Trouble(f"I do not know a panel called {ask.text}")
    hand.parts.keys(*_PANELS[name])
    return Told(f"There is the {name}")


SHORTCUTS = """Win+D: show the desktop|Win+E: open File Explorer|Win+I: open the settings|Win+L: lock the PC|Win+V: clipboard history|Win+Shift+S: picture of a part of the screen
Win+Tab: all windows and desktops|Alt+Tab: switch between windows|Win+Left or Right: put a window on one half of the screen|Win+Up: make a window fill the screen|Win+Down: make a window smaller or put it away
Win+Shift+Left or Right: move a window to the other screen|Win+Ctrl+D: new desktop|Win+Ctrl+Left or Right: switch desktops|Win+Ctrl+F4: close this desktop|Win+Z: snap layouts|Win+Home: put away all other windows
Win+M: put all windows away|Win+Shift+M: bring them back|Win+number: open or switch to that program in the taskbar|Win+T: go through the taskbar|Win+B: go to the icons beside the clock|Win+A: quick settings
Win+N: notifications and calendar|Win+P: choose how a second screen is used|Win+K: connect to a wireless screen|Win+R: run a command|Win+S: search|Win+X: menu for experts|Win+Dot: emoji and symbols|Win+Plus: magnifier
Win+Esc: end the magnifier|Win+Pause: about this PC|Win+U: accessibility|Win+H: dictate text|Win+G: game bar|Win+Alt+R: record the screen of a game or program|Win+Print: save a picture of the whole screen
Win+Ctrl+Shift+B: start the graphics driver afresh|Win+Space: change the keyboard language|Alt+F4: close the program|Ctrl+Shift+Esc: task manager|Ctrl+Alt+Del: security screen|Alt+Print: copy a picture of the window
Ctrl+C: copy|Ctrl+X: cut|Ctrl+V: paste|Ctrl+Shift+V: paste without formatting, in many programs|Ctrl+Z: undo|Ctrl+Y: redo|Ctrl+A: select everything|Ctrl+S: save|Ctrl+P: print|Ctrl+F: find|Ctrl+N: new window or document|Ctrl+W: close the tab or document
Ctrl+T: new tab|Ctrl+Shift+T: open the closed tab again|Ctrl+Tab: next tab|Ctrl+L: go to the address line|Ctrl+Plus or Minus: larger or smaller|Ctrl+0: normal size|F5: reload|F11: full screen|F2: rename a file|Del: delete to the recycle bin
Shift+Del: delete for good|Alt+Enter: properties of a file|Ctrl+Shift+N: new folder|Alt+Left: back|Alt+Up: one folder up|Ctrl+Shift+1 to 8: change how files are shown|Alt+P: preview of files|Ctrl+Left or Right: jump by a word
Ctrl+Backspace: delete a word|Shift+Home or End: select to the start or end of the line|Ctrl+Home or End: go to the start or end"""
KEYS = [tuple(entry.split(": ", 1)) for line in SHORTCUTS.split("\n") for entry in line.split("|")]


@skill("shortcut", 12, "say the keys for something (text: what it shall do)", "What is the shortcut for a new desktop?", "text")
def _shortcut(hand: Hand, ask: Ask) -> Told:
    wanted = {w[:5] for w in re.findall(r"\w{3,}", ask.text.lower())} - {"the", "short", "keys", "for", "windo", "how", "what", "with", "keybo"}
    score = {i: sum(any(k.startswith(w) for k in re.findall(r"\w+", KEYS[i][1].lower())) for w in wanted) for i in range(len(KEYS))}
    best = sorted((i for i in score if score[i]), key=lambda i: (-score[i], len(KEYS[i][1])))[:5]
    if not best:
        raise Trouble(f"I know no keys for {ask.text}")
    keys, what = KEYS[best[0]]
    return Told(f"{keys.replace('+', ' plus ')}: {what}.", [(KEYS[i][0], KEYS[i][1]) for i in best], aloud=True)


# --- 14 Scenes and undo -----------------------------------------------------------------------------------------------------------------------------
def _scenes(hand: Hand) -> dict[str, list[dict[str, Any]]]:
    try:
        return dict(json.loads(hand.scenes_file.read_text("utf-8")))
    except (OSError, ValueError):
        return {}


def _scene_name(text: str) -> str:
    return re.sub(r"(?i)\b(?:my|the|as|scene|setup|layout|a)\b", " ", text).strip().lower() or "usual"


@skill("save_scene", 13, "remember which programs are open and where (text: its name)", "Remember this as my work setup", "text")
def _save(hand: Hand, ask: Ask) -> Told:
    screens, entries = hand.parts.screens(), []
    apps = hand.desktop.installed_apps()
    for win in reversed([w for w in hand.parts.windows() if not w.minimized]):
        area = hand.screen(win)
        name = win.process
        for candidate in (title(win), re.split(r"\s[-–—|]\s", win.title)[-1], win.process):
            try:
                name = find_app(candidate, apps).name
                break
            except ValueError:
                continue
        wide, high = area[2] - area[0], area[3] - area[1]
        entries.append({"program": name, "process": win.process, "screen": screens.index(area), "full": win.maximized,
                        "share": [round((v - area[i % 2]) / (wide, high)[i % 2], 4) for i, v in enumerate(win.box)]})  # no window titles: they may be private
    if not entries:
        raise Trouble("There are no open windows to remember")
    every, name = _scenes(hand), _scene_name(ask.text)
    every[name] = entries[-12:]
    hand.scenes_file.write_text(json.dumps(every, indent=1, ensure_ascii=False), "utf-8")
    return Told(f"Remembered as {name}: {', '.join(dict.fromkeys(e['program'] for e in reversed(entries)))}. Say start my {name} scene any time", aloud=True)


@skill("start_scene", 13, "open the programs of a remembered scene and put each in its place (text: its name)", "Start my work setup", "text")
def _start(hand: Hand, ask: Ask) -> Told:
    every, name = _scenes(hand), _scene_name(ask.text)
    if name not in every:
        raise Trouble(f"I know no scene called {name}." + (f" There are: {', '.join(every)}" if every else " Say: remember this as my work setup"))
    screens, used, moves, full, missing = hand.parts.screens(), set(), [], [], []
    apps, wanted = hand.desktop.installed_apps(), every[name]

    def match(entry: dict[str, Any]) -> Win | None:
        return next((w for w in hand.parts.windows() if w.process == entry["process"] and w.handle not in used), None)
    first: dict[int, Win] = {}
    for i, entry in enumerate(wanted):  # everything that is missing starts at the same time
        win = match(entry)
        if win is not None:
            used.add(win.handle)
            first[i] = win
        else:
            try:
                hand.desktop.launch(find_app(entry["program"], apps))
            except (ValueError, OSError):
                missing.append(entry["program"])
    until = time.monotonic() + config.APP_START_TIMEOUT_S
    while time.monotonic() < until and not hand.stop() and len(first) + len(missing) < len(wanted):
        for i, entry in enumerate(wanted):
            if i not in first and entry["program"] not in missing and (win := match(entry)) is not None:
                used.add(win.handle)
                first[i] = win
        time.sleep(0.1)
    missing += [entry["program"] for i, entry in enumerate(wanted) if i not in first and entry["program"] not in missing]
    others = [w for w in hand.parts.windows() if not w.minimized and w.handle not in used]
    for i, win in sorted(first.items()):
        entry = wanted[i]
        area = screens[min(int(entry["screen"]), len(screens) - 1)]
        moves.append((win, part_of(area, PLACES["middle"] if entry["full"] else entry["share"])))
        if entry["full"]:
            full.append(win)
    _put_away(hand, others)
    problem = ""
    try:
        hand.place(moves)
    except Trouble as error:
        problem = str(error)
    for win in full:
        hand.parts.show(win.handle, "maximize")
    for _, win in sorted(first.items()):
        hand.parts.activate(win.handle)
    if missing or problem:
        raise Trouble(". ".join(filter(None, (f"The scene {name} is there, but {' and '.join(dict.fromkeys(missing))} did not open" if missing else "", problem))))
    return Told(f"Your {name} scene is ready")


@skill("my_scenes", 13, "say which scenes are remembered", "Which scenes do you know?")
def _my_scenes(hand: Hand, ask: Ask) -> Told:
    every = _scenes(hand)
    return Told(f"I know {', '.join(every)}." if every else "None yet. Open your programs, place them, and say: remember this as my work setup.",
                [(name, ", ".join(dict.fromkeys(e["program"] for e in entries))) for name, entries in list(every.items())[:7]], aloud=True)


@skill("forget_scene", 13, "forget a scene (text: its name)", "Forget the work scene", "text")
def _forget(hand: Hand, ask: Ask) -> Told:
    every, name = _scenes(hand), _scene_name(ask.text)
    if name not in every:
        raise Trouble(f"I know no scene called {name}")
    old = every.pop(name)
    hand.scenes_file.write_text(json.dumps(every, indent=1, ensure_ascii=False), "utf-8")
    hand.back.append(("the scene", lambda: hand.scenes_file.write_text(json.dumps({**_scenes(hand), name: old}, indent=1, ensure_ascii=False), "utf-8")))
    return Told(f"The scene {name} is forgotten")


@skill("put_it_back", 13, "take back the last change to windows, files, sound, brightness or settings", "Put it back")
def _back(hand: Hand, ask: Ask) -> Told:
    if not hand.back:
        raise Trouble("There is nothing to take back")
    what, undo = hand.back.pop()
    kept = len(hand.back)
    try:
        undo()
    except (filework.FileTrouble, OSError) as error:
        raise Trouble(str(error) if isinstance(error, filework.FileTrouble) else "That could not be taken back") from error
    del hand.back[kept:]
    return Told("As it was before")


def _plain(what: str) -> str:
    """What a skill does, without the notes that are meant for the model."""
    text = re.sub(r"(?:, and how many days old at most)? \((?:text|where|number)[^)]*\)", "", what).split(":")[0]
    return text[:1].upper() + text[1:]


def as_book() -> str:
    """The whole book as a document, made from the skills themselves, so it is always true."""
    pages = sum(map(len, (PAGES, _LOOK, _TOOLS, _PANELS)))
    parts = ["# What Douglas can do in Windows", f"{len(BOOK)} skills, {pages} settings pages, tools and panels, and {len(KEYS)} shortcuts it can tell you. "
             "Say it in your own words, and put several into one sentence. After a change, say: put it back."]
    for number, chapter in enumerate(CHAPTERS, 1):
        parts.append(f"## {number}. {chapter}")
        parts += [f"**{_plain(entry.what)}.** Say: \"{entry.say}\"" for entry in BOOK.values() if entry.chapter == chapter]
    parts += ["## Settings pages", ", ".join([*PAGES, *_LOOK]) + ".", "## Tools", ", ".join(_TOOLS) + ".", "## Shortcuts", "\n".join(f"**{keys}**: {what}" for keys, what in KEYS)]
    return "\n\n".join(parts)


# --- 15 Understanding files ------------------------------------------------------------------------------------------------------------------------------
_PLAIN_WORDS = frozenset("""pdf pdfs docx word excel xlsx csv txt jpg jpeg png gif mp4 mp3 zip zips file files folder folders document documents picture pictures photo photos image images video videos
song songs music film films screenshot screenshots spreadsheet spreadsheets presentation presentations powerpoint program programs archive archives all every everything the my these this those of in from and on
last newest latest download downloads that are is a an each selected them it""".split())


def _describes(text: str) -> bool:
    """Whether words are left that say what a file is about, and not only its kind."""
    return any(word not in _PLAIN_WORDS and len(word) > 2 for word in re.findall(r"\w+", text.lower()))


def _may_read(hand: Hand) -> None:
    """Reading everything is something else than reading one file, so it is asked once."""
    if hand.mind is None:
        raise Trouble("I cannot read files at the moment")
    if config.READ_FILES_OK.exists():
        return
    if not hand.agrees("For that I have to read the documents in your folders. It happens only on this PC, nothing is sent or written down, and I forget it when I close. May I do that from now on?"):
        raise Trouble("Then I leave your files unread")
    config.READ_FILES_OK.write_text(f"Allowed on {datetime.now():%Y-%m-%d %H:%M}. Delete this file to take it back.\n", "utf-8")


def _by_meaning(hand: Hand, wish: str, places: Sequence[Path]) -> Any:
    _may_read(hand)
    hits = hand.mind.find(wish, places, hand.stop, hand.say)
    if not hits:
        raise Trouble(f"I find nothing in your files that is {wish}")
    if not hits[0].sure:
        raise Trouble(f"I am not sure. Closest is {hits[0].path.name}: {hits[0].about}")
    return hits[0]


def _all_by_meaning(hand: Hand, wish: str, folder: Path) -> list[Path] | None:
    """Every file of a folder that fits. The user sees them first, because this is a judgement."""
    hits = hand.mind.select(wish, folder, hand.stop, hand.say)
    if not hits:
        raise Trouble(f"I have looked into every file in {folder.name}, and none is {wish}")
    names = "; ".join(f"{h.path.name}, {h.about.rstrip('.')}" for h in hits[:6]) + (f"; and {len(hits) - 6} more" if len(hits) > 6 else "")
    if not hand.agrees(f"These {len(hits)} fit: {names}. Shall I take them?" if len(hits) > 1 else f"Only one fits: {names}. Shall I take it?"):
        raise Trouble("Then I leave them")
    return [h.path for h in hits]


def _shown_document(hand: Hand) -> Path | None:
    """The file that is open in the window in front, known by its title."""
    for win in hand.parts.windows()[:4]:
        if win.minimized or win.process == "explorer":
            continue
        name = re.split(r"\s[-–—|]\s", win.title)[0].strip(" *●")
        if len(name) > 2:
            hits = [f.path for f in facts.walk([p for n, p in hand.folders().items() if n != "home"], hand.stop, 5.0) if name.lower() in (f.path.name.lower(), f.path.stem.lower())]
            if hits:
                return max(hits, key=lambda p: p.stat().st_mtime)
    return None


class NoFile(Trouble):
    """It was not said which file."""


def _document(hand: Hand, name: str) -> tuple[list[Path], str]:
    """The files a question is about, and a word on how one was found."""
    if hand.mind is None:
        raise Trouble("I cannot read files at the moment")
    if not name.strip() or _THESE.match(name) or re.fullmatch(r"(?i)(?:this|the|that) (?:document|pdf|page|letter|text|photo|image|table|contract)", name.strip()):
        front = _front(hand)
        if front is not None and front[1]:
            return [p for p in front[1] if p.is_file()][:6], ""
        if hand.reading:
            return hand.reading, ""
        shown = _shown_document(hand)
        if shown is not None:
            return [shown], ""
        if hand.touched and hand.touched[0].is_file():
            return hand.touched[:6], ""
        raise NoFile("Which file? Select it in File Explorer, open it, or tell me what it is about")
    roots = [p for n, p in hand.folders().items() if n != "home"]
    bare = re.sub(r"(?i)^(?:the |my )?(?:file |document )?(?:called |named )?", "", name).strip().lower()
    exact = [f.path for f in facts.walk(roots, hand.stop, 5.0) if bare in (f.path.name.lower(), f.path.stem.lower())]
    if len(exact) > 1:
        exact = [max(exact, key=lambda p: p.stat().st_mtime)]
    if exact:
        return exact, ""
    hit = _by_meaning(hand, name, [])
    return [hit.path], f" That is from {hit.path.name}."


class NotInFile(Trouble):
    """The question may be meant for something else than the file."""


@skill("ask_file", 14, "answer a question about what is IN one of the user's own files (text: the whole question; place: which file, by its name or by what it is, such as rental contract; empty for this file or the one just talked about)",
       "How much notice do I have to give in my rental contract?", "text")
@_files
def _ask_file(hand: Hand, ask: Ask) -> Told:
    told = None
    try:
        files, where = _document(hand, ask.place)
        told = hand.mind.answer(ask.text, files, hand.stop, hand.say, hand.context)
    except NoFile:
        files, where = [], ""
    if (told is None or not told.found) and not ask.place.strip() and re.search(r"(?i)\b(?:my|our|i|we)\b", ask.text):
        _may_read(hand)  # no paper was named, so look for the one that says it
        for hit in [h for h in hand.mind.find(f"a paper of the user that answers: {ask.text}", [], hand.stop, hand.say, 4) if h.path not in files][:2]:
            other = hand.mind.answer(ask.text, [hit.path], hand.stop, hand.say)
            if other.found:
                told, files, where = other, [hit.path], f" That is from {hit.path.name}."
                break
    if told is None:
        raise NotInFile("I find no file that says that")
    hand.reading = files
    if not told.found:
        raise NotInFile(told.said if told.said != "That is not in the file." else f"{files[0].name} does not say that")
    return Told(told.said + where, told.points, aloud=True)


@skill("summarize_file", 14, "say what a file is and what matters in it (place: which file, by its name or by what it is; empty for this file; text: \"all of it\" if every part shall be read)", "What does this PDF say?")
@_files
def _sum_up(hand: Hand, ask: Ask) -> Told:
    thorough = re.search(r"(?i)\b(?:all of it|everything|thorough\w*|completely|in detail|every (?:part|page)|whole)\b", ask.text) is not None
    files, where = _document(hand, ask.place or ("" if thorough else ask.text))
    if len(files) > 1:
        cards = [hand.mind.summary(p, hand.stop, hand.say) for p in files]
        hand.reading = files
        return Told(f"I have read {len(files)} files. {cards[0].said}", [(p.name, c.said[:190]) for p, c in zip(files, cards)], aloud=True)
    told = hand.mind.summary(files[0], hand.stop, hand.say, thorough)
    hand.reading = files
    if not told.found:
        raise Trouble(told.said)
    return Told(told.said + where, told.points, aloud=True)


@skill("compare_files", 14, "how two files differ in what they say (text: the first file, to: the second; both empty for the two selected ones)", "Compare the two offers for the bathroom")
@_files
def _compare(hand: Hand, ask: Ask) -> Told:
    front = _front(hand)
    if not ask.to.strip() and front is not None and len(front[1]) == 2:  # what is selected counts first
        pair = front[1]
    elif ask.to.strip():
        pair = [_document(hand, ask.text)[0][0], _document(hand, ask.to)[0][0]]
    else:  # "the two offers"
        _may_read(hand)
        hits = [h for h in hand.mind.find(ask.text, [], hand.stop, hand.say) if h.sure]
        if len(hits) != 2:
            raise Trouble(f"I find {len(hits)} files for {ask.text}. Select the two in File Explorer")
        pair = sorted((h.path for h in hits), key=lambda p: p.stat().st_mtime)
    if pair[0] == pair[1]:
        raise Trouble("That is the same file twice. Select the two in File Explorer")
    told = hand.mind.compare(pair[0], pair[1], hand.stop)
    hand.reading = pair
    if not told.found:
        raise Trouble(told.said)
    return Told(told.said, told.points, aloud=True)


@skill("find_by_meaning", 14, "find a file by what it is ABOUT, when its name is not known (text: what it is about; place: the folder, if one is named)", "Where is the bill from the dentist?", "text")
@_files
def _find_meaning(hand: Hand, ask: Ask) -> Told:
    _may_read(hand)
    hits = hand.mind.find(ask.text, [_where(hand, ask.place or ask.folder)] if ask.place or ask.folder else [], hand.stop, hand.say)
    if not hits:
        return Told(f"I have looked through your files and find nothing that is {ask.text}.", aloud=True)
    hand.reading = [hits[0].path]
    hand.touched, hand.copied = [hits[0].path], False
    lead = "It is" if hits[0].sure else "I am not sure, but closest is"
    return Told(f"{lead} {hits[0].path.name} in {hits[0].path.parent.name}: {hits[0].about.rstrip('.')}.", [(h.path.name, f"{h.about}, in {h.path.parent.name}") for h in hits[:7]], aloud=True)


@skill("open_document", 14, "open a file by its name or by what it is about (text: which one)", "Open my rental contract", "text")
@_files
def _open_document(hand: Hand, ask: Ask) -> Told:
    files, _ = _document(hand, ask.text)
    file = files[0]
    if file.suffix.lower() in (".exe", ".msi", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".scr", ".lnk", ".reg", ".com", ".hta", ".jar", ".py", ".pyw"):
        raise Trouble(f"{file.name} is a program. Start such a thing yourself if you trust it")
    _opened(hand, lambda: os.startfile(file), file.name)
    hand.reading = [file]
    return Told(f"{file.name} is open")


@skill("tidy_folder", 14, "put all files of a folder in order, in a fitting structure of folders and subfolders, by what they are about (place: the folder; text: how, if the user says so)", "Organise my downloads")
@_files
def _tidy(hand: Hand, ask: Ask) -> Told:
    folder = _where(hand, ask.place or ask.folder)
    files, unfinished = tidy.loose(folder)
    if len(files) < 2:
        raise Trouble(f"There is nothing to sort in {folder.name}")
    wish = ask.text if ask.text.lower() != (ask.place or ask.folder).lower() else ""
    know_how = hand.know_how("putting a large folder of mixed personal files in order") if len(files) > 30 and hand.plan is None else ""
    before: tidy.Plan | None = None
    made, here = None, frozenset(files)
    if hand.plan is not None and hand.plan[:2] == (folder, here) and time.monotonic() - hand.plan[3] < config.RECENT_S:
        made = hand.plan[2]  # it was shown a while ago and is still right
    question, hand.plan = "", None
    for _ in range(20):  # the user may ask and change as often as they like
        if made is None:
            made = hand.mind.in_order(folder, files, hand.stop, hand.say, wish, know_how, before)
            if made is None:
                raise Trouble("I stopped, nothing was moved" if hand.stop() else "I could not find a good order for them. Nothing was moved")
            hand.think("Why this structure", made.why)
            for one in made.folders:
                if one.path in made.counts():
                    hand.think(f"{one.path}, {tidy.so_many(made.counts()[one.path])}", one.holds)
        seen = hand.show(Board(f"A structure for {folder.name}", [tidy.as_tree(made, folder)], made.why or f"{tidy.so_many(len(made.places))} get a place. Click a folder to see what goes into it. Nothing is moved before you say so.",
                               [("Move the files", "yes"), ("Leave it as it is", "no")], "Say or write what shall be different", "structure"))
        if not question:
            question = (f"I have a place for {tidy.so_many(len(made.places))} in {folder.name}. The window shows you the structure" if seen else tidy.in_words(made, folder)) + ". Shall I move them, or what shall be different?"
        answer = hand.ask(question).strip()
        if not answer:
            hand.plan = folder, here, made, time.monotonic()
            return Told("I got no answer, so nothing was moved. I keep the plan: ask me again and I show it at once")
        meant = hand.judge(question, answer, made.tree())
        if meant.means == "yes":
            break
        if meant.means == "no":
            return Told("Okay, I leave everything where it is")
        if meant.means == "change":
            hand.say("I change the plan")
            question = ""
            if not hand.mind.changes(made, meant.wish, hand.stop):
                wish, before, made = f"{wish}. {meant.wish}".strip(". "), made, None
        else:
            question = f"{meant.reply} Shall I move them?" if meant.reply else "I did not understand that. Shall I move the files as the plan shows, yes or no? Or tell me what shall be different."
    else:
        return Told("I leave everything where it is for now")
    if not made.places:
        return Told("Then there is nothing to move")
    moved, new, stayed = tidy.carry_out(made, folder)
    hand.back.append(("the files", lambda: tidy.take_back(moved, new)))
    hand.made += new
    done = tidy.as_tree(made, folder)
    done.edit = None
    hand.show(Board(f"{folder.name} is in order", [done], f"{tidy.so_many(len(moved))} moved. You can take it all back until I am closed.", [("Put everything back", "put it back")], "Ask or say what comes next", "structure"))
    rows: dict[str, str] = {}
    for top, count in made.main().most_common():
        below = [f"{place.partition('/')[2]} {n}" for place, n in sorted(made.counts().items()) if place.startswith(f"{top}/")]
        rows[top] = tidy.so_many(count) + (f": {', '.join(below)}" if below else "")
    left = len(stayed) + len(made.unplaced)
    rest = (f". {left} stayed where they are, because they are open or fit nowhere" if left else "") + (f". {unfinished} still loading, so I left them" if unfinished else "")
    return Told(f"{tidy.so_many(len(moved))} {'are' if len(moved) != 1 else 'is'} in order now, in {len(rows)} main folder{'s' if len(rows) > 1 else ''}{rest}", list(rows.items())[:12])


@skill("show_thoughts", 12, "show in a window what you, the assistant, thought and did step by step for the last request", "Show me your thoughts")
def _show_thoughts(hand: Hand, ask: Ask) -> Told:
    board = hand.thoughts()
    if board is None:
        raise Trouble("I have not done anything yet that I could tell my thoughts about")
    if not hand.show(board):
        return Told(board.title, [(head, more) for head, more in getattr(board.parts[0], "items", [])][-8:])
    return Told("These were my thoughts")


@skill("name_files", 14, "give files telling names from what is in them (text: which ones, or these; place: the folder)", "Give these scans proper names")
@_files
def _name_files(hand: Hand, ask: Ask) -> Told:
    if ask.text.strip() and not _THESE.match(ask.text) or not (ask.place or ask.folder):
        files = [p for p in _which(hand, ask) if p.is_file()]
    else:
        files = [p for p in filework._entries(_where(hand, ask.place or ask.folder)) if p.is_file()]
    names = hand.mind.names(files[:60], hand.stop, hand.say)
    if not names:
        return Told("Their names are good already, or I cannot tell from what is in them")
    plan = "; ".join(f"{p.name} becomes {name}" for p, name in list(names.items())[:6]) + (f"; and {len(names) - 6} more" if len(names) > 6 else "")
    if hand.show(Board("New names", [Table(["Now", "Then"], [[p.name, f"{name}{p.suffix}"] for p, name in names.items()])], "Made from what stands in the files.", [("Use these names", "yes"), ("Leave them", "no")], name="names")):
        plan = f"I have better names for {tidy.so_many(len(names))}. The window shows them"
    if not hand.agrees(f"{plan}. Shall I name them like that?"):
        return Told("I leave the names")
    done: list[tuple[Path, Path]] = []
    hand.back.append(("the names", lambda: [now.rename(old) for old, now in reversed(done) if now.exists() and not old.exists()]))
    for path, name in names.items():
        done.append((path, filework.rename(path, filework.free(path.with_name(filework.good_name(name) + path.suffix)).stem)))
    hand.touched = [now for _, now in done]
    return Told(f"{len(done)} file{'s have' if len(done) > 1 else ' has'} a new name", [(now.name, f"was {old.name}") for old, now in done[:7]])
