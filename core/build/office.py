"""Office files for programs that Douglas builds: real Excel workbooks and Word documents, without other packages.

A copy of this file lies next to each program, so it must not import anything of Douglas except ``formulas``.
What was written is also kept as plain data in ``.office``, where the checks read it.
"""

import json
import os
import re
import zipfile
from collections.abc import Mapping, Sequence
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape, quoteattr

_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACK = "http://schemas.openxmlformats.org/package/2006"
_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff\ud800-\udfff]")
_START = date(1899, 12, 30)
KEPT = ".office"


def _place(ref: str) -> tuple[int, int]:
    """"B3" -> (3, 2)"""
    m = re.fullmatch(r"([A-Z]{1,3})([1-9]\d{0,6})", ref)
    if m is None:
        raise ValueError(f"{ref!r} is no cell; use names such as A1 or C12")
    column = 0
    for c in m[1]:
        column = column * 26 + ord(c) - 64
    return int(m[2]), column


def _letters(column: int) -> str:
    name = ""
    while column:
        column, rest = divmod(column - 1, 26)
        name = chr(65 + rest) + name
    return name


def _text(value: object) -> str:
    return escape(_BAD.sub("", str(value))[:32_000])


class _Styles:
    """Every combination of letters, colour, lines, place and number format that is used."""

    def __init__(self) -> None:
        self.formats: dict[str, int] = {}
        self.fonts: dict[str, int] = {'<font><sz val="11"/><name val="Segoe UI"/></font>': 0}
        self.fills: dict[str, int] = {"none": 0, "gray125": 1}
        self.borders: dict[str, int] = {"<border><left/><right/><top/><bottom/><diagonal/></border>": 0}
        self.used: dict[tuple[int, int, int, int, str], int] = {(0, 0, 0, 0, ""): 0}
        self.marks: dict[str, int] = {}

    def of(self, number: str = "", font: str = "Segoe UI", size: float = 11, bold: bool = False, ink: str = "", fill: str = "",
           lines: Mapping[str, tuple[str, str]] | None = None, across: str = "", wrap: bool = False, down: str = "") -> int:
        letters = (f'<font>{"<b/>" if bold else ""}<sz val="{size:g}"/>{f"""<color rgb="{_rgb(ink)}"/>""" if ink else ""}<name val={quoteattr(font)}/></font>')
        edge = "".join(f'<{side} style="{lines[side][0]}"><color rgb="{_rgb(lines[side][1])}"/></{side}>' if lines and side in lines else f"<{side}/>"
                       for side in ("left", "right", "top", "bottom"))
        place = "".join(f' {name}="{value}"' for name, value in (("horizontal", across), ("vertical", down), ("wrapText", "1" if wrap else "")) if value)
        number_id = self.formats.setdefault(number, 164 + len(self.formats)) if number else 0
        key = (number_id, self.fonts.setdefault(letters, len(self.fonts)), self.fills.setdefault(_rgb(fill), len(self.fills)) if fill else 0,
               self.borders.setdefault(f"<border>{edge}<diagonal/></border>", len(self.borders)), place)
        return self.used.setdefault(key, len(self.used))

    def mark(self, ink: str, fill: str) -> int:
        """A look that a cell takes on by its value."""
        return self.marks.setdefault(f'<dxf><font><color rgb="{_rgb(ink)}"/></font>{f"""<fill><patternFill><bgColor rgb="{_rgb(fill)}"/></patternFill></fill>""" if fill else ""}</dxf>', len(self.marks))

    def xml(self) -> str:
        cells = "".join(
            f'<xf numFmtId="{number}" fontId="{font}" fillId="{fill}" borderId="{border}" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1"'
            + (f' applyAlignment="1"><alignment{place}/></xf>' if place else "/>") for number, font, fill, border, place in self.used)
        formats = "".join(f'<numFmt numFmtId="{i}" formatCode={quoteattr(f)}/>' for f, i in self.formats.items())
        fills = "".join(f'<fill><patternFill patternType="{name}"/></fill>' if i < 2 else
                        f'<fill><patternFill patternType="solid"><fgColor rgb="{name}"/><bgColor indexed="64"/></patternFill></fill>' for name, i in self.fills.items())
        return (f'{_HEAD}<styleSheet xmlns="{_MAIN}">'
                + (f'<numFmts count="{len(self.formats)}">{formats}</numFmts>' if formats else "")
                + f'<fonts count="{len(self.fonts)}">{"".join(self.fonts)}</fonts><fills count="{len(self.fills)}">{fills}</fills>'
                f'<borders count="{len(self.borders)}">{"".join(self.borders)}</borders>'
                '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
                f'<cellXfs count="{len(self.used)}">{cells}</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
                + (f'<dxfs count="{len(self.marks)}">{"".join(self.marks)}</dxfs>' if self.marks else "") + "</styleSheet>")


