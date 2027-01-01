"""What Douglas has made: programs, documents and tables, so that it finds them again and can change them.

The folder itself is the truth: everything in Documents, Douglas (and Apex, as it was called before) counts, also after a
restart and if it was made long ago. What was saved elsewhere, such as on the desktop, is noted in the local database.
"""

import hashlib
import re
import shutil
import sqlite3
import time
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, create_model

import config
from core.filetext import READABLE
from core.privacy_guard import scrub
from core.vlm_client import VLMClient

_KINDS = {".docx": "Word file", ".xlsx": "Excel file", ".pdf": "PDF", ".csv": "table", ".txt": "text file", ".md": "text file", ".html": "web page"}


@dataclass(frozen=True)
class Thing:
    path: Path  # for a program its .py file
    name: str
    kind: str
    what: str  # the request it was made for, if it is known
    changed: float

    @property
    def is_program(self) -> bool:
        return self.kind == "program"


def program_in(folder: Path) -> Path | None:
    """The program in a folder that Douglas made: a .py file with the name of the folder, or the only one."""
    try:
        files = [p for p in folder.glob("*.py") if p.is_file()]
    except OSError:
        return None
    named = [p for p in files if p.stem.lower() == folder.name.lower()]
    return named[0] if named else files[0] if len(files) == 1 else None


def _bare(name: str) -> str:
    return " ".join(w for w in re.findall(r"\w+", re.sub(r"\.(?:docx|xlsx|pdf|txt|md|html|csv|py|cmd)\b", "", name.lower()))
                    if w not in ("the", "my", "your", "a", "an", "program", "app", "tool", "file", "table", "document", "excel", "word", "pdf", "called", "named"))


