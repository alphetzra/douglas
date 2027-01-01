"""Reads the structure and the look back out of a finished Word or Excel file, so that it can be changed and stays itself.

Needed for files that do not carry their design inside: older ones, and those of the user.
"""

import re
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from core.build.office import _letters
from core.design import Kept
from core.rework import Page

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_C = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_HEADS = {"title": "# ", "heading1": "## ", "sideheading": "## ", "heading2": "### ", "heading3": "### "}


# --- Word: its words with their marks ----------------------------------------------------------
def marked_text(path: Path) -> str:
    """The text of a Word file with the marks of core/design.py. No word is changed."""
    with zipfile.ZipFile(path) as archive:
        root = ET.fromstring(archive.read("word/document.xml"))
        names = {}
        if "word/styles.xml" in archive.namelist():
            for style in ET.fromstring(archive.read("word/styles.xml")).iter(f"{_W}style"):
                name = style.find(f"{_W}name")
                names[style.get(f"{_W}styleId", "")] = re.sub(r"\W", "", name.get(f"{_W}val", "")).lower() if name is not None else ""
    body = root.find(f"{_W}body")
    lines = list(_parts(body, names)) if body is not None else []
    out: list[str] = []
    for kind, text in lines:  # a list and a table stay together, everything else stands apart
        if out and not (kind and kind == last):
            out.append("")
        out.append(text)
        last = kind  # noqa: F841 - used in the next turn
    return "\n".join(out).strip()


def _parts(parent: ET.Element, names: dict[str, str]) -> Iterator[tuple[str, str]]:
    for child in parent:
        if child.tag == f"{_W}p":
            line = _paragraph(child, names)
            if line is not None:
                yield line
        elif child.tag == f"{_W}tbl":
            rows = [[cell for cell in row if cell.tag == f"{_W}tc"] for row in child if row.tag == f"{_W}tr"]
            simple = all(cell.find(f"{_W}tbl") is None and sum(bool(_words(p)) for p in cell.iter(f"{_W}p")) <= 1 for row in rows for cell in row)
            if simple and rows and max(map(len, rows)) > 1:
                facts = names.get(_style(rows[0][0].find(f"{_W}p"))) == "factname"
                for row in rows:
                    cells = [" ".join(filter(None, (_words(p) for p in cell.iter(f"{_W}p")))).replace("|", "/") for cell in row]
                    yield ("facts", f"@fact {cells[0]}: {' '.join(cells[1:])}") if facts else ("table", f"| {' | '.join(cells)} |")
            else:  # a table that only arranges things
                def first(cell: ET.Element) -> tuple[bool, int]:
                    """The main part before a side column, wherever they stand on the page."""
                    size = cell.find(f"{_W}tcPr/{_W}tcW")
                    return not any(names.get(_style(p)) == "title" for p in cell.iter(f"{_W}p")), -int(size.get(f"{_W}w", "0")) if size is not None else 0
                for row in rows:
                    for cell in sorted(row, key=first):
                        if simple and len(rows) == 1 and (text := " ".join(filter(None, (_words(p) for p in cell.iter(f"{_W}p"))))):
                            yield "", f"> {text}"
                        else:
                            yield from _parts(cell, names)


def _style(paragraph: ET.Element | None) -> str:
    found = paragraph.find(f"{_W}pPr/{_W}pStyle") if paragraph is not None else None
    return found.get(f"{_W}val", "") if found is not None else ""


def _words(paragraph: ET.Element) -> str:
    """The words, with ** and * where single ones stand out."""
    out = []
    runs = [(run, "".join(e.text or "" if e.tag == f"{_W}t" else "\n" if e.tag == f"{_W}br" and e.get(f"{_W}type") is None else " " if e.tag == f"{_W}tab" else "" for e in run)) for run in paragraph.iter(f"{_W}r")]
    runs = [(run, text) for run, text in runs if text]

    def has(run: ET.Element, name: str) -> bool:
        found = run.find(f"{_W}rPr/{_W}{name}")
        return found is not None and found.get(f"{_W}val", "1") not in ("0", "false", "none")
    all_bold, all_slanted = (bool(runs) and all(has(run, name) for run, _ in runs) for name in ("b", "i"))
    for run, text in runs:
        sign = "**" if has(run, "b") and not (all_bold and len(runs) > 1) else "*" if has(run, "i") and not (all_slanted and len(runs) > 1) else ""
        inner = text.strip()
        out.append(f"{text[:len(text) - len(text.lstrip())]}{sign}{inner}{sign}{text[len(text.rstrip()):]}" if sign and inner else text)
    return "".join(out).replace("****", "").strip()


