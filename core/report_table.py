"""Turns research into a finished workbook: what stands out first, then the table, then sources.

Every number in it is counted by code or by Excel itself, never by the model.
"""

import re
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

from core.research import Findings, Item
from core.sheets import Column, Count, Table, Workbook, write_workbook

_FIT = {"high": "Good match", "medium": "Related"}


def build(found: Findings) -> Workbook:
    order, items = found.order, found.items
    wishes = [w for w in order.columns  # a column that is nearly empty only looks unfinished
              if sum(i.values.get(w.name) not in (None, "") for i in items) >= max(1, len(items) * 0.25)]
    columns = ([Column(w.name, w.kind) for w in wishes]
               + [Column("Match"), Column("Why"), Column("Link", "link"), Column("Source")])
    main = Table("Results", columns, [_row(item, wishes) for item in items])
    dates = [w for w in wishes if w.kind == "date"]
    good = sum(item.fit == "high" for item in items)
    figures: list[tuple[str, str, Any]] = [
        ("Found", f"ROWS(Data1[{_quoted(wishes[0].name)}])", len(items)),
        ("Good match", 'COUNTIF(Data1[Match],"Good match")', good)]
    if len(wishes) > 1:
        offering = {str(i.values.get(wishes[1].name) or "").lower() for i in items} - {""}
        figures.append((f"Different: {wishes[1].name}"[:28], f"{len(offering)}", len(offering)))
    published = next((w for w in dates if re.search(r"(?i)publish|post|date|listed|online", w.name)
                      and not re.search(r"(?i)deadline|until|end|valid", w.name)), None)
    newest = max((i.values[published.name] for i in items if i.values.get(published.name)),
                 default=None) if published else None
    if newest:
        figures.append(("Newest", f'TEXT(MAX(Data1[{_quoted(published.name)}]),"d mmm yyyy")',
                        f"{newest.day} {newest:%b %Y}"))
    figures.append(("Sites read", f"{len(found.sites)}", len(found.sites)))
    counts: list[Count] = []
    findings = _summary(found, good)
    for wish in wishes[1:]:
        values = _tally(items, wish.name, wish.several_values)
        lengths = [len(name) for name, _ in values]
        if (wish.kind != "text" or len(values) < 2 or values[0][1] < 2 or len(counts) >= 3
                or sum(lengths) / len(lengths) > 32):  # sentences make no chart
            continue
        if wish.several_values:
            values = [v for v in values if v[1] > 1] or values
        counts.append(Count(f"{'Most frequent' if wish.several_values else 'By'} "
                            f"{wish.name.lower()}", wish.name, values[:8], wish.several_values))
        top = ", ".join(f"{name} ({n})" for name, n in values[:4] if n > 1)
        findings.append(f"{wish.name}, most often: {top}.")
    today = date.today()
    others = Table("Left out", [Column(order.item.capitalize()), Column("Why it was left out"),
                                Column("Link", "link")],
                   [(_title(item, order.columns[0].name), item.reason, item.url)
                    for item in found.others])
    notes = [f"Read on {today.day} {today:%B %Y} in {found.seconds:.0f} seconds: " + ", ".join(
        f"{site} ({pages} pages)" for site, pages in sorted(found.sites.items(), key=lambda s: -s[1]))]
    if found.refused:
        notes.append("Not read, because the site does not allow it: " + ", ".join(found.refused))
    notes += [f"Wanted: {order.fits_if}",
              "Names, companies, places and dates are copied from the pages' own data. \"Match\" and "
              "\"Why\" are a judgement by a local AI model, so check the ones that matter to you.",
              "Sites do not list everything, and offers can close at any time."]
    return Workbook(order.title, f"{len(items)} current results, {today.day} {today:%B %Y}", main,
                    figures, counts, findings, [others] if found.others else [], notes)


def _quoted(name: str) -> str:
    return re.sub(r"([\[\]#'])", r"'\1", " ".join(name.split()))


def _row(item: Item, wishes: list[Any]) -> list[Any]:
    site = re.sub(r"^https?://(?:www\.)?|/.*", "", item.url)
    return [item.values.get(w.name) for w in wishes] + [_FIT[item.fit], item.reason, item.url, site]


def _title(item: Item, column: str) -> str:
    return str(item.values.get(column) or item.facts.get("title") or item.facts.get("name")
               or item.url)[:150]


def _tally(items: list[Item], column: str, several: bool) -> list[tuple[str, int]]:
    seen: Counter[str] = Counter()
    spelled: dict[str, str] = {}
    for item in items:
        value = str(item.values.get(column) or "")
        for part in {p.strip() for p in (value.split(",") if several else [value])} - {""}:
            spelled.setdefault(part.lower(), part)
            seen[part.lower()] += 1
    if several:  # as Excel counts them: every cell that contains the word
        cells = [str(item.values.get(column) or "").lower() for item in items]
        seen = Counter({word: sum(word in cell for cell in cells) for word in seen})
    return [(spelled[word][:60], n) for word, n in seen.most_common(30)]


def _summary(found: Findings, good: int) -> list[str]:
    total = len(found.items)
    lines = [f"{good} of {total} results are exactly what you asked for, {total - good} are related."]
    if found.others:
        lines.append(f"{len(found.others)} more were checked and left out. They are listed with the "
                     "reason on the last sheet.")
    return lines


def sheets(found: Findings) -> list[Any]:
    """The same as plain tables, for a design of their own."""
    from core.design import Sheet
    book = build(found)

    def table(name: str, t: Table) -> Sheet:
        rows = [["" if v is None else v.isoformat() if isinstance(v, date) else v for v in row] for row in t.rows]
        return Sheet(name, [c.name for c in t.columns], rows, rows)
    glance = [*[[name, value] for name, _, value in book.figures], *[[f"{count.title}: {name}", n] for count in book.counts for name, n in count.values]]
    out = [table("Results", book.main)]
    if glance:
        out.append(Sheet("At a glance", ["What", "Value"], glance, glance))
    out += [table(t.name, t) for t in book.more if t.rows]
    notes = [[line] for line in [*book.findings, *book.notes]]
    return [*out, Sheet("About this", ["Sources and notes"], notes, notes)]


def save(found: Findings, folder: Path) -> Path:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", found.order.title).strip()[:70] or "Research"
    return write_workbook(build(found), folder / f"{name}.xlsx")