def _rgb(colour: str) -> str:
    if not re.fullmatch(r"#?[0-9a-fA-F]{6}", colour):
        raise ValueError(f"{colour!r} is no colour; write it as #1F4E79")
    return "FF" + colour.lstrip("#").upper()


def on(colour: str) -> str:
    """White or dark letters, whichever can be read on a colour."""
    r, g, b = (int(_rgb(colour)[i:i + 2], 16) for i in (2, 4, 6))
    return "#FFFFFF" if 0.299 * r + 0.587 * g + 0.114 * b < 150 else "#1C1C1C"


TONES = {"good": ("#1E6B3A", "#DDF1E3"), "warn": ("#8A5A00", "#FFF0CC"), "bad": ("#A12622", "#FBE0DE"), "calm": ("#4A5563", "#E8ECF1")}


def _look(design: Mapping[str, Any], row: int, column: str, head: int, text: bool) -> dict[str, Any]:
    """How one cell looks in a designed sheet."""
    if "parts" in design:  # everything is said there
        parts, across = design["parts"], (design.get("align") or {}).get(column, "")
        if row < head:
            return {"down": "center"} | parts["title" if row == 1 else "note"]
        if row == head:
            return {"down": "center", "wrap": True} | parts["head"] | ({"across": across} if across else {})
        part = dict(parts["cell"])
        for name, counts in (("other", (row - head) % 2 == 0), ("key", column == "A"), ("total", row in (design.get("total") or ()))):
            if counts:
                part |= {k: v for k, v in parts[name].items() if v and v != parts["cell"].get(k)}
        return {"down": "center", "wrap": text and column in (design.get("wrap") or ())} | part | ({"across": across} if across else {})
    accent, soft, ink = design.get("accent", "#12355B"), design.get("soft", "#EEF2F7"), design.get("ink", "#1F2328")
    base: dict[str, Any] = {"font": design.get("font", "Segoe UI"), "size": design.get("size", 11), "ink": ink, "down": "center"}
    if row < head:  # title and the line under it
        return base | ({"size": design.get("title_size", 18), "bold": True, "ink": accent} if row == 1 else {"ink": "#5F6772"})
    across = (design.get("align") or {}).get(column, "")
    if row == head:
        kind = design.get("head", "band")
        return base | {"bold": True, "across": across, "wrap": True} | (
            {"ink": on(accent), "fill": accent} if kind == "band" else {"ink": accent, "lines": {"bottom": ("medium", accent)}} if kind == "line" else {"ink": accent})
    grey, rows = "#D5D9DF", design.get("rows", "lines")
    lines = {"lines": {"bottom": ("thin", grey)}, "grid": {s: ("thin", grey) for s in ("left", "right", "top", "bottom")}}.get(rows, {})
    more: dict[str, Any] = {"lines": lines, "across": across, "bold": column in (design.get("bold") or ()), "wrap": text and column in (design.get("wrap") or ())}
    if rows == "striped" and (row - head) % 2 == 0:
        more["fill"] = soft
    if row in (design.get("total") or ()):
        more |= {"bold": True, "lines": {"top": ("thin", accent), "bottom": ("double", accent)}, "fill": ""}
    return base | more


