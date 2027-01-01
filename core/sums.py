"""Calculations over the user's tables: Muse writes a question to a database, code answers it in milliseconds.

The tables are copied into a database that lives in memory only. It can be read and nothing else: no files, no functions
that reach outside, and a limit of time. The question is written twice, in two ways; the figures must be the same.
"""

import csv
import io
import re
import sqlite3
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from core.vlm_client import VLMClient

MOST_ROWS = 400_000
TABLES = frozenset((".csv", ".tsv", ".xlsx", ".xlsm"))
_SECONDS = 20.0


class NoSum(RuntimeError):
    """It cannot be answered this way."""


@dataclass
class Sheet:
    name: str
    columns: list[str]
    rows: list[tuple[Any, ...]]


@dataclass
class Worked:
    sheets: list[Sheet]
    sure: bool
    notes: list[str] = field(default_factory=list)


# --- Tables into the database ------------------------------------------------------------------------
def _number(value: str, comma: bool) -> float | int | None:
    text = re.sub(r"(?i)^(?:chf|eur|usd|gbp|fr\.|€|\$|£)\s*|\s*(?:chf|eur|usd|gbp|fr\.|€|\$|£)$", "", value.strip()).replace("\u00a0", "").replace("\u202f", "").replace("’", "'")
    text = re.sub(r"\.[-–—]$|\.--$", "", text)
    if comma:
        text = re.sub(r"\.(?=\d{3}(?:\D|$))", "", text).replace(",", ".")
    else:
        text = re.sub(r",(?=\d{3}(?:\D|$))", "", text)
    text = re.sub(r"'(?=\d{3})", "", text)
    if not re.fullmatch(r"-?\d+(?:\.\d+)?", text) or re.fullmatch(r"-?0\d+", text):  # 0791234567 is no number
        return None
    return float(text) if "." in text else int(text) if len(text) < 16 else None


def _day(value: str, month_first: bool) -> str | None:
    found = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[T ].*)?", value.strip())
    if found:
        y, m, d = map(int, found.groups())
    else:
        found = re.fullmatch(r"(\d{1,2})([./-])(\d{1,2})\2(\d{4}|\d{2})(?:[T ].*)?", value.strip())
        if not found:
            return None
        a, b, y = int(found[1]), int(found[3]), int(found[4])
        y, (d, m) = y + 2000 if y < 100 else y, (b, a) if month_first else (a, b)
    try:
        return date(y, m, d).isoformat()
    except ValueError:
        return None


def _typed(values: list[str]) -> tuple[list[Any], str, int]:
    """One column as numbers, days or words, and how many values did not fit."""
    full = [v for v in values if v.strip()]
    if not full:
        return [None] * len(values), "empty", 0
    comma = any(re.search(r"\d,\d{1,2}\D*$|\d,\d{4,}\D*$", v) for v in full) and not any(re.search(r"\d\.\d{1,2}\D*$", v) and "," not in v for v in full)
    numbers = [_number(v, comma) if v.strip() else None for v in values]
    fits = sum(n is not None for n in numbers)
    if fits >= 0.9 * len(full):  # a stray word stays visible as a word
        return [n if n is not None else v.strip() or None for n, v in zip(numbers, values)], "number", len(full) - fits
    slashed = [re.match(r"(\d{1,2})/(\d{1,2})/", v.strip()) for v in full]
    month_first = any(m and int(m[2]) > 12 for m in slashed) and not any(m and int(m[1]) > 12 for m in slashed)
    days = [_day(v, month_first) if v.strip() else None for v in values]
    fits = sum(d is not None for d in days)
    if fits >= 0.9 * len(full):
        return [d if d is not None else v.strip() or None for d, v in zip(days, values)], "day as YYYY-MM-DD", len(full) - fits
    spelled: dict[str, Counter[str]] = {}  # "Basel", "basel " and "BASEL" are one place: the usual spelling counts
    for v in full:
        spelled.setdefault(" ".join(v.split()).casefold(), Counter())[" ".join(v.split())] += 1
    usual = {key: found.most_common(1)[0][0] for key, found in spelled.items()}
    return [usual[" ".join(v.split()).casefold()] if v.strip() else None for v in values], "text", 0


def _grids(path: Path) -> list[tuple[str, list[list[str]]]]:
    if path.suffix.lower() in (".csv", ".tsv"):
        from core.filetext import _decoded
        text = _decoded(path.read_bytes()[:80_000_000])
        try:
            kind: Any = csv.Sniffer().sniff(text[:8000], ",;\t|")
        except csv.Error:
            kind = csv.excel
        return [(path.stem, [row for row in csv.reader(io.StringIO(text), kind) if any(v.strip() for v in row)][:MOST_ROWS])]
    from core.build.office import _place, read_xlsx
    out = []
    for name, cells in read_xlsx(path).items():
        rows: dict[int, dict[int, str]] = {}
        for ref, value in cells.items():
            r, c = _place(ref)
            rows.setdefault(r, {})[c] = "" if value is None else str(value)
        if rows:
            wide = max(max(row) for row in rows.values())
            low = min(min(row) for row in rows.values())
            out.append((name, [[rows[r].get(c, "") for c in range(low, wide + 1)] for r in sorted(rows)][:MOST_ROWS]))
    return out