def _paragraph(p: ET.Element, names: dict[str, str]) -> tuple[str, str] | None:
    text, style = _words(p), names.get(_style(p), "")
    if not text:
        shape = p.find(f"{_W}pPr/{_W}pBdr")
        spaced = p.find(f"{_W}pPr/{_W}spacing")
        return ("", "---") if shape is not None and not (spaced is not None and int(spaced.get(f"{_W}before") or 0) >= 400) else None
    if style in _HEADS:
        return "", _HEADS[style] + text.replace("**", "").replace("\n", " ")
    number = p.find(f"{_W}pPr/{_W}numPr/{_W}numId")
    place = p.find(f"{_W}pPr/{_W}jc")
    if number is not None:
        which = number.get(f"{_W}val")
        return ("ticks", f"- [ ] {text}") if which == "2" else ("points", f"- {text}") if which == "1" or "bullet" in style else ("steps", f"1. {text}")
    if m := re.match(r"[•☐▪–]\s*(.+)", text, re.S):
        return ("ticks", f"- [ ] {m[1]}") if text[0] == "☐" else ("points", f"- {m[1]}")
    if style == "signature":
        return "", f"@sign {text}"
    if style == "small":
        return "", f"@small {text}"
    if place is not None and place.get(f"{_W}val") in ("right", "end"):
        return "", "\n".join(f"@right {line}" for line in text.split("\n"))
    return "", text


# --- Excel: its look as a stylesheet, and what each column is like ---------------------------------
def book_design(path: Path, pages: list[Page]) -> Kept | None:
    """What a workbook looks like, in the words of a design."""
    try:
        with zipfile.ZipFile(path) as archive:
            files = {name: archive.read(name) for name in archive.namelist() if name.endswith((".xml", ".rels"))}
        return _book(files, pages)
    except (OSError, KeyError, ValueError, IndexError, SyntaxError, zipfile.BadZipFile):
        return None


def _rgb(found: ET.Element | None) -> str:
    value = found.get("rgb", "") if found is not None else ""
    return f"#{value[-6:].lower()}" if re.fullmatch(r"[0-9A-Fa-f]{6,8}", value) else ""


