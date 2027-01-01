"""Writes real Excel workbooks directly: tables, formulas, links and charts, in an instant.

The format is written by hand, so no extra package is needed. Texts from the web are always stored
as text, never as formulas. An existing file is never replaced.
"""

import re
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Literal
from xml.sax.saxutils import escape, quoteattr

Kind = Literal["text", "number", "date", "link"]
Value = str | float | int | date | None
_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff\ud800-\udfff]")
_MAIN = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'


@dataclass(frozen=True)
class Column:
    name: str
    kind: Kind = "text"


@dataclass(frozen=True)
class Table:
    """A sheet with one filterable table."""

    name: str
    columns: Sequence[Column]
    rows: Sequence[Sequence[Value]]


@dataclass(frozen=True)
class Count:
    """A block of the overview: how often each value of a column occurs, with a chart."""

    title: str
    column: str
    values: Sequence[tuple[str, int]]
    inside: bool = False  # the cells hold several values, so the value is searched inside them


@dataclass(frozen=True)
class Workbook:
    title: str
    subtitle: str
    main: Table
    figures: Sequence[tuple[str, str, Value]] = ()  # label, formula, its present result
    counts: Sequence[Count] = ()
    findings: Sequence[str] = ()
    more: Sequence[Table] = ()
    notes: Sequence[str] = field(default_factory=tuple)


# Styles by number, as listed in _STYLES.
_PLAIN, _TITLE, _SUB, _HEADER, _WRAP, _DATE, _LINK, _BIG, _LABEL, _SECTION, _NUMBER = range(11)
_STYLES = _HEAD + f'''<styleSheet {_MAIN}><numFmts count="1"><numFmt numFmtId="164" formatCode="d mmm yyyy"/></numFmts>
<fonts count="8"><font><sz val="11"/><color rgb="FF1F2933"/><name val="Segoe UI"/></font>
<font><b/><sz val="20"/><color rgb="FF12355B"/><name val="Segoe UI Semibold"/></font>
<font><sz val="11"/><color rgb="FF6B7785"/><name val="Segoe UI"/></font>
<font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Segoe UI"/></font>
<font><u/><sz val="11"/><color rgb="FF0B63CE"/><name val="Segoe UI"/></font>
<font><b/><sz val="22"/><color rgb="FF12355B"/><name val="Segoe UI"/></font>
<font><sz val="10"/><color rgb="FF6B7785"/><name val="Segoe UI"/></font>
<font><b/><sz val="13"/><color rgb="FF12355B"/><name val="Segoe UI"/></font></fonts>
<fills count="4"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FF12355B"/></patternFill></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FFF1F5F9"/></patternFill></fill></fills>
<borders count="2"><border/><border><bottom style="thin"><color rgb="FFE3E8EE"/></bottom></border></borders>
<cellStyleXfs count="1"><xf/></cellStyleXfs><cellXfs count="11"><xf fontId="0"/>
<xf fontId="1" applyFont="1"/><xf fontId="2" applyFont="1"/>
<xf fontId="3" fillId="2" applyFont="1" applyFill="1" applyAlignment="1"><alignment vertical="center"/></xf>
<xf fontId="0" borderId="1" applyBorder="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>
<xf fontId="0" borderId="1" numFmtId="164" applyNumberFormat="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="top"/></xf>
<xf fontId="4" borderId="1" applyFont="1" applyBorder="1" applyAlignment="1"><alignment vertical="top"/></xf>
<xf fontId="5" fillId="3" applyFont="1" applyFill="1" applyAlignment="1"><alignment horizontal="left" vertical="center"/></xf>
<xf fontId="6" fillId="3" applyFont="1" applyFill="1" applyAlignment="1"><alignment horizontal="left"/></xf>
<xf fontId="7" applyFont="1"/>
<xf fontId="0" borderId="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="top"/></xf></cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'''


def letter(index: int) -> str:
    """0 -> A, 26 -> AA."""
    name = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        name = chr(65 + rest) + name
    return name


def _text(value: object) -> str:
    return escape(_BAD.sub("", str(value))[:32_000])