def load(paths: Sequence[Path]) -> tuple[sqlite3.Connection, str]:
    """The tables of all files, and what Muse must know about them."""
    base = sqlite3.connect(":memory:")
    told: list[str] = []
    names: set[str] = set()
    for path in paths:
        if path.suffix.lower() not in TABLES:
            raise NoSum(f"{path.name} is no table")
        for title, grid in _grids(path):
            wide = max((len(row) for row in grid), default=0)
            head = next((i for i, row in enumerate(grid[:15]) if sum(bool(v.strip()) for v in row) >= max(1, 0.6 * wide)), None)
            if head is None or len(grid) < head + 2:
                continue
            columns: list[str] = []
            for i, value in enumerate((*grid[head], *[""] * wide)[:wide]):
                name = re.sub(r'["\[\]`\n]', " ", value).strip() or f"column {i + 1}"
                while name.lower() in (c.lower() for c in columns):
                    name += " 2"
                columns.append(name)
            body = [(*row, *[""] * wide)[:wide] for row in grid[head + 1:]]
            typed = [_typed([row[c] for row in body]) for c in range(wide)]
            table = re.sub(r"\W+", "_", f"{path.stem}_{title}" if title != path.stem else title).strip("_") or "t"
            while table.lower() in names:
                table += "_2"
            names.add(table.lower())
            base.execute(f'CREATE TABLE "{table}" ({", ".join(f"""\"{c}\"""" for c in columns)})')
            base.executemany(f'INSERT INTO "{table}" VALUES ({", ".join("?" * wide)})', zip(*[t[0] for t in typed]))
            lines = [f'TABLE "{table}" from {path.name}, {len(body)} rows. Columns:']
            for name, (values, kind, odd) in zip(columns, typed):
                kinds = Counter(v for v in values if v is not None)
                sample = ", ".join(repr(v) for v, _ in kinds.most_common(12 if len(kinds) <= 12 else 4))
                empty = sum(v is None for v in values)
                lines.append(f'- "{name}": {kind}, {len(kinds)} different, {"all" if len(kinds) <= 12 else "such as"} {sample[:260]}' + (f", {empty} empty" if empty else "") + (f", {odd} odd values" if odd else ""))
            told.append("\n".join(lines))
    if not told:
        raise NoSum("there is no table in it")
    base.commit()
    return base, "\n\n".join(told)


# --- The question ----------------------------------------------------------------------------------------
_ASK = """You answer a request about tables by writing SQLite queries. Code runs them; you never calculate yourself.
Give for every sheet of the result two parts and nothing else:
SHEET: a short name
one SELECT statement, ending with ;
Usually one sheet is right. Name every result column in plain words with AS "..." in the language of the request. Round money to 2 decimals. Days are text as YYYY-MM-DD, so use substr("Date", 1, 7) for the month. Order the rows as a person would want them. Text is cleaned already: one spelling per name, so group and show it as it is; compare names from the request with lower(). If the request asks for a value per this AND that, give one row per pair unless a grid is asked for. No totals row unless it is asked for. If the request cannot be answered from these columns, write only: NOT POSSIBLE and why.
{way}"""
_WAYS = ("", "Work it out in another way than the most obvious one, for example with a WITH part that prepares the rows first, but the result must be exactly what was asked.",
         "Read the request once more word by word before you write, and mind duplicates, empty values and upper or lower case.")


def _guard(action: int, one: str | None, two: str | None, *_: Any) -> int:
    fine = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}
    return sqlite3.SQLITE_OK if action in fine and (two or "").lower() not in ("load_extension", "readfile", "writefile") else sqlite3.SQLITE_DENY


def _run(base: sqlite3.Connection, text: str, stop: Callable[[], bool]) -> list[Sheet]:
    text = re.sub(r"```\w*", "", text)
    parts = re.findall(r"(?is)SHEET:\s*([^\n]{1,60})\n(.*?)(?=\n\s*SHEET:|\Z)", text) or [("Result", text)]
    out, end = [], time.monotonic() + _SECONDS
    base.set_authorizer(_guard)
    base.set_progress_handler(lambda: int(stop() or time.monotonic() > end), 20_000)
    try:
        for name, query in parts[:8]:
            found = base.execute(query.strip().rstrip(";"))
            rows = found.fetchmany(100_000)
            out.append(Sheet(name.strip(" *#"), [c[0] for c in found.description or []], rows))
    finally:
        base.set_authorizer(None)
        base.set_progress_handler(None, 0)
    if not any(sheet.rows for sheet in out):
        raise NoSum("the query gives no rows")
    return out


def _figures(sheets: Sequence[Sheet]) -> Counter[Any]:
    return Counter(round(float(v), 2) if isinstance(v, (int, float)) else str(v).strip().lower() for sheet in sheets for row in sheet.rows for v in row if v is not None)


