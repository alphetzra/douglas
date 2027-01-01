"""A new Word file that looks exactly like one the user gave as an example: same fonts, tables, logo and order, new words.

The example is read as numbered lines. Muse says which lines change; code puts the words into a copy and leaves
everything else alone. The example itself is never touched.
"""

import copy
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from core import privacy_guard

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_MAIN = "word/document.xml"
_LINE = re.compile(r"^\s*(\d+)(\+?)\s*[:.)]\s?(.*)$")
_IN_CELL = " ¶ "


def _t(name: str) -> str:
    return f"{{{_W}}}{name}"


def _pieces(paragraph: ET.Element) -> list[ET.Element]:
    """Everything in a paragraph that shows as letters, in order."""
    return [e for run in paragraph.iter(_t("r")) for e in run if e.tag in (_t("t"), _t("tab"), _t("br"))]


def _shown(piece: ET.Element) -> str:
    return piece.text or "" if piece.tag == _t("t") else "\t" if piece.tag == _t("tab") else "\n"


def _words(paragraph: ET.Element) -> str:
    return "".join(map(_shown, _pieces(paragraph)))


class Example:
    def __init__(self, path: Path) -> None:
        self._path = path
        with zipfile.ZipFile(path) as archive:
            raw = archive.read(_MAIN)
        for prefix, address in re.findall(rb'xmlns:(\w+)="([^"]+)"', raw[:20_000]):
            if not re.fullmatch(rb"ns\d+", prefix):
                ET.register_namespace(prefix.decode(), address.decode())
        self._head = raw[:raw.find(b">", raw.find(b"<w:document")) + 1]
        self._root = ET.fromstring(raw)
        self.units: list[ET.Element] = []  # paragraphs, and whole rows of tables
        self._read()

    def _read(self) -> None:
        self._above = {child: parent for parent in self._root.iter() for child in parent}
        self.units = []
        body = self._root.find(_t("body"))
        if body is not None:
            self._collect(body)

    def _collect(self, parent: ET.Element) -> None:
        for child in parent:
            if child.tag == _t("p"):
                if _words(child).strip():
                    self.units.append(child)
            elif child.tag == _t("tr"):
                if child.find(f".//{_t('tbl')}") is not None:  # tables that hold tables
                    for cell in child.iter(_t("tc")):
                        self._collect(cell)
                elif any(_words(p).strip() for p in child.iter(_t("p"))):
                    self.units.append(child)
            elif child.tag in (_t("tbl"), _t("sdt"), _t("sdtContent")):
                self._collect(child)

    @staticmethod
    def _cells(row: ET.Element) -> list[list[ET.Element]]:
        return [[p for p in cell.iter(_t("p"))] for cell in row.iter(_t("tc"))]

    def _line(self, unit: ET.Element) -> str:
        if unit.tag == _t("p"):
            return _words(unit)
        return " | ".join(_IN_CELL.join(w for p in cell if (w := _words(p)).strip()) for cell in self._cells(unit))

    def lines(self) -> str:
        return "\n".join(f"{n}: {self._line(unit)}".replace("\n", " / ") for n, unit in enumerate(self.units, 1))

    # --- New words ---------------------------------------------------------------------
    def put(self, answer: str) -> int:
        """Takes lines such as "4: new words", "7+: another line like 7" and "9: -" for away. How many were used."""
        changes: dict[int, str] = {}
        more: dict[int, list[str]] = {}
        for line in answer.splitlines():
            found = _LINE.match(line)
            if found and 0 < int(found[1]) <= len(self.units):
                if found[2]:
                    more.setdefault(int(found[1]), []).append(found[3].strip())
                else:
                    changes[int(found[1])] = found[3].strip()
        used = 0
        for number, unit in enumerate(self.units, 1):
            parent = self._above[unit]
            old = self._line(unit)
            if number in changes:
                changes[number] = _with_secrets(changes[number], old)
            more[number] = [_with_secrets(text, old) for text in more.get(number, [])]
            for text in reversed(more.get(number, [])):
                fresh = copy.deepcopy(unit)
                parent.insert(list(parent).index(unit) + 1, fresh)
                self._write(fresh, text)
                used += 1
            if number not in changes or changes[number] == self._line(unit).replace("\n", " / "):
                continue
            used += 1
            if changes[number] in ("-", "–", "(remove)", ""):
                if unit.tag == _t("p") and parent.tag == _t("tc") and len(parent.findall(_t("p"))) == 1:
                    self._write(unit, "")  # a cell without a paragraph would break the file
                else:
                    parent.remove(unit)
            else:
                self._write(unit, changes[number])
        self._read()
        return used

    def _write(self, unit: ET.Element, text: str) -> None:
        if unit.tag == _t("p"):
            return _rewrite(unit, text.replace(" / ", "\n") if "\n" in _words(unit) else text)
        cells = self._cells(unit)
        values = [v.strip() for v in text.split("|")]
        for cell, value in zip(cells, values + [""] * (len(cells) - len(values))):
            filled = [p for p in cell if _words(p).strip()] or cell[:1]
            parts = value.split(_IN_CELL.strip())
            for number, paragraph in enumerate(filled):
                part = _IN_CELL.join(parts[number:]) if number == len(filled) - 1 else parts[number] if number < len(parts) else ""
                _rewrite(paragraph, part.strip().replace(" / ", "\n") if "\n" in _words(paragraph) else part.strip())

    def save(self, path: Path) -> None:
        raw = ET.tostring(self._root, encoding="utf-8")
        start = raw.index(b">") + 1
        # Word wants every name of the original head, also those that only "Ignorable" speaks of.
        known = set(re.findall(rb"xmlns:(\w+)=", self._head))
        extra = b"".join(b" " + m for m in re.findall(rb'xmlns:\w+="[^"]+"', raw[:start]) if re.match(rb"xmlns:(\w+)", m)[1] not in known)  # type: ignore[index]
        raw = self._head[:-1] + extra + b">" + raw[start:]
        with zipfile.ZipFile(self._path) as old, zipfile.ZipFile(path, "x", zipfile.ZIP_DEFLATED) as new:
            for entry in old.infolist():
                new.writestr(entry, raw if entry.filename == _MAIN else old.read(entry.filename), zipfile.ZIP_DEFLATED)