def _cell(place: str, value: Value, style: int = _PLAIN, formula: str = "") -> str:
    if value is None or value == "":
        return f'<c r="{place}" s="{style}"/>'
    if isinstance(value, date):
        value = (value - date(1899, 12, 30)).days
    if formula:
        kind = "" if isinstance(value, (int, float)) else ' t="str"'
        return f'<c r="{place}" s="{style}"{kind}><f>{escape(formula)}</f><v>{_text(value)}</v></c>'
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f'<c r="{place}" s="{style}"><v>{value}</v></c>'
    return (f'<c r="{place}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{_text(value)}</t>'
            "</is></c>")


def sheet_name(name: str) -> str:
    return re.sub(r"[\[\]:*?/\\']", " ", name).strip()[:31] or "Sheet"


def _width(column: Column, rows: Sequence[Sequence[Value]], index: int) -> float:
    if column.kind == "link":
        return 16
    if column.kind == "date":
        return 14
    longest = sorted(len(str(row[index] or "")) for row in rows) or [0]
    return min(max(longest[int(len(longest) * 0.9)] * 1.05 + 2, len(column.name) * 1.25 + 4), 58)


def _table_sheet(table: Table, number: int) -> tuple[str, str, str]:
    """XML of the sheet, of its links, and of its table."""
    names: list[str] = []
    for column in table.columns:  # Excel refuses two columns of the same name
        name = " ".join(column.name.split())[:80] or "Column"
        names.append(name if name.lower() not in map(str.lower, names) else f"{name} {len(names)}")
    last = letter(len(names) - 1)
    rows = [f'<row r="1" ht="26" customHeight="1">' + "".join(
        _cell(f"{letter(i)}1", name, _HEADER) for i, name in enumerate(names)) + "</row>"]
    links: list[str] = []
    places: list[str] = []
    for r, row in enumerate(table.rows, start=2):
        cells = []
        for i, (column, value) in enumerate(zip(table.columns, row)):
            place = f"{letter(i)}{r}"
            if column.kind == "link" and isinstance(value, str) and value.startswith("https://"):
                links.append(f'<Relationship Id="rId{len(links) + 10}" Type="{_REL}/hyperlink" '
                             f'Target={quoteattr(_BAD.sub("", value))} TargetMode="External"/>')
                places.append(f'<hyperlink ref="{place}" r:id="rId{len(links) + 9}"/>')
                cells.append(_cell(place, "Open posting" if "post" in column.name.lower() else "Open",
                                   _LINK))
            else:
                style = {"date": _DATE, "number": _NUMBER}.get(column.kind, _WRAP)
                cells.append(_cell(place, value, style))
        rows.append(f'<row r="{r}">{"".join(cells)}</row>')
    end = max(len(table.rows) + 1, 2)
    widths = "".join(f'<col min="{i + 1}" max="{i + 1}" customWidth="1" '
                     f'width="{_width(column, table.rows, i):.1f}"/>'
                     for i, column in enumerate(table.columns))
    sheet = (f'{_HEAD}<worksheet {_MAIN} xmlns:r="{_REL}"><sheetPr><pageSetUpPr fitToPage="1"/>'
             '</sheetPr><sheetViews><sheetView showGridLines="0" '
             'workbookViewId="0"><pane xSplit="1" ySplit="1" topLeftCell="B2" activePane="bottomRight" '
             f'state="frozen"/></sheetView></sheetViews><cols>{widths}</cols>'
             f'<sheetData>{"".join(rows)}</sheetData>'
             + (f'<hyperlinks>{"".join(places)}</hyperlinks>' if places else "")
             + '<pageSetup orientation="landscape" fitToHeight="0"/>'
             '<tableParts count="1"><tablePart r:id="rId1"/></tableParts></worksheet>')
    relations = (f'<Relationship Id="rId1" Type="{_REL}/table" Target="../tables/table{number}.xml"/>'
                 + "".join(links))
    columns = "".join(f'<tableColumn id="{i}" name={quoteattr(_BAD.sub("", name))}/>'
                      for i, name in enumerate(names, 1))
    definition = (f'{_HEAD}<table {_MAIN} id="{number}" name="Data{number}" displayName="Data{number}" '
                  f'ref="A1:{last}{end}"><autoFilter ref="A1:{last}{end}"/>'
                  f'<tableColumns count="{len(names)}">{columns}</tableColumns></table>')
    return sheet, relations, definition