def _chart_xml(chart: Mapping[str, Any], number: int) -> str:
    """column, bar, line or pie; labels and values are ranges such as Months!B2:B13."""
    kind = chart.get("type", "column")
    if kind not in ("column", "bar", "line", "pie"):
        raise ValueError("a chart has the type column, bar, line or pie")

    def fixed(area: str) -> str:
        m = re.fullmatch(r"'?([^'!]+)'?!\$?([A-Z]+)\$?(\d+):\$?([A-Z]+)\$?(\d+)", str(area))
        if m is None:
            raise ValueError(f"a chart needs ranges such as Months!B2:B13, not {area!r}")
        return f"'{m[1]}'!${m[2]}${m[3]}:${m[4]}${m[5]}"

    colour = _rgb(chart.get("colour", "#2F6FB2"))[2:]
    series = ('<c:ser><c:idx val="0"/><c:order val="0"/>'
              + ("" if kind == "pie" else f'<c:spPr><a:solidFill><a:srgbClr val="{colour}"/></a:solidFill></c:spPr>'
                 if kind != "line" else f'<c:spPr><a:ln w="28575"><a:solidFill><a:srgbClr val="{colour}"/>'
                 '</a:solidFill></a:ln></c:spPr><c:marker><c:symbol val="none"/></c:marker>')
              + ('<c:invertIfNegative val="0"/>' if kind in ("column", "bar") else "")
              + f'<c:cat><c:strRef><c:f>{escape(fixed(chart["labels"]))}</c:f></c:strRef></c:cat>'
              f'<c:val><c:numRef><c:f>{escape(fixed(chart["values"]))}</c:f></c:numRef></c:val>'
              + ('<c:smooth val="0"/>' if kind == "line" else "") + "</c:ser>")
    axes = '<c:axId val="111"/><c:axId val="112"/>'
    if kind == "pie":
        plot = f'<c:pieChart><c:varyColors val="1"/>{series}<c:firstSliceAng val="0"/></c:pieChart>'
    elif kind == "line":
        plot = (f'<c:lineChart><c:grouping val="standard"/><c:varyColors val="0"/>{series}<c:marker val="1"/>'
                f'{axes}</c:lineChart>')
    else:
        plot = (f'<c:barChart><c:barDir val="{"bar" if kind == "bar" else "col"}"/><c:grouping val="clustered"/>'
                f'<c:varyColors val="0"/>{series}<c:gapWidth val="60"/>{axes}</c:barChart>')
    if kind != "pie":
        flat = kind == "bar"
        plot += (f'<c:catAx><c:axId val="111"/><c:scaling><c:orientation val="{"maxMin" if flat else "minMax"}"/>'
                 f'</c:scaling><c:delete val="0"/><c:axPos val="{"l" if flat else "b"}"/><c:numFmt '
                 'formatCode="General" sourceLinked="0"/><c:majorTickMark val="none"/><c:minorTickMark val="none"/>'
                 '<c:tickLblPos val="low"/><c:crossAx val="112"/><c:crosses val="autoZero"/></c:catAx><c:valAx>'
                 '<c:axId val="112"/><c:scaling><c:orientation val="minMax"/></c:scaling><c:delete val="0"/>'
                 f'<c:axPos val="{"t" if flat else "l"}"/><c:majorGridlines><c:spPr><a:ln w="6350"><a:solidFill>'
                 '<a:srgbClr val="E3E8EE"/></a:solidFill></a:ln></c:spPr></c:majorGridlines><c:numFmt '
                 'formatCode="#,##0" sourceLinked="0"/><c:majorTickMark val="none"/><c:minorTickMark val="none"/>'
                 '<c:tickLblPos val="nextTo"/><c:crossAx val="111"/><c:crosses val="autoZero"/></c:valAx>')
    title = _text(chart.get("title", f"Chart {number}"))
    return (f'{_HEAD}<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><c:roundedCorners val="0"/><c:chart>'
            '<c:title><c:tx><c:rich><a:bodyPr/><a:p><a:pPr><a:defRPr sz="1200" b="1"/></a:pPr><a:r><a:rPr sz="1200" '
            f'b="1"/><a:t>{title}</a:t></a:r></a:p></c:rich></c:tx><c:overlay val="0"/></c:title>'
            f'<c:autoTitleDeleted val="0"/><c:plotArea><c:layout/>{plot}</c:plotArea>'
            + ('<c:legend><c:legendPos val="r"/><c:overlay val="0"/></c:legend>' if kind == "pie" else "")
            + '<c:plotVisOnly val="1"/><c:dispBlanksAs val="gap"/></c:chart></c:chartSpace>')


def _anchor(chart: Mapping[str, Any], number: int) -> str:
    row, column = _place(str(chart.get("at", "E2")))
    return (f'<xdr:twoCellAnchor><xdr:from><xdr:col>{column - 1}</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>'
            f'{row - 1}</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from><xdr:to><xdr:col>{column + 6}</xdr:col>'
            f'<xdr:colOff>0</xdr:colOff><xdr:row>{row + 15}</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:to>'
            '<xdr:graphicFrame macro=""><xdr:nvGraphicFramePr>'
            f'<xdr:cNvPr id="{number + 1}" name="Chart {number}"/><xdr:cNvGraphicFramePr/></xdr:nvGraphicFramePr>'
            '<xdr:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/></xdr:xfrm><a:graphic><a:graphicData '
            'uri="http://schemas.openxmlformats.org/drawingml/2006/chart"><c:chart '
            'xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" '
            f'r:id="rId{number}"/></a:graphicData></a:graphic></xdr:graphicFrame><xdr:clientData/></xdr:twoCellAnchor>')


