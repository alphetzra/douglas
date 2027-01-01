"""Decides whether a request is something to build, which files belong to it, and where the result goes."""

import re
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from core.privacy_guard import blocked_keyword
from core.vlm_client import VLMClient

_MAY_BE_JOB = re.compile(
    r"(?i)\b(?:mak\w*|creat\w*|build\w*|generat\w*|writ\w*|program\w*|app|game|tool|script|calculat\w*|work out|"
    r"comput\w*|sort\w*|organi[sz]\w*|renam\w*|convert\w*|merg\w*|combin\w*|split\w*|compar\w*|clean\w*|filter\w*|"
    r"extract\w*|summari[sz]\w*|count\w*|sum|total\w*|put|collect|find|list|show me|turn .+ into|how (?:many|much)|"
    r"which|chart|graph|diagram|report|spreadsheet|excel|workbook|table|csv|word document|docx?|invoices?|"
    r"timesheet|budget|calendar|schedule|plan|files?|folders?|photos?|pictures?|pdfs?|duplicates?)\b")


class Way(BaseModel):
    model_config = ConfigDict(extra="forbid")

    way: Literal["job", "setting", "open", "answer", "web", "screen"]
    ask: str = Field(max_length=140)


_WAYS = """Decide the most direct way for a Windows assistant to do a request. Ways:
job: make, change, sort, compare, rename, convert or calculate files, tables, documents, letters or small programs. Done by a program, without opening an app
setting: change or show a Windows setting (sound, display, Bluetooth, time, updates, default apps ...). Done through its settings page
open: only open a program, file, folder or web page, nothing more
answer: talking: an opinion, advice, an explanation, arithmetic, small talk or a short text to say. Never for facts with figures, names, dates or rankings about the world
web: needs current information or facts about the world (the largest, oldest or cheapest of something, how many, how long, who, when, prices, news), ALSO if they shall become a list, table, spreadsheet, report or program and the user did not give the data. Not for something of the user's own that they will fill in, such as a budget, plan, checklist or template: that is a job
screen: something inside a running program or on the visible screen that only works there (play a song in an app, draw in Paint, press a button, fill in a form in a window, change the document that is open there)
Prefer job over screen whenever the result is a file. If something essential is missing that only the user can know (which person, how much), set ask to one short question, otherwise leave it empty. Never ask where files are; they are looked for. Also ask before deleting, sending or paying."""


class Need(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2, max_length=40)
    makes: Literal["files", "a program with a window or a game"]
    changes_last_result: bool
    needs_files: bool
    numbers: list[Annotated[int, Field(ge=1)]] = Field(max_length=12)


_NEED = """You prepare a job for a programmer. You get the user's request and a numbered list of files and folders on this PC.
name: a short name for the result, as a user would name the file, 2 to 5 words, no ending.
makes: "a program with a window or a game" only if the user wants a program, app, tool or game to use; otherwise "files".
changes_last_result: true only if there is a LAST RESULT and the request wants something about it changed or added.
needs_files: whether the request works on files the user already has.
numbers: the entries the request is about, by their numbers; a folder only if its whole content is meant. Take what the words of the request say. If it needs no files, or none of the entries fits, leave it empty."""


_PROGRAM = re.compile(r"(?i)\b(?:apps?|programs?|applications?|software|games?|tools?|calculators?|converters?|widgets?|"
                      r"timers?|stopwatch|editors?|quiz(?:zes)?|simulators?|trainers?|with (?:a|its own) window)\b")
_FILE = re.compile(r"(?i)\b(?:excel|spreadsheet|workbook|csv|word (?:file|document)|docx?|xlsx?|html|web ?page)\b|"
                   r"\b(?:list|table|overview|report|names) (?:of|with)\b[^.]*\b(?:apps|programs|games|tools)\b")


def wants_program(goal: str, need: "Need") -> bool:
    """Only if the words say so: the model alone takes a chart for a program."""
    return need.makes != "files" and _PROGRAM.search(goal) is not None and _FILE.search(goal) is None


def is_job(vlm: VLMClient, goal: str, cancelled: Callable[[], bool], made: str = "") -> Way | None:
    """The way for this request, if its words could mean a job at all."""
    if not _MAY_BE_JOB.search(goal):
        return None
    way = way_of(vlm, goal, cancelled, made)
    return way if way is not None and way.way == "job" else None


def way_of(vlm: VLMClient, goal: str, cancelled: Callable[[], bool], made: str = "") -> Way | None:
    """``made`` is the file or program Douglas has just built, which a request may want changed."""
    just = f"\nJUST MADE: the assistant itself has just made \"{made}\". Changing or extending that is a job, never screen." if made else ""
    return vlm.ask(Way, _WAYS, f"REQUEST: {goal}{just}", cancelled)