class MadeBook:
    def __init__(self, places: Callable[[], Sequence[Path]], path: Path = config.MEMORY_DB) -> None:
        self._places, self._path = places, path
        with closing(self._connect()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS made (path TEXT PRIMARY KEY, what TEXT NOT NULL, made_on TEXT NOT NULL)")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self._path)
        db.execute("PRAGMA secure_delete = ON")
        return db

    def note(self, path: Path, what: str) -> None:
        """Something new, or something that was changed: then the first purpose stays and the change is added."""
        file = program_in(path) or path if path.is_dir() else path
        with closing(self._connect()) as db, db:
            row = db.execute("SELECT what FROM made WHERE path = ?", (str(file),)).fetchone()
            text = scrub(" ".join(what.split()))[:240]
            if row and text not in row[0]:
                text = f"{row[0]}; then: {text}"[-420:] if row[0] else text
            elif row:
                text = row[0]
            db.execute("INSERT OR REPLACE INTO made VALUES (?, ?, ?)", (str(file), text, datetime.now().isoformat(timespec="minutes")))

    def _versions(self, path: Path) -> Path:
        return self._path.parent / "versions" / hashlib.sha256(str(path).lower().encode()).hexdigest()[:20]

    @staticmethod
    def _next(folder: Path, suffix: str) -> Path:
        """A name that is later than all others, also if the clock of Windows has not moved on yet."""
        return folder / f"{max([time.time_ns(), *(int(p.stem) + 1 for p in folder.iterdir() if p.stem.isdigit())])}{suffix}"

    def keep_before(self, path: Path) -> None:
        """A copy of something before it is changed, so that it can be brought back, also days later. The last five stay."""
        folder = self._versions(path)
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, self._next(folder, path.suffix))
        for old in sorted(folder.iterdir())[:-5]:
            old.unlink(missing_ok=True)

    def bring_back(self, path: Path) -> bool:
        """The version before the last change. What was there until now is kept in its place, so this can be taken back as well."""
        folder = self._versions(path)
        kept = sorted(folder.iterdir()) if folder.is_dir() else []
        if not kept:
            return False
        now = path.read_bytes() if path.exists() else b""
        path.write_bytes(kept[-1].read_bytes())
        kept[-1].unlink()
        if now:
            self._next(folder, path.suffix).write_bytes(now)
        return True

    def all(self) -> list[Thing]:
        """Everything that is still there, the newest first."""
        with closing(self._connect()) as db:
            rows = {Path(path): what for path, what in db.execute("SELECT path, what FROM made")}
        found: dict[Path, Thing] = {}

        def add(path: Path, kind: str) -> None:
            try:
                found.setdefault(path, Thing(path, path.stem if kind != "folder" else path.name, kind, rows.get(path, ""), path.stat().st_mtime))
            except OSError:
                pass
        for place in self._places():
            try:
                inside = list(place.iterdir()) if place.is_dir() else []
            except OSError:
                continue
            for entry in inside[:600]:
                if entry.name.startswith(("~", ".")):
                    continue
                if entry.is_file() and entry.suffix.lower() in READABLE:
                    add(entry, _KINDS.get(entry.suffix.lower(), "file"))
                elif entry.is_dir():
                    program = program_in(entry)
                    add(program or entry, "program" if program else "folder")
        gone = []
        for path in rows:
            if path in found:
                continue
            if path.exists():
                add(path, "program" if path.suffix.lower() == ".py" else "folder" if path.is_dir() else _KINDS.get(path.suffix.lower(), "file"))
            elif path.parent.exists():  # deleted or moved; a drive that is only unplugged is no reason to forget
                gone.append((str(path),))
        if gone:
            with closing(self._connect()) as db, db:
                db.executemany("DELETE FROM made WHERE path = ?", gone)
        return sorted(found.values(), key=lambda t: -t.changed)

    def listed(self, about: str = "", most: int = 14) -> str:
        """For Muse: names, kinds and purposes. What the words speak of comes first."""
        words = set(_bare(about).split())
        things = self.all()
        chosen = [t for t in things if len(words & set(_bare(t.name).split())) > 0]
        chosen += [t for t in things if t not in chosen]
        return "\n".join(f"- {t.name} ({t.kind}, {datetime.fromtimestamp(t.changed):%d %b %Y}{', in ' + (t.path.parent.parent if t.is_program else t.path.parent).name})"
                         + (f": {t.what[:130]}" if t.what else "") for t in chosen[:most])

    def of(self, path: Path) -> Thing | None:
        return next((t for t in self.all() if t.path == path or t.is_program and t.path.parent == path), None)

    def find(self, wish: str, vlm: VLMClient | None = None, stop: Callable[[], bool] = lambda: False) -> Thing | None:
        """The thing that is meant: by its name, or by its meaning if Muse may help."""
        things, bare = self.all(), _bare(wish)
        if not things or not bare:
            return None
        ending = re.search(r"\.(docx|xlsx|pdf|txt|md|html|csv|py)\b", wish.lower())
        fitting = [t for t in things if not ending or t.path.suffix.lower() == f".{ending[1]}"] or things
        same = [t for t in fitting if _bare(t.name) == bare]
        if same:
            return same[0]
        words = set(bare.split())
        partly = [t for t in fitting if words <= set(_bare(t.name).split())]
        if len(partly) == 1:
            return partly[0]
        if vlm is None:
            return None
        names: dict[str, Thing] = {}
        for t in (partly or fitting)[:40]:
            names.setdefault(f"{t.name} ({t.kind})", t)
        none = "none of them"
        form = create_model("Which", __config__=ConfigDict(extra="forbid"), which=(Literal[(none, *names)], ...))  # type: ignore[call-overload]
        seen: BaseModel | None = vlm.ask(form, f"Somebody speaks of one thing out of a list. which: the one they surely mean by its name, kind and purpose, or \"{none}\". A word in common is not enough.",
                                         "THE LIST:\n" + "\n".join(f"- {name}{': ' + t.what[:120] if t.what else ''}" for name, t in names.items()) + f"\n\nTHEY SPEAK OF: {wish}", stop)
        return names.get(getattr(seen, "which", ""))
