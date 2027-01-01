"""Writes a finished text as a Word document, directly and in one piece."""

import re
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from core.sheets import _BAD, _HEAD, free_name

_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
_STYLES = _HEAD + f"""<w:styles {_W}><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri"
w:hAnsi="Calibri" w:cs="Calibri"/><w:sz w:val="22"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr>
<w:spacing w:after="160" w:line="276" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/>
<w:pPr><w:keepNext/><w:spacing w:before="240" w:after="120"/><w:outlineLvl w:val="0"/></w:pPr><w:rPr><w:b/>
<w:color w:val="12355B"/><w:sz w:val="32"/></w:rPr></w:style><w:style w:type="paragraph" w:styleId="Heading2">
<w:name w:val="heading 2"/><w:basedOn w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:before="200"
w:after="80"/><w:outlineLvl w:val="1"/></w:pPr><w:rPr><w:b/><w:color w:val="12355B"/><w:sz w:val="26"/></w:rPr>
</w:style></w:styles>"""


def _run(text: str) -> str:
    """Text with **bold** parts and line breaks."""
    runs = []
    for number, part in enumerate(re.split(r"\*\*(.+?)\*\*", text)):
        for i, line in enumerate(part.split("\n")):
            inner = ("<w:br/>" if i else "") + (
                f'<w:t xml:space="preserve">{escape(_BAD.sub("", line))}</w:t>' if line else "")
            if inner:
                runs.append(f'<w:r>{"<w:rPr><w:b/></w:rPr>" if number % 2 else ""}{inner}</w:r>')
    return "".join(runs)


def write_document(text: str, path: Path) -> Path:
    """Paragraphs are separated by empty lines; "# " and "## " start headings."""
    path = free_name(path)
    body = []
    for block in re.split(r"\n\s*\n", text.strip()):
        heading = re.match(r"(#{1,2})\s+(.+)", block)
        style = f'<w:pPr><w:pStyle w:val="Heading{len(heading[1])}"/></w:pPr>' if heading else ""
        body.append(f"<w:p>{style}{_run(heading[2] if heading else block)}</w:p>")
    base = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    package = "http://schemas.openxmlformats.org/package/2006"
    kind = "application/vnd.openxmlformats-officedocument.wordprocessingml"
    files = {
        "[Content_Types].xml": f'{_HEAD}<Types xmlns="{package}/content-types"><Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override '
        f'PartName="/word/document.xml" ContentType="{kind}.document.main+xml"/><Override '
        f'PartName="/word/styles.xml" ContentType="{kind}.styles+xml"/></Types>',
        "_rels/.rels": f'{_HEAD}<Relationships xmlns="{package}/relationships"><Relationship Id="rId1" '
        f'Type="{base}/officeDocument" Target="word/document.xml"/></Relationships>',
        "word/_rels/document.xml.rels": f'{_HEAD}<Relationships xmlns="{package}/relationships">'
        f'<Relationship Id="rId1" Type="{base}/styles" Target="styles.xml"/></Relationships>',
        "word/styles.xml": _STYLES,
        "word/document.xml": f'{_HEAD}<w:document {_W}><w:body>{"".join(body)}<w:sectPr><w:pgSz '
        'w:w="11906" w:h="16838"/><w:pgMar w:top="1417" w:right="1417" w:bottom="1134" w:left="1417" '
        'w:header="708" w:footer="708" w:gutter="0"/></w:sectPr></w:body></w:document>'}
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "x", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return path