def _book(files: dict[str, bytes], pages: list[Page]) -> Kept | None:
    styles = ET.fromstring(files["xl/styles.xml"])
    fonts, fills, borders = (styles.findall(f"{_S}{name}/*") for name in ("fonts", "fills", "borders"))
    formats = {f.get("numFmtId"): f.get("formatCode", "") for f in styles.iter(f"{_S}numFmt")}
    usual = {"9": "0%", "10": "0.00%", "2": "0.00", "3": "#,##0", "4": "#,##0.00", "14": "dd/mm/yyyy"}
    looks = styles.findall(f"{_S}cellXfs/*")

    def css(number: int, height: float = 0) -> str:
        xf = looks[number]
        font = fonts[int(xf.get("fontId", 0))]

        def of(tag: str, name: str = "val") -> str:
            found = font.find(f"{_S}{tag}")
            return found.get(name, "1") if found is not None else ""
        rules = [f"font-family: {of('name')}", f"font-size: {of('sz') or 11}pt", f"font-weight: {'bold' if of('b') not in ('', '0') else 'normal'}", f"font-style: {'italic' if of('i') not in ('', '0') else 'normal'}"]
        if ink := _rgb(font.find(f"{_S}color")):
            rules.append(f"color: {ink}")
        pattern = fills[int(xf.get("fillId", 0))].find(f"{_S}patternFill")
        if pattern is not None and pattern.get("patternType") == "solid" and (ground := _rgb(pattern.find(f"{_S}fgColor"))):
            rules.append(f"background: {ground}")
        for side in ("left", "right", "top", "bottom"):
            edge = borders[int(xf.get("borderId", 0))].find(f"{_S}{side}")
            if edge is not None and edge.get("style"):
                thick = {"hair": 0.25, "thin": 0.75, "medium": 1.5, "thick": 2.5}.get(edge.get("style", ""), 0.75)
                rules.append(f"border-{side}: {thick}pt solid {_rgb(edge.find(f'{_S}color')) or '#888888'}")
        if height:
            rules.append(f"height: {height:g}pt")
        return "; ".join(rules)
    links = {r.get("Id"): r.get("Target", "").lstrip("/") for r in ET.fromstring(files["xl/_rels/workbook.xml.rels"])}
    sheets = {s.get("name"): links[s.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")] for s in ET.fromstring(files["xl/workbook.xml"]).iter(f"{_S}sheet")}
    plans, style = [], ""
    for page in pages:
        target = sheets[page.name] if sheets[page.name].startswith("xl/") else f"xl/{sheets[page.name]}"
        root = ET.fromstring(files[target])
        cells = {c.get("r", ""): int(c.get("s", 0)) for c in root.iter(f"{_S}c")}
        heights = {int(r.get("r", 0)): float(r.get("ht", 0)) for r in root.iter(f"{_S}row")}
        head = next((r for r in range(1, 21) if all(_shown(root, files, f"{_letters(c)}{r}") == name for c, name in enumerate(page.columns[:3], 1))), 1)
        first, count = head + 1, len(page.rows)
        if not style:
            parts = {"title": "A1" if page.title and head > 1 else "", "note": "A2" if page.note and head > 2 else "", "head": f"B{head}" if len(page.columns) > 1 else f"A{head}", "cell": f"B{first}" if len(page.columns) > 1 else f"A{first}",
                     "other": f"B{first + 1}" if count > 1 else "", "key": f"A{first}" if len(page.columns) > 1 else "", "total": f"A{max((int(re.sub(r'[A-Z]+', '', ref)) for ref in cells), default=0)}" if page.totals else ""}
            style = "\n".join(f"{name} {{ {css(cells[ref], heights.get(int(re.sub(r'[A-Z]+', '', ref)), 0) if name in ('title', 'note', 'head', 'cell') else 0)} }}" for name, ref in parts.items() if ref in cells)
            column = next((c for c in root.iter(f"{_S}col") if c.get("max") == "16384" and c.get("style")), None)
            ground = re.search(r"background: (#\w+)", css(int(column.get("style", 0)))) if column is not None else None
            base = re.search(r"font-family: ([^;]+)", css(cells.get(parts["cell"], 0)))
            style = f"page {{ font-family: {base[1] if base else 'Calibri'}{f'; background: {ground[1]}' if ground else ''} }}\n{style}"
        widths = {n: float(c.get("width", 12)) for c in root.iter(f"{_S}col") for n in range(int(c.get("min", 1)), min(int(c.get("max", 1)), 60) + 1)}
        lists = {}
        for rule in root.iter(f"{_S}dataValidation"):
            inside = rule.find(f"{_S}formula1")
            if rule.get("type") == "list" and inside is not None and (inside.text or "").startswith('"'):
                lists[re.sub(r"\d.*", "", rule.get("sqref", ""))] = [v.strip()[:30] for v in (inside.text or "").strip('"').split(",")][:8]
        columns = []
        for c, name in enumerate(page.columns, 1):
            xf = looks[cells.get(f"{_letters(c)}{first}", 0)]
            place = xf.find(f"{_S}alignment")
            form = formats.get(xf.get("numFmtId"), usual.get(xf.get("numFmtId", "0"), ""))
            columns.append({"name": name[:60], "width": max(4, min(70, round(widths.get(c, 12)))), "number": form[:30], "align": place.get("horizontal", "") if place is not None and place.get("horizontal") in ("left", "center", "right") else "",
                            "wrap": place is not None and place.get("wrapText") == "1", "by_value": "", "choices": lists.get(_letters(c), [])})
        setup = root.find(f"{_S}pageSetup")
        plans.append({"name": page.name, "title": page.title[:70], "note": page.note[:100], "landscape": setup is not None and setup.get("orientation") == "landscape", "columns": columns[:30], "marks": [],
                      "chart": _chart(files, target, page), "empty_rows": 0})
    return Kept("", style, plans, False) if plans and style else None


def _shown(root: ET.Element, files: dict[str, bytes], ref: str) -> str:
    cell = next((c for c in root.iter(f"{_S}c") if c.get("r") == ref), None)
    if cell is None:
        return ""
    if cell.get("t") == "s" and "xl/sharedStrings.xml" in files:
        item = list(ET.fromstring(files["xl/sharedStrings.xml"]))[int(cell.findtext(f"{_S}v") or 0)]
        return "".join(t.text or "" for t in item.iter(f"{_S}t"))
    return "".join(t.text or "" for t in cell.iter(f"{_S}t"))


def _chart(files: dict[str, bytes], sheet: str, page: Page) -> dict[str, str]:
    """The first chart of a sheet, if it shows two of its columns."""
    none = {"kind": "none", "labels": "", "values": "", "title": ""}

    def near(part: str, kind: str) -> str:
        folder, _, name = part.rpartition("/")
        links = files.get(f"{folder}/_rels/{name}.rels")
        found = re.search(rb'Type="[^"]*/' + kind.encode() + rb'"[^>]*Target="([^"]+)"|Target="([^"]+)"[^>]*Type="[^"]*/' + kind.encode() + rb'"', links) if links else None
        return f"xl/{(found[1] or found[2]).decode().split('../')[-1].removeprefix('/xl/')}" if found else ""
    drawing = near(sheet, "drawing")
    chart = near(drawing, "chart") if drawing else ""
    if chart not in files:
        return none
    root = ET.fromstring(files[chart])
    kind = next((k for k in ("barChart", "lineChart", "pieChart") if root.find(f".//{_C}{k}") is not None), "")
    flat = root.find(f".//{_C}barDir")

    def column(tag: str) -> str:
        where = re.search(r"!\$?([A-Z]+)\$?\d+:\$?([A-Z]+)", root.findtext(f".//{_C}{tag}//{_C}f") or "")
        n = sum((ord(c) - 64) * 26 ** i for i, c in enumerate(reversed(where[1]))) if where and where[1] == where[2] else 0
        return page.columns[n - 1] if 0 < n <= len(page.columns) else ""
    labels, values = column("cat"), column("val")
    if not (kind and labels and values):
        return none
    title = "".join(t.text or "" for t in root.iterfind(f".//{_C}title//{_A}t"))
    return {"kind": {"barChart": "bar" if flat is not None and flat.get("val") == "bar" else "column", "lineChart": "line", "pieChart": "pie"}[kind], "labels": labels[:60], "values": values[:60], "title": title[:60]}


# --- Word: its look as a stylesheet -------------------------------------------------------------
def word_design(path: Path) -> Kept | None:
    """The look of a Word file as far as its styles tell it."""
    try:
        with zipfile.ZipFile(path) as archive:
            styles = ET.fromstring(archive.read("word/styles.xml"))
            section = ET.fromstring(archive.read("word/document.xml")).find(f".//{_W}sectPr")
        return _look_of(styles, section, marked_text(path))
    except (OSError, KeyError, ValueError, SyntaxError, zipfile.BadZipFile):
        return None


def _look_of(styles: ET.Element, section: ET.Element | None, text: str) -> Kept:
    def value(parent: ET.Element | None, where: str, name: str = "val") -> str:
        found = parent.find("/".join(f"{_W}{tag}" for tag in where.split("/"))) if parent is not None else None
        return found.get(f"{_W}{name}", "1") if found is not None else ""
    usual = styles.find(f"{_W}docDefaults/{_W}rPrDefault")
    rules = []
    margin = section.find(f"{_W}pgMar") if section is not None else None
    size = section.find(f"{_W}pgSz") if section is not None else None
    page = [f"font-family: {value(usual, 'rPr/rFonts', 'ascii') or 'Calibri'}", f"font-size: {int(value(usual, 'rPr/sz') or 22) / 2:g}pt", f"color: #{value(usual, 'rPr/color') or '1c1c1c'}".replace("#auto", "#1c1c1c")]
    if margin is not None:
        page.append("margin: " + " ".join(f"{int(margin.get(f'{_W}{side}', '1134')) / 20:g}pt" for side in ("top", "right", "bottom", "left")))
    if size is not None and size.get(f"{_W}orient") == "landscape":
        page.append("size: A4 landscape")
    rules.append(f"page {{ {'; '.join(page)} }}")
    for style in styles.iter(f"{_W}style"):
        name = re.sub(r"\W", "", value(style, "name")).lower()
        part = {"title": "title", "heading1": "head", "heading2": "sub", "normal": "text", "lead": "lead", "small": "small"}.get(name)
        if part is None or style.get(f"{_W}type") != "paragraph":
            continue
        css = []
        for prop, found in (("font-family", value(style, "rPr/rFonts", "ascii")), ("font-size", f"{int(value(style, 'rPr/sz') or 0) / 2:g}pt" if value(style, "rPr/sz") else ""), ("color", f"#{value(style, 'rPr/color')}" if re.fullmatch(r"[0-9A-Fa-f]{6}", value(style, "rPr/color")) else ""),
                            ("font-weight", "bold" if value(style, "rPr/b") not in ("", "0", "false") else ""), ("font-style", "italic" if value(style, "rPr/i") not in ("", "0", "false") else ""), ("text-transform", "uppercase" if value(style, "rPr/caps") not in ("", "0", "false") else ""),
                            ("text-align", {"both": "justify", "center": "center", "right": "right"}.get(value(style, "pPr/jc"), "")), ("margin-top", f"{int(value(style, 'pPr/spacing', 'before') or 0) / 20:g}pt" if value(style, "pPr/spacing", "before").isdigit() else ""),
                            ("margin-bottom", f"{int(value(style, 'pPr/spacing', 'after') or 0) / 20:g}pt" if value(style, "pPr/spacing", "after").isdigit() else "")):
            if found:
                css.append(f"{prop}: {found}")
        edge = style.find(f"{_W}pPr/{_W}pBdr/{_W}bottom")
        if edge is not None and edge.get(f"{_W}sz", "").isdigit():
            css.append(f"border-bottom: {int(edge.get(f'{_W}sz', '4')) / 8:g}pt solid #{edge.get(f'{_W}color', '888888')}".replace("#auto", "#888888"))
        if css:
            rules.append(f"{part} {{ {'; '.join(css)} }}")
    return Kept(text, "\n".join(rules), [], False)
