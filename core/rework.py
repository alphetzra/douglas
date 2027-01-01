"""Changes a workbook without touching what was not meant: Muse names the changes line by line, code carries them out.

Every row that is not named stays exactly as it stands, also what the user has filled in since. Formulas follow when
rows or columns move, and everything is worked out once before the file is written.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.build.office import _letters, read_xlsx

MOST = 1500  # rows of a workbook that is changed this way
SHOWN = 130  # rows of a sheet that Muse sees; the others stay and can be reached by column

HOW = """You change a workbook. You get its sheets, each row with its number. Answer only with the changes, one per line, and nothing else. What you do not name stays exactly as it is.
SHEET Name: the following lines are about this sheet.
7: a | b | c   row 7 gets these values, for all columns in their order
7+: a | b | c   a new row behind row 7
+: a | b | c   a new row at the end
7: -   row 7 falls away
COLUMN New name: =B{r}*0.1   a new column at the right, the same formula in every row, {r} is the number of the row
COLUMN New name:   a new empty column at the right, to be filled in by the lines "7: ..." that follow or by the user
COLUMN Old name > New name   another name for a column
COLUMN Name: -   a column falls away
COLUMN Name: =B{r}*0.1   an existing column gets this formula in every row
TOTALS: Amount | Tax   the columns that are summed up below; "TOTALS: -" for none
NEW SHEET Name   then COLUMNS: a | b | c and the rows as plain lines a | b | c, and TOTALS: if wanted. Name is one word
DELETE SHEET Name
TITLE: new title    NOTE: new line under the title
Figures are plain numbers without currency, dates YYYY-MM-DD. NEVER calculate yourself. Inside a sheet a sum goes over its rows, such as =SUM(B2:B9), never over a whole column. Whatever follows from other cells is a formula. Another sheet is reached only by whole columns and never by single rows, such as =SUMIFS(Entries!D:D,Entries!B:B,A{r}).
If a new name or category is added, add it in every sheet where the others of its kind stand, with the same formulas as its neighbours. Do exactly what is asked and nothing else."""

_CELL = re.compile(r'("[^"]*")|(?<![A-Za-z0-9_!])(\$?)([A-Z]{1,3})(\$?)(\d{1,7}|\{r\})(?![\w(!])')
_WHOLE = re.compile(r"(?<![\w!])(\$?)([A-Z]{1,3}):(\$?)([A-Z]{1,3})(?![\w(])")


@dataclass
class Page:
    name: str
    title: str
    note: str
    columns: list[str]
    rows: list[list[Any]]  # formulas with {r}; the first row counts as row 2
    totals: list[str] = field(default_factory=list)


def _number(letters: str) -> int:
    n = 0
    for c in letters:
        n = n * 26 + ord(c) - 64
    return n


def read_pages(path: Path) -> list[Page]:
    """The tables of a workbook as they are now, whoever filled them in."""
    pages = []
    for name, cells in read_xlsx(path, formulas=True).items():
        grid: dict[int, dict[int, Any]] = {}
        for ref, value in cells.items():
            m = re.fullmatch(r"([A-Z]+)(\d+)", ref)
            if m and value not in ("", None):
                grid.setdefault(int(m[2]), {})[_number(m[1])] = value
        if not grid:
            continue
        wide = max(len(row) for row in grid.values())
        head = next((r for r in sorted(grid)[:20] if len(grid[r]) >= max(1, 0.6 * wide) and all(isinstance(v, str) and not v.startswith("=") for v in grid[r].values())), None)
        if head is None:
            continue
        above = [str(grid[r][min(grid[r])]) for r in sorted(grid) if r < head]
        last_column = max(grid[head])
        columns = [str(grid[head].get(c, f"Column {c}")) for c in range(1, last_column + 1)]
        end = max(grid)
        rows: list[list[Any]] = []
        totals: list[str] = []
        for r in range(head + 1, end + 1):
            row = [grid.get(r, {}).get(c, "") for c in range(1, last_column + 1)]
            sums = [columns[c] for c, v in enumerate(row) if isinstance(v, str) and re.fullmatch(rf"=SUM\({_letters(c + 1)}{head + 1}:{_letters(c + 1)}{r - 1}\)", v.replace("$", ""))]
            if r == end and sums and all(v == "" or str(v).startswith("=") or str(v).strip().lower() == "total" for v in row):
                totals = sums
                break
            rows.append([_plain(v, r, head) for v in row])
        while rows and all(v == "" or isinstance(v, str) and v.startswith("=") for v in rows[-1]) and not any("!" in str(v) for v in rows[-1]):
            rows.pop()  # empty lines for going on, with formulas that wait
        pages.append(Page(name, above[0] if above else "", above[1] if len(above) > 1 else "", columns, rows, totals))
    return pages


def _plain(value: Any, row: int, head: int) -> Any:
    """=B8*C8 in row 8 becomes =B{r}*C{r}; other rows are counted from the header."""
    if not isinstance(value, str) or not value.startswith("="):
        return value
    text = _CELL.sub(lambda m: m[0] if m[1] else f"{m[2]}{m[3]}{m[4]}" + ("{r}" if int(m[5]) == row else str(int(m[5]) - head + 1)), value)
    waiting = re.fullmatch(r'=IF\((?:[A-Z]+\{r\}&?)+="","",(.+)\)', text)
    return f"={waiting[1]}" if waiting else text


def in_lines(pages: list[Page]) -> str:
    out = []
    for page in pages:
        out.append(f"SHEET {page.name}" + (f"\nTITLE: {page.title}" if page.title else "") + (f"\nNOTE: {page.note}" if page.note else "") + "\nCOLUMNS: " + " | ".join(f"{_letters(c)} {name}" for c, name in enumerate(page.columns, 1)))
        shown = list(enumerate(page.rows, 2))
        if len(shown) > SHOWN:
            shown = [*shown[:SHOWN // 2], (0, []), *shown[-SHOWN // 2:]]
        out += [f"{r}: " + " | ".join("" if v is None else str(v) for v in row) if r else f"... {len(page.rows) - SHOWN} more rows ..." for r, row in shown]
        if page.totals:
            out.append("TOTALS: " + " | ".join(page.totals))
        out.append("")
    return "\n".join(out)


def _value(text: str) -> Any:
    text = text.strip()
    if re.fullmatch(r"-?\d{1,15}(?:\.\d+)?", text):
        return float(text) if "." in text else int(text)
    return text[:400]


class CannotChange(ValueError):
    """What was wrong with the changes, in words for Muse."""


def changed(pages: list[Page], answer: str) -> list[Page]:
    """New pages with the named changes. The old ones stay as they were."""
    found = [Page(p.name, p.title, p.note, list(p.columns), [list(row) for row in p.rows], list(p.totals)) for p in pages]
    numbered = {p.name: [[r, row] for r, row in enumerate(p.rows, 2)] for p in found}  # old number or None, and its values
    here = found[0] if found else None
    fresh: set[str] = set()
    dropped: dict[str, list[int]] = {}
    did = 0

    def page_called(name: str) -> Page:
        bare = name.strip(" :\"'*").lower()
        page = next((p for p in found if p.name.lower() == bare), None)
        if page is None:
            raise CannotChange(f"there is no sheet {name.strip()}; the sheets are {', '.join(p.name for p in found)}")
        return page

    def column_of(page: Page, name: str) -> int:
        bare = re.sub(r"^[A-Z] (?=\S)", "", name.strip()) if name.strip() not in page.columns else name.strip()
        return next((i for i, c in enumerate(page.columns) if c.lower() in (name.strip().lower(), bare.lower())), -1)

    def cells_of(page: Page, text: str) -> list[Any]:
        values = [_value(v) for v in text.strip().strip("|").split("|")] if text.strip() else []
        if len(values) > len(page.columns):
            raise CannotChange(f'"{text.strip()[:80]}" has {len(values)} values, and {page.name} has {len(page.columns)} columns')
        return values + [""] * (len(page.columns) - len(values))
    for raw in answer.replace("```", "").splitlines():
        line = raw.strip()
        if not line or re.fullmatch(r"[-=| ]+", line):
            continue
        if m := re.match(r"(?i)NEW SHEET:? (.+)", line):
            name = re.sub(r"\W+", "_", m[1].strip(" :\"'*")).strip("_")[:28] or "Sheet"
            if any(p.name.lower() == name.lower() for p in found):
                raise CannotChange(f"there is already a sheet {name}")
            here = Page(name, "", "", [], [])
            found.append(here)
            numbered[name] = []
            fresh.add(name)
        elif m := re.match(r"(?i)DELETE SHEET:? (.+)", line):
            page = page_called(m[1])
            found.remove(page)
            here = found[0] if found else None
        elif m := re.match(r"(?i)SHEET:? (.+)", line):
            here = page_called(m[1])
            continue
        elif here is None:
            raise CannotChange("no sheet was named")
        elif m := re.match(r"(?i)(TITLE|NOTE): ?(.*)", line):
            if m[1].upper() == "TITLE":
                here.title = m[2].strip()[:70]
            else:
                here.note = m[2].strip()[:100]
        elif m := re.match(r"(?i)TOTALS?: ?(.*)", line):
            named = [column_of(here, c) for c in m[1].split("|")] if m[1].strip(" -") else []
            here.totals = [here.columns[i] for i in named if i >= 0]
        elif here.name in fresh and (m := re.match(r"(?i)COLUMNS: ?(.+)", line)):
            here.columns = [re.sub(r"^[A-Z] (?=\S)", "", c.strip())[:60] for c in m[1].split("|") if c.strip()][:20]
        elif re.match(r"(?i)COLUMNS:", line):
            continue  # it only repeats them
        elif (m := re.match(r"(?i)COLUMN:? (.+?) ?> ?(.+)$", line)) and "=" not in line:
            at = column_of(here, m[1])
            if at < 0:
                raise CannotChange(f"{here.name} has no column {m[1]}")
            old, here.columns[at] = here.columns[at], m[2].strip()[:60]
            here.totals = [here.columns[at] if t == old else t for t in here.totals]
        elif m := re.match(r"(?i)COLUMN:? (.+?): ?(.*)$", line):
            at, what = column_of(here, m[1]), m[2].strip()
            if what == "-":
                if at < 0:
                    raise CannotChange(f"{here.name} has no column {m[1]}")
                here.totals = [t for t in here.totals if t != here.columns[at]]
                del here.columns[at]
                for _, row in numbered[here.name]:
                    del row[at]
                dropped.setdefault(here.name, []).append(at + 1)
                _without_column(found, numbered, here.name, at + 1)
            else:
                if at < 0:
                    here.columns.append(re.sub(r"^[A-Z] (?=\S)", "", m[1].strip())[:60])
                    at = len(here.columns) - 1
                    for _, row in numbered[here.name]:
                        row.append("")
                if what:
                    for _, row in numbered[here.name]:
                        row[at] = _value(what)
        elif m := re.match(r"(\d+)(\+?): ?(.*)$", line):
            rows, number = numbered[here.name], int(m[1])
            at = next((i for i, (r, _) in enumerate(rows) if r == number), -1)
            if at < 0 and not (number == 1 and m[2]):
                raise CannotChange(f"{here.name} has no row {number}, its rows are 2 to {max((r for r, _ in rows if r), default=1)}. The line with the sums is no row: it is made by TOTALS:")
            if m[2]:
                while at + 1 < len(rows) and rows[at + 1][0] is None:  # several behind the same row stay in their order
                    at += 1
                rows.insert(at + 1, [None, cells_of(here, m[3])])
            elif m[3].strip() == "-":
                del rows[at]
            else:
                rows[at][1] = cells_of(here, m[3])
        elif m := re.match(r"\+: ?(.*)$", line):
            numbered[here.name].append([None, cells_of(here, m[1])])
        elif here.name in fresh and "|" in line:
            if not here.columns:
                raise CannotChange(f"the new sheet {here.name} needs a line COLUMNS: first")
            numbered[here.name].append([None, cells_of(here, line)])
        else:
            continue  # a remark
        did += 1
    if not did:
        raise CannotChange("there was no line with a change")
    for page in found:
        rows = numbered[page.name]
        if any(old is None and re.fullmatch(r"(?i)\W*(?:grand |sub)?(?:total|sum|summe|gesamt|totale)s?\W*", str(row[0])) for old, row in rows if row) and not any(str(row[0]).strip().lower() == "total" for row in next((p.rows for p in pages if p.name == page.name), []) if row):
            raise CannotChange(f"{page.name}: sums below a table are never a row of their own, they would be counted twice. Name the columns in a line TOTALS: instead")
        if not page.columns:
            raise CannotChange(f"the sheet {page.name} has no columns")
        moves = {old: new for new, (old, _) in enumerate(rows, 2) if old is not None}
        page.rows = [[_moved(v, moves, len(pages and rows)) for v in row] for _, row in rows]
    return found


def _moved(value: Any, moves: Mapping[int, int], count: int) -> Any:
    """Formulas that name other rows follow them."""
    if not isinstance(value, str) or not value.startswith("=") or all(a == b for a, b in moves.items()):
        return value

    def go(m: re.Match[str]) -> str:
        if m[1] or m[5] == "{r}":
            return m[0]
        row = int(m[5])
        if row not in moves:  # its row is gone: the nearest one that is left
            near = [new for old, new in moves.items() if old <= row]
            return f"{m[2]}{m[3]}{m[4]}{max(near) if near else 2}"
        return f"{m[2]}{m[3]}{m[4]}{moves[row]}"
    return _CELL.sub(go, value)


def _without_column(pages: list[Page], numbered: Mapping[str, list[list[Any]]], sheet: str, gone: int) -> None:
    """All formulas after a column has fallen away."""
    def letter(name: str) -> str:
        n = _number(name)
        if n == gone:
            raise CannotChange(f"a formula still needs the column that shall go ({sheet}, column {name}); change that formula first")
        return _letters(n - 1) if n > gone else name
    other = re.compile(rf"(\b{re.escape(sheet)}!\$?)([A-Z]{{1,3}})(:\$?)([A-Z]{{1,3}})\b")
    for page in pages:
        for _, row in numbered[page.name]:
            for c, v in enumerate(row):
                if not isinstance(v, str) or not v.startswith("="):
                    continue
                v = other.sub(lambda m: f"{m[1]}{letter(m[2])}{m[3]}{letter(m[4])}", v)
                if page.name == sheet:
                    v = _CELL.sub(lambda m: m[0] if m[1] else f"{m[2]}{letter(m[3])}{m[4]}{m[5]}", v)
                    v = _WHOLE.sub(lambda m: f"{m[1]}{letter(m[2])}:{m[3]}{letter(m[4])}", v)
                row[c] = v