def _with_secrets(new: str, old: str) -> str:
    """Muse may not have seen an account number, but the document keeps it where it stood."""
    parts = privacy_guard.scrub(old).split(privacy_guard.REDACTED)
    found = re.fullmatch("(.+?)".join(map(re.escape, parts)), old, re.DOTALL) if len(parts) > 1 else None
    for secret in found.groups() if found else ():
        new = new.replace(privacy_guard.REDACTED, secret, 1)
    return new.replace(privacy_guard.REDACTED, "[number]")


def _rewrite(paragraph: ET.Element, text: str) -> None:
    """Only what differs is replaced, so that a bold word before it stays bold and the rest stays plain."""
    pieces = _pieces(paragraph)
    old = "".join(map(_shown, pieces))
    if old == text:
        return
    if not pieces:
        if text:
            run = ET.SubElement(paragraph, _t("r"))
            ET.SubElement(run, _t("t"), {_SPACE: "preserve"}).text = text
        return
    same = 0
    while same < min(len(old), len(text)) and old[same] == text[same]:
        same += 1
    end = 0
    while end < min(len(old), len(text)) - same and old[-1 - end] == text[-1 - end]:
        end += 1
    middle, at, placed = text[same:len(text) - end], 0, False
    runs = {piece: run for run in paragraph.iter(_t("r")) for piece in run}
    for number, piece in enumerate(pieces):
        shown, start = _shown(piece), at
        at += len(shown)
        before = shown[:max(0, same - start)]
        after = shown[max(0, len(old) - end - start):] if at > len(old) - end else ""
        # The new words belong to the piece in which the difference begins.
        here = not placed and (same < at or number == len(pieces) - 1)
        placed = placed or here
        fresh = before + (middle if here else "") + after
        if fresh == shown:
            continue
        run = runs[piece]
        place = list(run).index(piece)
        run.remove(piece)
        for part in reversed(re.split(r"([\t\n])", fresh)):
            if part in ("\t", "\n"):
                run.insert(place, ET.Element(_t("tab" if part == "\t" else "br")))
            elif part:
                element = ET.Element(_t("t"), {_SPACE: "preserve"})
                element.text = part
                run.insert(place, element)