def write_xlsx(path: str | os.PathLike[str], sheets: Mapping[str, Mapping[str, Any]],
               formats: Mapping[str, Mapping[str, str]] | None = None,
               charts: Sequence[Mapping[str, Any]] = (),
               lists: Mapping[str, Mapping[str, Any]] | None = None,
               keys: Mapping[str, str] | None = None, keep: bool = True,
               design: Mapping[str, Mapping[str, Any]] | None = None) -> None:
    """Write a real Excel workbook.

    sheets  {"Sales": {"A1": "Date", "B1": "Amount", "A2": date(2027, 1, 31), "B2": 12.5, "B3": "=SUM(B2:B2)"}}
    formats {"Sales": {"B": "#,##0.00", "C": "0.0%", "D2": "0%"}} for whole columns or single cells
    charts  [{"sheet": "Overview", "type": "column", "title": "Sales", "labels": "Months!B2:B13",
              "values": "Months!C2:C13", "at": "D2"}]
    lists   {"Sales": {"C2:C500": "Customers!$A$2:$A$100"}} for drop-down lists
    keys    {"Total pay": "Overview!B5"} the figures that matter most, and where they are
    design  {"Sales": {"font": "Calibri", "size": 11, "accent": "#1F4E79", "soft": "#EEF3F8", "ink": "#222222",
             "header_row": 4, "head": "band, line or plain", "rows": "open, lines, grid or striped", "total": [20],
             "widths": {"A": 32}, "align": {"B": "center"}, "wrap": ["C"], "bold": ["A"], "height": 22,
             "marks": [{"at": "D5:D50", "word": "late", "tone": "good, warn, bad or calm"}],
             "bars": ["C5:C50"], "shades": ["E5:E50"], "below_zero": ["F5:F50"], "landscape": True}} the look of a sheet. With a header_row
             below 1, row 1 is the title and the rows between are notes.
    """
    if not sheets:
        raise ValueError("a workbook needs at least one sheet")
    for name in sheets:
        if not name or len(name) > 31 or re.search(r"[\[\]:*?/\\']", name):
            raise ValueError(f"{name!r} is no valid name of a sheet")
    spaced = [name for name in sheets if not re.fullmatch(r"[A-Za-z_]\w*", name)]

    def quoted(formula: str) -> str:
        """Packing List!A2 -> 'Packing List'!A2, which Excel insists on."""
        for name in spaced:
            formula = re.sub(rf"(?<!['\w]){re.escape(name)}!", lambda m: f"'{m[0][:-1]}'!", formula)
        return formula

    plain: dict[str, dict[str, Any]] = {}
    days: dict[str, set[str]] = {}
    clock: dict[str, set[str]] = {}
    for name, cells in sheets.items():
        plain[name], days[name], clock[name] = {}, set(), set()
        for ref, value in cells.items():
            _place(ref)
            if isinstance(value, datetime):
                value = value.date() if value.time() == time() else (
                    (value.date() - _START).days + (value.hour * 60 + value.minute) / 1440)
                if not isinstance(value, date):
                    clock[name].add(f"{ref} full")
            if isinstance(value, time):  # Excel counts times as parts of a day
                clock[name].add(ref)
                value = (value.hour * 3600 + value.minute * 60 + value.second) / 86400
            if isinstance(value, timedelta):
                clock[name].add(ref)
                value = value.total_seconds() / 86400
            if isinstance(value, date):
                days[name].add(ref)
                value = (value - _START).days
            if value is not None and not isinstance(value, (str, int, float)):
                raise TypeError(f"{name}!{ref}: use text, a number, a date, a time or a formula, not {type(value).__name__}")
            plain[name][ref] = quoted(value) if isinstance(value, str) and value.startswith("=") else value
    for figure, where in (keys or {}).items():
        sheet, _, ref = str(where).replace("$", "").rpartition("!")
        if ref not in plain.get(sheet.strip("'"), {}):
            raise ValueError(f"keys: {figure!r} points to {where!r}, but there is nothing in that cell")
    calculated = _calculated(plain)
    styles, files, names = _Styles(), {}, list(plain)
    kinds, by_sheet = {"xl/workbook.xml": "spreadsheetml.sheet.main", "xl/styles.xml": "spreadsheetml.styles"}, {}
    for number, chart in enumerate(charts, 1):
        if chart.get("sheet") not in plain:
            raise ValueError(f"the chart belongs to a sheet {chart.get('sheet')!r} that does not exist")
        files[f"xl/charts/chart{number}.xml"] = _chart_xml(chart, number)
        kinds[f"xl/charts/chart{number}.xml"] = "drawingml.chart"
        by_sheet.setdefault(chart["sheet"], []).append((number, chart))
    for index, name in enumerate(names, 1):
        wanted = (formats or {}).get(name, {})
        rows: dict[int, dict[int, str]] = {}
        widths: dict[int, float] = {}
        first = {c: plain[name].get(f"{_letters(c)}1") for c in range(1, 200)}
        headed = sum(isinstance(v, str) and bool(v) for v in first.values()) >= 2 and not any(
            isinstance(v, (int, float)) for v in first.values())
        drawn = (design or {}).get(name)
        head = int(drawn.get("header_row", 1)) if drawn is not None else 1
        for ref, value in plain[name].items():
            row, column = _place(ref)
            shown = calculated[name].get(ref, value)
            look = 1 if headed and row == 1 else 2 if ref == "A1" and isinstance(value, str) else 0
            top = look == 1 if drawn is None else row <= head
            number_format = wanted.get(ref) or wanted.get(_letters(column)) if not top else ""
            if not number_format and ref in days[name]:
                number_format = "dd/mm/yyyy"
            if not number_format and ref in clock[name]:
                number_format = "hh:mm"
            if not number_format and f"{ref} full" in clock[name]:
                number_format = "dd/mm/yyyy hh:mm"
            if not number_format and isinstance(shown, float) and not float(shown).is_integer():
                number_format = "#,##0.00"
            if drawn is not None:
                style = styles.of(number_format or "", **_look(drawn, row, _letters(column), head, isinstance(shown, str)))
            else:
                style = styles.of(number_format or "", **({"bold": True, "ink": "#FFFFFF", "fill": "#12355B"} if look == 1 else {"bold": True, "size": 16, "ink": "#12355B"} if look == 2 else {}))
            attributes = f'<c r="{ref}" s="{style}"'
            if value is None or value == "":
                cell = attributes + "/>"
            elif isinstance(value, str) and value.startswith("=") and len(value) > 1:
                formula = escape(_BAD.sub("", value[1:]))
                if shown is value or shown is None:
                    cell = f"{attributes}><f>{formula}</f></c>"
                elif isinstance(shown, bool):
                    cell = f'{attributes} t="b"><f>{formula}</f><v>{int(shown)}</v></c>'
                elif isinstance(shown, (int, float)):
                    cell = f"{attributes}><f>{formula}</f><v>{shown!r}</v></c>"
                else:
                    cell = f'{attributes} t="str"><f>{formula}</f><v>{_text(shown)}</v></c>'
            elif isinstance(value, bool):
                cell = f'{attributes} t="b"><v>{int(value)}</v></c>'
            elif isinstance(value, (int, float)):
                cell = f"{attributes}><v>{value!r}</v></c>"
            else:
                cell = f'{attributes} t="inlineStr"><is><t xml:space="preserve">{_text(value)}</t></is></c>'
            rows.setdefault(row, {})[column] = cell
            size = 11 if ref in days[name] else len(f"{shown:,.2f}" if isinstance(shown, float) else str(shown or ""))
            if not (look == 2 and not headed) if drawn is None else row >= head:
                widths[column] = max(widths.get(column, 9), min(size * 1.15 + 3, 55))
        if drawn is not None:
            for letter, wide in (drawn.get("widths") or {}).items():
                widths[_place(f"{letter}1")[1]] = max(3, min(float(wide), 90))
        xml = [f'{_HEAD}<worksheet xmlns="{_MAIN}" xmlns:r="{_REL}">{"<sheetPr><pageSetUpPr fitToPage=\"1\"/></sheetPr>" if drawn is not None else ""}<sheetViews><sheetView '
               f'{"showGridLines=\"0\" " if drawn is not None else ""}{"tabSelected=\"1\" " if index == 1 else ""}workbookViewId="0">'
               + (f'<pane ySplit="{head}" topLeftCell="A{head + 1}" activePane="bottomLeft" state="frozen"/>' if headed or drawn is not None else "")
               + "</sheetView></sheetViews>"]
        if widths:
            ground = f' style="{styles.of(fill=drawn["page"])}"' if drawn is not None and drawn.get("page") else ""  # the colour of the whole sheet
            last = max(widths)
            xml.append("<cols>" + "".join(f'<col min="{c}" max="{c}" width="{widths.get(c, 9):.1f}" customWidth="1"{ground}/>' for c in (range(1, last + 1) if ground else sorted(widths)))
                       + (f'<col min="{last + 1}" max="16384" width="9.1" customWidth="1"{ground}/>' if ground else "") + "</cols>")
        xml.append("<sheetData>" + "".join(
            f'<row r="{r}"{_height(drawn, r, head)}>{"".join(cell for _, cell in sorted(cells.items()))}</row>'
            for r, cells in sorted(rows.items())) + "</sheetData>")
        if drawn is not None:
            if area := drawn.get("filter"):
                xml.append(f'<autoFilter ref="{escape(area)}"/>')
            if merged := drawn.get("merge") or ():
                xml.append(f'<mergeCells count="{len(merged)}">' + "".join(f'<mergeCell ref="{escape(area)}"/>' for area in merged) + "</mergeCells>")
            xml += _by_value(drawn, styles)
        choices = (lists or {}).get(name, {})
        if choices:
            xml.append(f'<dataValidations count="{len(choices)}">' + "".join(
                f'<dataValidation type="list" allowBlank="1" showErrorMessage="1" sqref="{escape(area)}"><formula1>'
                + (escape(str(source).lstrip("=")) if isinstance(source, str) else
                   escape('"' + ",".join(map(str, source)) + '"')) + "</formula1></dataValidation>"
                for area, source in choices.items()) + "</dataValidations>")
        rels: list[tuple[str, str, str]] = []
        if drawn is not None:
            addresses = [(ref, value) for ref, value in plain[name].items() if isinstance(value, str) and re.fullmatch(r"https:/{2}[^\s\"<>]{4,1900}", value)][:900]
            if addresses:
                rels = [(f"web{n}", "hyperlink", value) for n, (_, value) in enumerate(addresses, 1)]
                xml.append("<hyperlinks>" + "".join(f'<hyperlink ref="{ref}" r:id="web{n}"/>' for n, (ref, _) in enumerate(addresses, 1)) + "</hyperlinks>")
            xml.append('<pageMargins left="0.5" right="0.5" top="0.6" bottom="0.6" header="0.3" footer="0.3"/><pageSetup paperSize="9" '
                       f'orientation="{"landscape" if drawn.get("landscape") else "portrait"}" fitToWidth="1" fitToHeight="0"/>')
        if name in by_sheet:
            xml.append('<drawing r:id="rId1"/>')
            rels.append(("rId1", "drawing", f"../drawings/drawing{index}.xml"))
            files[f"xl/drawings/drawing{index}.xml"] = (
                f'{_HEAD}<xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" '
                f'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="{_REL}">'
                + "".join(_anchor(chart, n) for n, (_, chart) in enumerate(by_sheet[name], 1)) + "</xdr:wsDr>")
            kinds[f"xl/drawings/drawing{index}.xml"] = "drawing"
            files[f"xl/drawings/_rels/drawing{index}.xml.rels"] = _links(
                [(f"rId{n}", "chart", f"../charts/chart{number}.xml")
                 for n, (number, _) in enumerate(by_sheet[name], 1)])
        if rels:
            files[f"xl/worksheets/_rels/sheet{index}.xml.rels"] = _links(rels)
        files[f"xl/worksheets/sheet{index}.xml"] = "".join(xml) + "</worksheet>"
        kinds[f"xl/worksheets/sheet{index}.xml"] = "spreadsheetml.worksheet"
    files["xl/styles.xml"] = styles.xml()
    files["xl/workbook.xml"] = (
        f'{_HEAD}<workbook xmlns="{_MAIN}" xmlns:r="{_REL}"><sheets>' + "".join(
            f'<sheet name={quoteattr(name)} sheetId="{i}" r:id="rId{i}"/>' for i, name in enumerate(names, 1))
        + "</sheets>" + _repeated(names, design or {}) + '<calcPr calcId="191029" fullCalcOnLoad="1"/></workbook>')
    files["xl/_rels/workbook.xml.rels"] = _links(
        [(f"rId{i}", "worksheet", f"worksheets/sheet{i}.xml") for i in range(1, len(names) + 1)]
        + [(f"rId{len(names) + 1}", "styles", "styles.xml")])
    files["_rels/.rels"] = _links([("rId1", "officeDocument", "xl/workbook.xml")])
    base = "application/vnd.openxmlformats-officedocument."
    kept = {"[Content_Types].xml": (
        f'{_HEAD}<Types xmlns="{_PACK}/content-types"><Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" '
        'ContentType="application/xml"/>' + "".join(
            f'<Override PartName="/{part}" ContentType="{base}{kind}+xml"/>' for part, kind in kinds.items())
        + "</Types>")}
    _save(path, kept | files)
    if keep:
        _keep(path, {"sheets": plain, "charts": list(charts), "keys": dict(keys or {})})