# --- Files of the user ---------------------------------------------------------
_SKIPPED = frozenset({"appdata", "node_modules", "__pycache__", ".git", ".venv", "venv", "site-packages", "checks"})
_KINDS = frozenset({".csv", ".tsv", ".xlsx", ".docx", ".txt", ".md", ".json", ".html", ".htm", ".xml", ".pdf",
                    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".mp4", ".mov", ".mp3", ".wav", ".pptx", ".xls",
                    ".doc", ".zip", ".log", ".ics", ".vcf"})
_COMMON = frozenset("""the a an of to in on for and or my me with from by it is are this that all into as at file files
folder folders make create new please last each every them out up""".split())


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[^\W_]+", text.lower()) if len(w) > 1 and w not in _COMMON}


@dataclass(frozen=True)
class Entry:
    path: Path
    score: float
    named: bool  # the request says its name

    def line(self) -> str:
        if self.path.is_dir():
            return f"[folder] {self.path.name} (in {self.path.parent.name})"
        return f"{self.path.name} (in {self.path.parent.name})"


def _walk(folder: Path, depth: int, deadline: float) -> Iterable[Path]:
    try:
        entries = sorted(folder.iterdir())
    except OSError:
        return
    for entry in entries:
        if time.monotonic() > deadline:
            return
        name = entry.name.lower()
        if name.startswith((".", "~$", "$", "backup")) or name in _SKIPPED or blocked_keyword(entry.name):
            continue
        try:
            is_folder = entry.is_dir() and not entry.is_symlink() and not entry.is_junction()
        except OSError:
            continue
        if is_folder:
            yield entry
            if depth > 1:
                yield from _walk(entry, depth - 1, deadline)
        elif entry.suffix.lower() in _KINDS:
            yield entry


def candidates(goal: str, places: Sequence[Path], limit: int = 40) -> list[Entry]:
    """Files and folders the request could mean, the best first. Only names are looked at, on this PC."""
    said, wanted, now = goal.lower(), _words(goal), time.time()
    deadline = time.monotonic() + 3.0
    found: list[Entry] = []
    for place in places:
        for path in [place, *_walk(place, 3, deadline)]:
            name = path.name.lower()
            stem = name if path.is_dir() else path.stem.lower()
            exact = re.search(rf"(?<![\w.]){re.escape(name)}(?!\w)", said) is not None
            whole = len(stem) > 2 and stem not in _COMMON and re.search(rf"(?<!\w){re.escape(stem)}(?!\w)", said) is not None
            common = len(wanted & _words(stem))
            try:
                age = (now - path.stat().st_mtime) / 86400
            except OSError:
                continue
            score = 10 * exact + 5 * whole + 2 * common + max(0.0, 1 - age / 30)
            if path == place and not whole:
                continue
            if score > 0.2:
                found.append(Entry(path, score, exact or whole))
    found.sort(key=lambda entry: -entry.score)
    return found[:limit]


def understand_job(vlm: VLMClient, goal: str, entries: Sequence[Entry], cancelled: Callable[[], bool],
                   last: str = "") -> tuple[Need, list[Entry]] | None:
    listed = "\n".join(f"{i}. {entry.line()}" for i, entry in enumerate(entries, 1)) or "(nothing)"
    need = vlm.ask(Need, _NEED, f"REQUEST: {goal}\n\nLAST RESULT: {last or 'none'}\n\nFILES AND FOLDERS:\n{listed}", cancelled)
    if need is None:
        return None
    chosen = [entries[n - 1] for n in dict.fromkeys(need.numbers) if n <= len(entries)] if need.needs_files else []
    # A file inside a chosen folder comes along anyway.
    folders = [e.path for e in chosen if e.path.is_dir()]
    chosen = [e for e in chosen if not any(e.path != f and f in e.path.parents for f in folders)]
    return need, chosen


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    number: int = Field(ge=0)


def practised(vlm: VLMClient, goal: str, jobs: Sequence, cancelled: Callable[[], bool]):  # type: ignore[no-untyped-def,type-arg]
    """The kept job that does exactly this, if there is one."""
    if not jobs:
        return None
    listed = "\n".join(f"{i}. {job.name}: {job.task[:260]}" for i, job in enumerate(jobs, 1))
    choice = vlm.ask(Choice, "Which of these practised jobs does exactly what the user wants? A job that only sounds "
                     "similar, uses another period, person or value, or gives another result does not count. number: "
                     "its number, or 0 for none.\n" + listed, f"REQUEST: {goal}", cancelled)
    return jobs[choice.number - 1] if choice is not None and 0 < choice.number <= len(jobs) else None


def safe_name(name: str) -> str:
    text = re.sub(r"\s+", " ", re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", name)).strip(" .")[:50]
    return f"{text[:1].upper()}{text[1:]}" if text and not re.fullmatch(r"(?i)con|prn|aux|nul|com\d|lpt\d", text) else "Result"