def _chart(count: Count, first: int, sheet: str) -> str:
    """A calm bar chart, the largest value on top."""
    last = first + len(count.values) - 1
    where = f"'{sheet}'!"
    points = "".join(f'<c:pt idx="{i}"><c:v>{_text(name)}</c:v></c:pt>'
                     for i, (name, _) in enumerate(count.values))
    numbers = "".join(f'<c:pt idx="{i}"><c:v>{n}</c:v></c:pt>'
                      for i, (_, n) in enumerate(count.values))
    size = f'<c:ptCount val="{len(count.values)}"/>'
    font = ('<a:defRPr sz="{0}" b="{1}"><a:solidFill><a:srgbClr val="{2}"/></a:solidFill></a:defRPr>')
    text = f'<c:txPr><a:bodyPr/><a:p><a:pPr>{font.format(900, 0, "4A5663")}</a:pPr><a:endParaRPr/></a:p></c:txPr>'
    return (f'{_HEAD}<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><c:roundedCorners val="0"/>'
            f'<c:chart><c:title><c:tx><c:rich><a:bodyPr/><a:p><a:pPr>{font.format(1200, 1, "12355B")}'
            f'</a:pPr><a:r><a:rPr sz="1200" b="1"><a:solidFill><a:srgbClr val="12355B"/></a:solidFill>'
            f'</a:rPr><a:t>{_text(count.title)}</a:t></a:r></a:p></c:rich></c:tx><c:overlay val="0"/>'
            '</c:title><c:autoTitleDeleted val="0"/><c:plotArea><c:layout/><c:barChart>'
            '<c:barDir val="bar"/><c:grouping val="clustered"/><c:varyColors val="0"/><c:ser>'
            '<c:idx val="0"/><c:order val="0"/><c:spPr><a:solidFill><a:srgbClr val="2F6FB2"/>'
            '</a:solidFill></c:spPr><c:invertIfNegative val="0"/><c:dLbls>' + text +
            '<c:showLegendKey val="0"/><c:showVal val="1"/><c:showCatName val="0"/>'
            '<c:showSerName val="0"/><c:showPercent val="0"/><c:showBubbleSize val="0"/></c:dLbls>'
            f'<c:cat><c:strRef><c:f>{where}$A${first}:$A${last}</c:f><c:strCache>{size}{points}'
            f'</c:strCache></c:strRef></c:cat><c:val><c:numRef><c:f>{where}$B${first}:$B${last}</c:f>'
            f'<c:numCache><c:formatCode>General</c:formatCode>{size}{numbers}</c:numCache></c:numRef>'
            '</c:val></c:ser><c:gapWidth val="45"/><c:axId val="1"/><c:axId val="2"/></c:barChart>'
            '<c:catAx><c:axId val="1"/><c:scaling><c:orientation val="maxMin"/></c:scaling>'
            '<c:delete val="0"/><c:axPos val="l"/><c:numFmt formatCode="General" sourceLinked="0"/>'
            '<c:majorTickMark val="none"/><c:minorTickMark val="none"/><c:tickLblPos val="nextTo"/>'
            '<c:spPr><a:ln><a:noFill/></a:ln></c:spPr>' + text + '<c:crossAx val="2"/></c:catAx>'
            '<c:valAx><c:axId val="2"/><c:scaling><c:orientation val="minMax"/><c:min val="0"/>'
            '</c:scaling><c:delete val="1"/><c:axPos val="t"/><c:numFmt formatCode="0" sourceLinked="0"/>'
            '<c:majorTickMark val="none"/><c:minorTickMark val="none"/><c:tickLblPos val="none"/>'
            '<c:crossAx val="1"/></c:valAx></c:plotArea><c:plotVisOnly val="1"/></c:chart>'
            '<c:spPr><a:solidFill><a:srgbClr val="FFFFFF"/></a:solidFill><a:ln><a:solidFill>'
            '<a:srgbClr val="E3E8EE"/></a:solidFill></a:ln></c:spPr></c:chartSpace>')