def _numbers(sheet: Sheet) -> Counter[Any]:
    return Counter({k: n for k, n in _figures([sheet]).items() if isinstance(k, float)})


def confirmed(one: Sequence[Sheet], other: Sequence[Sheet]) -> list[Sheet]:
    """What of one answer also stands in the other. Order, names and extra helper columns do not matter; the first,
    the main sheet, must be there as a whole."""
    out: list[Sheet] = []
    every = Counter(k for sheet in other for k in _numbers(sheet).elements())
    for number, sheet in enumerate(one):
        mine = _numbers(sheet)
        twin = any(len(sheet.rows) == len(o.rows) and (_numbers(o) == mine or bool(mine) and bool(_numbers(o)) and (mine <= _numbers(o) or _numbers(o) <= mine)) and (mine or _figures([o]) == _figures([sheet])) for o in other)
        if twin or number and mine and mine <= every:  # totals may be arranged in another way
            out.append(sheet)
        elif number == 0:
            return []
    return out


def work_out(vlm: VLMClient, task: str, paths: Sequence[Path], stop: Callable[[], bool]) -> Worked:
    base, about = load(paths)
    try:
        good: list[list[Sheet]] = []
        trouble = ""
        for way in _WAYS:
            user = f"{about}\n\nREQUEST: {task}"
            for _ in range(2):
                text = vlm.compose(_ASK.format(way=way), user, stop) or ""
                if stop():
                    raise NoSum("stopped")
                impossible = re.match(r"(?i)\W*NOT POSSIBLE\W*(.*)", text.strip())
                if impossible:
                    raise NoSum(impossible[1][:200] or "it cannot be answered from these columns")
                try:
                    good.append(_run(base, text, stop))
                    break
                except (sqlite3.Error, sqlite3.Warning, NoSum) as error:
                    trouble = str(error)
                    user += f"\n\nYour query:\n{text[:1500]}\nIt did not work: {trouble}. Give the corrected one."
            for i, one in enumerate(good):
                for other in good[i + 1:]:
                    agreed = confirmed(one, other)
                    if agreed:
                        return Worked(agreed, True)
        print(f"[douglas] the ways differ: {[[(len(s.rows), len(s.columns)) for s in one] for one in good]}", flush=True)
        if not good:
            raise NoSum(trouble or "no query worked")
        return Worked(good[0], False, ["two ways to calculate it gave different figures" if len(good) > 1 else "I could calculate it in one way only"])
    finally:
        base.close()


# --- The file ------------------------------------------------------------------------------------------------
def save(worked: Worked, path: Path, vlm: VLMClient | None = None, purpose: str = "", stop: Callable[[], bool] = lambda: False, say: Callable[[str], None] = lambda text: None, look: Callable[[str], Any] | None = None) -> None:
    """With Muse, each table gets the look that suits it."""
    if path.suffix.lower() == ".csv":
        with path.open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file)
            for sheet in worked.sheets[:1]:
                writer.writerow(sheet.columns)
                writer.writerows([[f"'{v}" if isinstance(v, str) and v[:1] in "=+-@" else v for v in row] for row in sheet.rows])
        return
    from core import design
    if vlm is not None and len(worked.sheets) <= 4 and design.save_tables(vlm, path, [design.Sheet(s.name, s.columns, [["" if v is None else v for v in row] for row in s.rows], [["" if v is None else v for v in row] for row in s.rows])
                                                          for s in worked.sheets], purpose, stop, say, look):
        return
    from core.build.office import _letters, write_xlsx
    book: dict[str, dict[str, Any]] = {}
    formats: dict[str, dict[str, str]] = {}
    for sheet in worked.sheets:
        name = re.sub(r"[\\/?*\[\]:']", " ", sheet.name).strip()[:28] or "Result"
        while name in book:
            name += " 2"
        cells: dict[str, Any] = {f"{_letters(c)}1": str(title) for c, title in enumerate(sheet.columns, 1)}
        for r, row in enumerate(sheet.rows, 2):
            cells |= {f"{_letters(c)}{r}": f"'{v}" if isinstance(v, str) and v[:1] in "=+@" else v for c, v in enumerate(row, 1) if v is not None}
        book[name] = cells
        for c in range(len(sheet.columns)):
            numbers = [row[c] for row in sheet.rows if isinstance(row[c], (int, float))]
            if any(isinstance(v, float) and not v.is_integer() for v in numbers):
                formats.setdefault(name, {})[_letters(c + 1)] = "#,##0.00"
            elif any(abs(v) >= 10_000 for v in numbers):
                formats.setdefault(name, {})[_letters(c + 1)] = "#,##0"
    write_xlsx(path, book, formats or None, keep=False)


def in_words(worked: Worked, most: int = 14) -> str:
    """The first rows, so that Muse can say what came out."""
    return "\n".join(f"{sheet.name}: {len(sheet.rows)} rows. {' | '.join(map(str, sheet.columns))}\n" + "\n".join(" | ".join("" if v is None else str(v) for v in row) for row in sheet.rows[:most]) for sheet in worked.sheets)