def _height(design: Mapping[str, Any] | None, row: int, head: int) -> str:
    if design is None:
        return ""
    if "parts" in design:
        part = "title" if row == 1 < head else "note" if row < head else "head" if row == head else "cell"
        high = (design.get("heights") or {}).get(part) or design["parts"][part]["size"] * 1.75
        return "" if part == "cell" and design.get("wrap") else f' ht="{max(high, design["parts"][part]["size"] * 1.3):g}" customHeight="1"'
    size = design.get("title_size", 18) * 1.7 if row == 1 < head else 18 if row < head else design.get("height", 20) * (1.25 if row == head else 1)
    return "" if row > head and design.get("wrap") else f' ht="{size:g}" customHeight="1"'  # long texts make their row higher by themselves


def _by_value(design: Mapping[str, Any], styles: _Styles) -> list[str]:
    """Colours that follow the values: words with a meaning, bars and shades."""
    xml, rank = [], 0

    def rule(area: str, kind: str, inside: str) -> None:
        nonlocal rank
        rank += 1
        xml.append(f'<conditionalFormatting sqref="{escape(area)}"><cfRule type="{kind}" priority="{rank}"{inside}</cfRule></conditionalFormatting>')
    for mark in design.get("marks") or ():
        ink, fill = (design.get("tones") or {}).get(mark["tone"]) or TONES[mark["tone"]]
        word = str(mark["word"]).replace('"', '""')
        rule(mark["at"], "cellIs", f' dxfId="{styles.mark(ink, fill)}" operator="equal"><formula>{escape(chr(34) + word + chr(34))}</formula>')
    for area in design.get("below_zero") or ():
        rule(area, "cellIs", f' dxfId="{styles.mark("#A12622", "")}" operator="lessThan"><formula>0</formula>')
    accent = design.get("accent", "#12355B")
    for area in design.get("bars") or ():
        rule(area, "dataBar", f'><dataBar><cfvo type="num" val="0"/><cfvo type="max"/><color rgb="{_rgb(_lighter(accent, 0.55))}"/></dataBar>')
    for area in design.get("shades") or ():
        rule(area, "colorScale", f'><colorScale><cfvo type="min"/><cfvo type="max"/><color rgb="FFFFFFFF"/><color rgb="{_rgb(_lighter(accent, 0.5))}"/></colorScale>')
    return xml