def _overview(book: Workbook, sheet: str) -> tuple[str, list[str], str]:
    rows: dict[int, list[str]] = {1: [_cell("A1", book.title, _TITLE)],
                                  2: [_cell("A2", book.subtitle, _SUB)]}
    heights = {1: 34, 5: 34}
    for i, (label, formula, value) in enumerate(book.figures[:6]):
        rows.setdefault(4, []).append(_cell(f"{letter(i)}4", label, _LABEL))
        rows.setdefault(5, []).append(_cell(f"{letter(i)}5", value, _BIG, formula))
    line = 7
    if book.findings:
        rows[line] = [_cell(f"A{line}", "What stands out", _SECTION)]
        for finding in book.findings:
            line += 1
            rows[line] = [_cell(f"A{line}", f"•  {finding}")]
        line += 2
    charts, anchors = [], []
    for number, count in enumerate(book.counts):
        rows[line] = [_cell(f"A{line}", count.title, _SECTION)]
        first = line + 1
        for name, amount in count.values:
            line += 1
            quoted = count.column.replace("]", "']").replace("[", "'[").replace("#", "'#")
            rows[line] = [_cell(f"A{line}", name, _WRAP),
                          _cell(f"B{line}", amount, _NUMBER, f"COUNTIF(Data1[{quoted}]," + (
                              f'"*"&A{line}&"*")' if count.inside else f"A{line})"))]
        charts.append(_chart(count, first, sheet))
        height = max(len(count.values) + 2, 11)
        anchors.append(
            '<xdr:twoCellAnchor><xdr:from><xdr:col>2</xdr:col><xdr:colOff>200000</xdr:colOff>'
            f'<xdr:row>{first - 2}</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from><xdr:to><xdr:col>6'
            f'</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>{first - 2 + height}</xdr:row>'
            '<xdr:rowOff>0</xdr:rowOff></xdr:to><xdr:graphicFrame macro=""><xdr:nvGraphicFramePr>'
            f'<xdr:cNvPr id="{number + 2}" name="Chart {number + 1}"/><xdr:cNvGraphicFramePr/>'
            '</xdr:nvGraphicFramePr><xdr:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/></xdr:xfrm>'
            '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/chart">'
            '<c:chart xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" '
            f'r:id="rId{number + 1}"/></a:graphicData></a:graphic></xdr:graphicFrame><xdr:clientData/>'
            '</xdr:twoCellAnchor>')
        line = first - 1 + height + 1
    if book.notes:
        rows[line] = [_cell(f"A{line}", "Sources and method", _SECTION)]
        for note in book.notes:
            line += 1
            rows[line] = [_cell(f"A{line}", note, _SUB)]
    data = "".join(f'<row r="{r}"' + (f' ht="{heights[r]}" customHeight="1"' if r in heights else "")
                   + f'>{"".join(cells)}</row>' for r, cells in sorted(rows.items()))
    xml = (f'{_HEAD}<worksheet {_MAIN} xmlns:r="{_REL}"><sheetPr><pageSetUpPr fitToPage="1"/></sheetPr>'
           '<sheetViews><sheetView showGridLines="0" tabSelected="1" workbookViewId="0"/></sheetViews><cols><col min="1" max="1" width="38" '
           'customWidth="1"/><col min="2" max="6" width="25" customWidth="1"/></cols><sheetData>'
           f'{data}</sheetData><pageSetup orientation="portrait" fitToHeight="0"/>'
           + ('<drawing r:id="rId1"/>' if charts else "") + "</worksheet>")
    drawing = (f'{_HEAD}<xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/'
               'spreadsheetDrawing" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
               f'xmlns:r="{_REL}">{"".join(anchors)}</xdr:wsDr>')
    return xml, charts, drawing


