"""Learns the commands of a program from the program itself: menus, ribbon tabs and shortcuts.

It unfolds menus and switches ribbon tabs through Windows' accessibility interface and writes
down what is there. While looking it never presses a command. Everything stays on this PC.
"""

import re
import sqlite3
import time
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import date, timedelta
from difflib import get_close_matches
from pathlib import Path
from typing import TYPE_CHECKING, Any

import config
from core.privacy_guard import scrub

if TYPE_CHECKING:
    from core.screen_som import WindowInfo, WindowsDesktop

# Their tabs and buttons are pages, files and conversations, not commands.
# They are only read when the user asks Douglas to learn them, and then only the menu of the program itself.
NOT_MAPPED = frozenset({"chrome", "msedge", "firefox", "brave", "opera", "explorer", "claude",
                        "applicationframehost", "searchhost"}) | config.TERMINAL_PROCESSES \
    | config.MESSAGING_PROCESSES
_PRIVATE_LISTS = re.compile(r"(?i)\b(?:recent|history|bookmarks?|favou?rites|window|reopen|zuletzt)\b")
_MENU_BUTTON = re.compile(r"(?i)^(?:(?:google )?chrome|brave|settings and more.*|(?:open |main |application |app )*menu|customi[sz]e and control.*|more options)$")
_LISTS = re.compile(r"(?i)\b(?:recent|history|bookmarks?|favou?rites|reopen|passwords?|payment)\b")
MENU = "Menu"  # how the menu behind that button is called in paths
_OF_THE_USER = re.compile(r"(?i)^(?:your (?:chrome|profile|edge)|guest|managed by|sign|signed|profile|tools and actions|exit)\b")  # accounts, headings, and the way out
_TAIL_KEYS = re.compile(r"\s*\(?((?:(?:Ctrl|Shift|Alt|Win)\+)+[\w.,+-]{1,9}|F\d{1,2})\)?$")
_FILE_LIKE = re.compile(r"(?i)\\|:/|\.[a-z0-9]{2,5}$|^\W*\d+\W*$|@")
_BUTTON, _SPLIT, _MENU_ITEM, _TAB = 50000, 50031, 50011, 50019
_CHECK, _RADIO, _COMBO, _LIST_ITEM = 50002, 50013, 50003, 50007
_KINDS = (_BUTTON, _SPLIT, _MENU_ITEM, _CHECK, _RADIO, _COMBO)
_MENU_BAR, _DOCUMENT, _TREE, _GRID = 50010, 50030, 50023, 50028
_NAME, _TYPE, _KEYS, _ACCESS, _HELP, _FOLDED, _CHOSEN = (
    30005, 30003, 30006, 30007, 30013, 30070, 30079)
_OLD_KEYS = 30094  # where older programs keep their shortcuts


@dataclass(frozen=True)
class Command:
    path: str  # such as "Insert > Table"
    keys: str = ""  # such as "Ctrl+T"
    hint: str = ""


def clean_name(name: str) -> str:
    """A command's name without shortcut, dots and mnemonic marks."""
    name = _TAIL_KEYS.sub("", " ".join(name.split("\t")[0].replace("&", "").split()))
    return name.rstrip(" .…:")


def is_command_name(name: str) -> bool:
    return 1 < len(name) <= 60 and _FILE_LIKE.search(name) is None