def _lighter(colour: str, share: float) -> str:
    return "#" + "".join(f"{round(v + (255 - v) * share):02X}" for v in (int(_rgb(colour)[i:i + 2], 16) for i in (2, 4, 6)))


def _repeated(names: Sequence[str], design: Mapping[str, Mapping[str, Any]]) -> str:
    """On paper, the header stands on every page."""
    rows = "".join(f'<definedName name="_xlnm.Print_Titles" localSheetId="{i}">\'{escape(name)}\'!${design[name].get("header_row", 1)}:${design[name].get("header_row", 1)}</definedName>'
                   for i, name in enumerate(names) if name in design)
    return f"<definedNames>{rows}</definedNames>" if rows else ""


def _links(parts: Sequence[tuple[str, str, str]]) -> str:
    return (f'{_HEAD}<Relationships xmlns="{_PACK}/relationships">' + "".join(
        f'<Relationship Id="{i}" Type="{_REL}/{kind}" Target={quoteattr(target)}{" TargetMode=" + chr(34) + "External" + chr(34) if kind == "hyperlink" else ""}/>' for i, kind, target in parts)
        + "</Relationships>")


def _save(path: str | os.PathLike[str], files: Mapping[str, str]) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)


def _keep(path: str | os.PathLike[str], content: object) -> None:
    folder = Path(KEPT)
    folder.mkdir(exist_ok=True)
    name = re.sub(r"[\\/:]", "_", os.path.relpath(path)).lower()
    with open(folder / f"{name}.json", "w", encoding="utf-8") as file:
        json.dump(content, file)