def write_workbook(book: Workbook, path: Path) -> Path:
    """Write the workbook under a free name and return where it is."""
    path = free_name(path)
    tables = [book.main, *book.more]
    names = [sheet_name("Overview")]
    for table in tables:
        name = sheet_name(table.name)
        names.append(name if name not in names else sheet_name(f"{name[:27]} {len(names)}"))
    overview, charts, drawing = _overview(book, names[0])
    files = {"xl/styles.xml": _STYLES, "xl/worksheets/sheet1.xml": overview}
    kinds = {"xl/styles.xml": "spreadsheetml.styles", "xl/worksheets/sheet1.xml":
             "spreadsheetml.worksheet"}

    def relations(content: str) -> str:
        return (f'{_HEAD}<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
                f'relationships">{content}</Relationships>')

    if charts:
        files["xl/worksheets/_rels/sheet1.xml.rels"] = relations(
            f'<Relationship Id="rId1" Type="{_REL}/drawing" Target="../drawings/drawing1.xml"/>')
        files["xl/drawings/drawing1.xml"] = drawing
        kinds["xl/drawings/drawing1.xml"] = "drawing"
        files["xl/drawings/_rels/drawing1.xml.rels"] = relations("".join(
            f'<Relationship Id="rId{i}" Type="{_REL}/chart" Target="../charts/chart{i}.xml"/>'
            for i in range(1, len(charts) + 1)))
        for i, chart in enumerate(charts, 1):
            files[f"xl/charts/chart{i}.xml"] = chart
            kinds[f"xl/charts/chart{i}.xml"] = "drawingml.chart"
    for number, table in enumerate(tables, 1):
        sheet, links, definition = _table_sheet(table, number)
        place = f"xl/worksheets/sheet{number + 1}.xml"
        files[place], kinds[place] = sheet, "spreadsheetml.worksheet"
        files[f"xl/worksheets/_rels/sheet{number + 1}.xml.rels"] = relations(links)
        files[f"xl/tables/table{number}.xml"] = definition
        kinds[f"xl/tables/table{number}.xml"] = "spreadsheetml.table"
    count = len(names)
    files["xl/workbook.xml"] = (
        f'{_HEAD}<workbook {_MAIN} xmlns:r="{_REL}"><sheets>' + "".join(
            f'<sheet name={quoteattr(name)} sheetId="{i}" r:id="rId{i}"/>'
            for i, name in enumerate(names, 1)) + '</sheets><calcPr calcId="191029" '
        'fullCalcOnLoad="1"/></workbook>')
    files["xl/_rels/workbook.xml.rels"] = relations("".join(
        f'<Relationship Id="rId{i}" Type="{_REL}/worksheet" Target="worksheets/sheet{i}.xml"/>'
        for i in range(1, count + 1))
        + f'<Relationship Id="rId{count + 1}" Type="{_REL}/styles" Target="styles.xml"/>')
    files["_rels/.rels"] = relations(
        f'<Relationship Id="rId1" Type="{_REL}/officeDocument" Target="xl/workbook.xml"/>')
    base = "application/vnd.openxmlformats-officedocument."
    kinds["xl/workbook.xml"] = "spreadsheetml.sheet.main"
    files["[Content_Types].xml"] = (
        f'{_HEAD}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships'
        '+xml"/><Default Extension="xml" ContentType="application/xml"/>' + "".join(
            f'<Override PartName="/{name}" ContentType="{base}{kind}+xml"/>'
            for name, kind in kinds.items()) + "</Types>")
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "x", zipfile.ZIP_DEFLATED) as archive:
        for name in ("[Content_Types].xml", *(n for n in files if n != "[Content_Types].xml")):
            archive.writestr(name, files[name])
    return path


def free_name(path: Path) -> Path:
    """The path itself, or with a number if there is such a file already."""
    number, wanted = 2, path
    while path.exists():
        path = wanted.with_stem(f"{wanted.stem} {number}")
        number += 1
    return path