# --- Store ------------------------------------------------------------------
class AppMaps:
    """Command lists per program, in the same local database as the memory."""

    def __init__(self, path: Path = config.MEMORY_DB) -> None:
        self._path = path
        with closing(self._connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS app_commands (
                process TEXT NOT NULL, path TEXT NOT NULL, keys TEXT NOT NULL,
                hint TEXT NOT NULL, seen_on TEXT NOT NULL, UNIQUE (process, path))""")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self._path)
        db.execute("PRAGMA secure_delete = ON")
        return db

    def save(self, process: str, commands: Sequence[Command]) -> None:
        today = date.today().isoformat()
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM app_commands WHERE process = ?", (process,))
            db.executemany("INSERT OR IGNORE INTO app_commands VALUES (?, ?, ?, ?, ?)",
                           [(process, scrub(c.path), c.keys, scrub(c.hint), today)
                            for c in commands])

    def is_known(self, process: str) -> bool:
        oldest = (date.today() - timedelta(days=config.APP_MAP_DAYS)).isoformat()
        with closing(self._connect()) as db:
            return db.execute("SELECT 1 FROM app_commands WHERE process = ? AND seen_on >= ?",
                              (process, oldest)).fetchone() is not None

    def commands(self, process: str) -> list[Command]:
        with closing(self._connect()) as db:
            return [Command(*row) for row in db.execute(
                "SELECT path, keys, hint FROM app_commands WHERE process = ? "
                "ORDER BY rowid", (process,))]

    def forget(self, process: str) -> int:
        with closing(self._connect()) as db, db:
            return db.execute("DELETE FROM app_commands WHERE process = ?", (process,)).rowcount


def find_command(name: str, commands: Sequence[Command]) -> Command:
    """The command the model means, or ValueError with the closest names."""
    def plain(text: str) -> str:
        return " > ".join(clean_name(part).casefold() for part in text.split(">"))

    # The model sometimes copies a shortcut along with the name.
    wanted = plain(re.sub(r"\s*\((?:ctrl|alt|shift|f\d)[^)]*\)\s*$", "", name, flags=re.IGNORECASE))
    paths = {plain(c.path): c for c in commands}
    if wanted in paths:
        return paths[wanted]
    ends = [c for path, c in paths.items() if path.split(" > ")[-1] == wanted.split(" > ")[-1]]
    if len(ends) == 1:
        return ends[0]
    close = [c.path for c in ends] or [
        paths[p].path for p in get_close_matches(wanted, paths, 5, 0.4)]
    raise ValueError(f"there is no command '{name[:80]}'"
                     + (f"; did you mean {', '.join(close[:5])}?" if close else ""))


# --- Reading and running ----------------------------------------------------
class CommandReader:
    """Walks through the menus and ribbon tabs of one window."""

    def __init__(self, desktop: "WindowsDesktop") -> None:
        self._desktop = desktop
        self._uia: Any = desktop.uia
        cache = self._uia.CreateCacheRequest()
        for prop in (_NAME, _TYPE, _KEYS, _ACCESS, _HELP, _FOLDED, _CHOSEN, _OLD_KEYS):
            cache.AddProperty(prop)
        self._cache = cache

    def _all(self, root: Any, kinds: Sequence[int], scope: int = 4) -> list[Any]:
        return self._desktop.find_all(root, kinds, self._cache, children_only=scope == 2,
                                      limit=1200)

    def _fold(self, element: Any, method: str) -> bool:
        pattern = self._desktop._pattern(element, 10005, "IUIAutomationExpandCollapsePattern")
        if pattern is None:
            return False
        getattr(pattern, method)()
        return True

    @staticmethod
    def _command(element: Any, where: str) -> Command | None:
        name = clean_name(element.CachedName or "")
        if not is_command_name(name):
            return None
        raw = element.CachedName or ""
        keys = (element.GetCachedPropertyValue(_KEYS) or "").strip()
        tail = _TAIL_KEYS.search(raw)
        if len(keys) < 2:  # a single letter only works while the menu is open
            keys = raw.split("\t")[1].strip() if "\t" in raw else tail[1] if tail else keys if where == "" else ""
        old = (element.GetCachedPropertyValue(_OLD_KEYS) or "").strip()
        if not keys and re.match(r"(?i)(?:ctrl|strg|shift|alt)\+\S{2,}|(?:ctrl|strg|shift)\+|f\d", old):
            keys = old
        hint = " ".join((element.GetCachedPropertyValue(_HELP) or "").split())[:100]
        return Command(f"{where} > {name}" if where else name, keys[:30], hint)

    # Ribbon
    def _tabs(self, root: Any) -> list[Any]:
        """Tabs of a ribbon. Tabs of documents carry no access key and are left alone."""
        return [tab for tab in self._all(root, (_TAB,))
                if (tab.GetCachedPropertyValue(_ACCESS) or "").startswith("Alt")
                and is_command_name(clean_name(tab.CachedName or ""))]

    def _show_tab(self, tab: Any) -> None:
        select = self._desktop._pattern(tab, 10010, "IUIAutomationSelectionItemPattern")
        if select is not None:
            select.Select()

    def _ribbon(self, root: Any, tab_name: str) -> list[Command]:
        found = []
        for element in self._all(root, _KINDS):
            access = element.GetCachedPropertyValue(_ACCESS) or ""
            keys = element.GetCachedPropertyValue(_KEYS) or ""
            if access.count(",") < 2 and not keys:
                continue  # the frame of the window, or something without a fixed place
            command = self._command(element, tab_name)
            if command is not None and command.path.split(" > ")[-1] != "More Options":
                found.append(command)
        return found

    # Menus
    def _menus(self, root: Any) -> list[Any]:
        menus: list[Any] = []
        for bar in self._all(root, (_MENU_BAR,)):
            if (bar.CachedName or "") != "System":
                menus += [m for m in self._all(bar, (_MENU_ITEM,), 2)
                          if is_command_name(clean_name(m.CachedName or ""))]
        return menus

    def _menu_button(self, root: Any) -> Any:
        """The one button behind which modern programs keep their whole menu."""
        return next((b for b in self._all(root, (_BUTTON, _SPLIT, _MENU_ITEM)) if b.GetCachedPropertyValue(_FOLDED) in (0, 1)
                     and _MENU_BUTTON.match(clean_name(b.CachedName or ""))), None)

    def _below(self, window: "WindowInfo", entry: Any, where: str, known: set[str], stop: Callable[[], bool], depth: int = 0) -> list[Command]:
        """Everything behind an entry that unfolds, two levels deep."""
        found: list[Command] = []
        entries = self._unfolded(window, entry, known)
        names = known | {e.CachedName or "" for e in entries}
        for below in entries:
            command = self._command(below, where)
            if stop() or command is None or _LISTS.search(command.path) or _OF_THE_USER.match(command.path.split(" > ")[-1]):
                continue
            inside: list[Command] = []
            if below.GetCachedPropertyValue(_FOLDED) == 0 and depth < 2:
                try:
                    if self._fold(below, "Expand"):
                        inside = self._below(window, below, command.path, names, stop, depth + 1)
                        self._fold(below, "Collapse")
                except Exception:  # COM errors: some entries unfold only under the pointer
                    inside = inside or []
            found += inside or [command]
        return found

    def _listed(self, menu: Any, where: str) -> list[Command]:
        """Entries of older programs, which are all there without unfolding anything."""
        found: list[Command] = []
        for entry in self._all(menu, (_MENU_ITEM,), 2):
            command = self._command(entry, where)
            if command is None or _PRIVATE_LISTS.search(command.path):
                continue
            below = self._listed(entry, command.path) if where.count(">") < 2 else []
            found += below or [command]
        return found

    def _unfolded(self, window: "WindowInfo", menu: Any, known: set[str]) -> list[Any]:
        """The entries that appear when a menu opens, inside it or in a window of their own."""
        deadline = time.monotonic() + 0.5
        while True:
            items = self._all(menu, (_MENU_ITEM,))
            for handle in self._desktop._popups(window):
                items += self._all(self._uia.ElementFromHandle(handle), (_MENU_ITEM,))
            new = {(i.CachedName or ""): i for i in items if (i.CachedName or "") not in known}
            if new or time.monotonic() >= deadline:
                return list(new.values())
            time.sleep(0.02)

    def read(self, window: "WindowInfo", stop: Callable[[], bool]) -> list[Command]:
        root = self._uia.ElementFromHandle(window.handle)
        found: list[Command] = []
        tabs = self._tabs(root)
        chosen = next((t for t in tabs if t.GetCachedPropertyValue(_CHOSEN)), None)
        try:
            for tab in tabs:
                if stop():
                    return []
                self._show_tab(tab)
                time.sleep(0.15)  # the ribbon is redrawn
                found += self._ribbon(root, clean_name(tab.CachedName))
        finally:
            if chosen is not None:
                self._show_tab(chosen)
        menus = self._menus(root)
        button = self._menu_button(root) if not tabs and not menus else None
        if button is not None and self._fold(button, "Expand"):
            try:
                found += self._below(window, button, MENU, {""}, stop)
            finally:
                self._fold(button, "Collapse")
        tops = {menu.CachedName or "" for menu in menus}
        for menu in menus:
            if stop():
                return []
            name = clean_name(menu.CachedName)
            if _PRIVATE_LISTS.search(name):
                continue
            listed = self._listed(menu, name)
            if listed:
                found += listed
                continue
            if not self._fold(menu, "Expand"):
                continue
            try:
                entries = self._unfolded(window, menu, tops)
                names = tops | {e.CachedName or "" for e in entries}
                for entry in entries:
                    command = self._command(entry, name)
                    if command is None or _PRIVATE_LISTS.search(command.path):
                        continue
                    if entry.GetCachedPropertyValue(_FOLDED) == 0 and self._fold(entry, "Expand"):
                        found += filter(None, (
                            self._command(e, command.path)
                            for e in self._unfolded(window, entry, names)))
                        self._fold(entry, "Collapse")
                    else:
                        found.append(command)
            finally:
                self._fold(menu, "Collapse")
        return list({c.path: c for c in found}.values())[:config.APP_MAP_SIZE]

    # Running one command
    def run(self, window: "WindowInfo", command: Command) -> None:
        """Press one command. The caller has already asked the user where that is needed."""
        root = self._uia.ElementFromHandle(window.handle)
        first, *rest = command.path.split(" > ")
        tab = next((t for t in self._tabs(root) if clean_name(t.CachedName) == first), None)
        if tab is not None:
            self._show_tab(tab)
            deadline = time.monotonic() + 1
            while time.monotonic() < deadline:
                for element in self._all(root, _KINDS):
                    if clean_name(element.CachedName or "") == rest[-1] and (
                            element.GetCachedPropertyValue(_ACCESS)
                            or element.GetCachedPropertyValue(_KEYS)):
                        self._press(element, command.path)
                        return
                time.sleep(0.03)
            raise ValueError(f"'{command.path}' is not there now")
        menu = next((m for m in self._menus(root) if clean_name(m.CachedName) == first), None)
        if menu is None and first == MENU:
            until = time.monotonic() + 4  # a small bubble over the window goes away by itself
            while (menu := self._menu_button(root)) is None and time.monotonic() < until:
                bar = next((b for b in self._all(root, (_BUTTON,)) if re.match(r"(?i)^close find", b.CachedName or "")), None)
                if bar is not None:  # Chrome shows nothing else to Windows while that is open
                    self._press(bar, "Close find bar")
                time.sleep(0.15)
        if menu is None:
            raise ValueError(f"the menu '{first}' is not there now")
        known = {m.CachedName or "" for m in self._menus(root)}
        opened = [menu]
        try:
            for part in rest:
                entries = self._all(opened[-1], (_MENU_ITEM,), 2) if first != MENU else []
                if not entries:
                    self._fold(opened[-1], "Expand")
                    entries = self._unfolded(window, opened[-1], known)
                known |= {e.CachedName or "" for e in entries}
                entry = next((e for e in entries if clean_name(e.CachedName or "") == part), None)
                if entry is None:
                    raise ValueError(f"'{part}' is not in the menu now")
                opened.append(entry)
            self._press(opened[-1], command.path)
        except Exception:
            self._fold(menu, "Collapse")
            raise

    def _press(self, element: Any, path: str) -> None:
        if not element.CurrentIsEnabled:
            raise ValueError(f"'{path}' is greyed out now. Something must be selected or done first")
        for number, name, method in (
                (10000, "IUIAutomationInvokePattern", "Invoke"),
                (10015, "IUIAutomationTogglePattern", "Toggle"),
                (10010, "IUIAutomationSelectionItemPattern", "Select"),
                (10005, "IUIAutomationExpandCollapsePattern", "Expand"),
                (10018, "IUIAutomationLegacyIAccessiblePattern", "DoDefaultAction")):
            pattern = self._desktop._pattern(element, number, name)
            if pattern is not None:
                try:
                    getattr(pattern, method)()
                except Exception:  # an opened dialog keeps the call from returning in time
                    if self._desktop.active_window().handle == 0:
                        raise
                return
        raise ValueError(f"'{path}' cannot be pressed this way; use its shortcut or badge")