def _calculated(sheets: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """What the formulas show, as far as it can be worked out here. Excel calculates again when it opens."""
    try:
        from formulas import Calc
    except ImportError:
        from core.build.formulas import Calc
    calc = Calc({name: dict(cells) for name, cells in sheets.items()})
    out: dict[str, dict[str, Any]] = {name: {} for name in sheets}
    for name, cells in sheets.items():
        for ref, value in cells.items():
            if isinstance(value, str) and value.startswith("=") and len(value) > 1:
                try:
                    out[name][ref] = calc.get(name, ref)
                except Exception:  # noqa: BLE001  the check reports it, and Excel may still know the function
                    pass
    return out


def _is_date(code: str) -> bool:
    return re.search(r"(?i)[dy]", re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", code)) is not None


_REF = re.compile(r'("[^"]*")|(?<![A-Za-z0-9_])(\$?)([A-Z]{1,3})(\$?)(\d{1,7})\b(?![(!])')


def _carried(formula: str, rows: int, columns: int) -> str:
    """A formula as it stands so many rows and columns further on. Excel writes it only once for a whole column."""
    def go(m: re.Match[str]) -> str:
        if m[1]:
            return m[0]
        column = m[3] if m[2] else _letters(max(1, _place(f"{m[3]}1")[1] + columns))
        return f"{m[2]}{column}{m[4]}{int(m[5]) if m[4] else max(1, int(m[5]) + rows)}"
    return _REF.sub(go, formula)


def read_xlsx(path: str | os.PathLike[str], formulas: bool = False) -> dict[str, dict[str, Any]]:
    """{"Sheet": {"A1": value}} with the shown values; dates as text like 2027-01-31. With ``formulas`` they stand as =B2*C2."""
    shared: dict[tuple[str, str], tuple[int, int, str]] = {}
    space = {"m": _MAIN}
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        texts = [] if "xl/sharedStrings.xml" not in names else [
            "".join(t.text or "" for t in item.iterfind(".//m:t", space))
            for item in ET.fromstring(archive.read("xl/sharedStrings.xml"))]
        dates: set[int] = set()
        if "xl/styles.xml" in names:
            root = ET.fromstring(archive.read("xl/styles.xml"))
            own = {int(f.get("numFmtId", 0)): f.get("formatCode", "") for f in root.iterfind("m:numFmts/m:numFmt", space)}
            for i, style in enumerate(root.iterfind("m:cellXfs/m:xf", space)):
                number = int(style.get("numFmtId", 0))
                if 14 <= number <= 17 or number == 22 or _is_date(own.get(number, "")):
                    dates.add(i)
        links = {r.get("Id"): r.get("Target", "") for r in ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))}
        book: dict[str, dict[str, Any]] = {}
        for sheet in ET.fromstring(archive.read("xl/workbook.xml")).iterfind("m:sheets/m:sheet", space):
            target = links[sheet.get(f"{{{_REL}}}id")].lstrip("/")
            cells = book.setdefault(sheet.get("name", ""), {})
            for c in ET.fromstring(archive.read(target if target.startswith("xl/") else f"xl/{target}")).iterfind(
                    ".//m:c", space):
                value, kind = c.find("m:v", space), c.get("t")
                told = c.find("m:f", space) if formulas else None
                if told is not None:
                    row, column = _place(c.get("r", "A1"))
                    key = (sheet.get("name", ""), told.get("si", ""))
                    if told.get("t") == "shared" and told.text:
                        shared[key] = row, column, told.text
                    if told.text:
                        cells[c.get("r", "")] = f"={told.text}"
                        continue
                    if key in shared:
                        first = shared[key]
                        cells[c.get("r", "")] = f"={_carried(first[2], row - first[0], column - first[1])}"
                        continue
                if kind == "inlineStr":
                    cells[c.get("r", "")] = "".join(t.text or "" for t in c.iterfind(".//m:t", space))
                elif value is None or value.text is None:
                    continue
                elif kind == "s":
                    cells[c.get("r", "")] = texts[int(value.text)]
                elif kind in ("str", "e"):
                    cells[c.get("r", "")] = value.text
                elif kind == "b":
                    cells[c.get("r", "")] = value.text == "1"
                else:
                    number = float(value.text)
                    if int(c.get("s", 0)) in dates and 0 < number < 2_900_000:
                        cells[c.get("r", "")] = (_START + timedelta(days=int(number))).isoformat()
                    else:
                        cells[c.get("r", "")] = int(number) if number.is_integer() else number
    return book


def read_table(path: str | os.PathLike[str], sheet: str | None = None) -> list[dict[str, Any]]:
    """The rows below the header in row 1, as dictionaries. Empty cells are ""."""
    book = read_xlsx(path)
    cells = book[sheet] if sheet is not None else next(iter(book.values()))
    places = {_place(ref): value for ref, value in cells.items()}
    head = {c: str(v).strip() for (r, c), v in places.items() if r == 1}
    last = max((r for r, _ in places), default=1)
    rows = [{name: places.get((r, c), "") for c, name in sorted(head.items())} for r in range(2, last + 1)]
    return [row for row in rows if any(v != "" for v in row.values())]


def read_docx(path: str | os.PathLike[str]) -> str:
    space = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    with zipfile.ZipFile(path) as archive:
        root = ET.fromstring(archive.read("word/document.xml"))
    return "\n".join("".join(t.text or "" for t in p.iterfind(".//w:t", space)) for p in root.iterfind(".//w:p", space))


def write_docx(path: str | os.PathLike[str], text: str) -> None:
    """A Word document. An empty line starts a paragraph, "# " and "## " start headings, **bold** is bold."""
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

    def runs(part: str) -> str:
        out = []
        for n, piece in enumerate(re.split(r"\*\*(.+?)\*\*", part)):
            for i, line in enumerate(piece.split("\n")):
                inner = ("<w:br/>" if i else "") + (f'<w:t xml:space="preserve">{_text(line)}</w:t>' if line else "")
                if inner:
                    out.append(f'<w:r>{"<w:rPr><w:b/></w:rPr>" if n % 2 else ""}{inner}</w:r>')
        return "".join(out)

    body = []
    for block in re.split(r"\n\s*\n", text.strip()):
        m = re.match(r"(#{1,2})\s+(.+)", block, re.S)
        look = "" if m is None else (f'<w:pPr><w:keepNext/></w:pPr><w:r><w:rPr><w:b/><w:color w:val="12355B"/>'
                                     f'<w:sz w:val="{32 if len(m[1]) == 1 else 26}"/></w:rPr><w:t '
                                     f'xml:space="preserve">{_text(m[2])}</w:t></w:r>')
        body.append(f"<w:p>{look or runs(block)}</w:p>")
    kind = "application/vnd.openxmlformats-officedocument.wordprocessingml"
    _save(path, {
        "[Content_Types].xml": f'{_HEAD}<Types xmlns="{_PACK}/content-types"><Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override '
        f'PartName="/word/document.xml" ContentType="{kind}.document.main+xml"/></Types>',
        "_rels/.rels": _links([("rId1", "officeDocument", "word/document.xml")]),
        "word/document.xml": f'{_HEAD}<w:document {w}><w:body>{"".join(body)}<w:sectPr><w:pgSz w:w="11906" '
        'w:h="16838"/><w:pgMar w:top="1417" w:right="1417" w:bottom="1134" w:left="1417" w:header="708" '
        'w:footer="708" w:gutter="0"/></w:sectPr></w:body></w:document>'})
    _keep(path, {"text": text})
