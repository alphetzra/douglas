"""Gets the words out of files: PDF, Word, PowerPoint, Excel, mails, web pages, notes, tables, archives.

It runs as a helper of its own, because a damaged file can bring down whatever reads it. Windows' own readers do the
hard ones, so nothing has to be installed. The helper has no network and only ever reads.
"""

from core.airgap import strict_airgap_lock; strict_airgap_lock()  # noqa: E402,E702

import csv
import ctypes
import email
import email.policy
import io
import json
import re
import subprocess
import sys
import threading
import zipfile
import zlib
from collections.abc import Iterator
from ctypes import wintypes as w
from html import unescape
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

PICTURES = frozenset(".jpg .jpeg .png .webp .bmp .gif .tif .tiff".split())
PLAIN = frozenset(".txt .md .log .tex .srt .vtt .ini .yaml .yml .rst .r .rmd .py .sql .js .ts .css .java .c .cpp .h .cs .sh .ps1 .bat .xml .json .toml".split())
DOCUMENTS = frozenset(".pdf .docx .docm .doc .pptx .ppt .xlsx .xlsm .xls .odt .ods .odp .rtf .txt .md .html .htm .csv .tsv .eml .msg .ipynb .tex .rst".split())
READABLE = DOCUMENTS | PLAIN | PICTURES | {".zip"}
MOST = 400_000  # letters of one file


# --- Windows' own readers -------------------------------------------------------------
def _windows_text(path: Path) -> str:
    """What the search of Windows would read. PDF, old Office files, mails and whatever else has a reader."""
    import comtypes
    from comtypes import COMMETHOD, GUID

    class Chunk(ctypes.Structure):
        _fields_ = [("id", w.ULONG), ("space", ctypes.c_int), ("flags", ctypes.c_int), ("locale", w.ULONG), ("set", GUID), ("kind", w.ULONG), ("value", ctypes.c_void_p),
                    ("source", w.ULONG), ("start", w.ULONG), ("length", w.ULONG)]

    class Reader(comtypes.IUnknown):
        _iid_ = GUID("{89BCB740-6119-101A-BCB7-00DD010655AF}")
        _methods_ = [COMMETHOD([], ctypes.c_long, "Init", (["in"], w.ULONG), (["in"], w.ULONG), (["in"], ctypes.c_void_p), (["in"], ctypes.POINTER(w.ULONG))),
                     COMMETHOD([], ctypes.c_long, "GetChunk", (["in"], ctypes.c_void_p)),
                     COMMETHOD([], ctypes.c_long, "GetText", (["in"], ctypes.POINTER(w.ULONG)), (["in"], ctypes.c_void_p))]

    class WithStream(comtypes.IUnknown):
        _iid_ = GUID("{B824B49D-22AC-4161-AC8A-9916E8FA3F7F}")
        _methods_ = [COMMETHOD([], ctypes.c_long, "Initialize", (["in"], ctypes.c_void_p), (["in"], w.DWORD))]
    unknown = ctypes.POINTER(comtypes.IUnknown)
    if path.suffix.lower() == ".pdf":
        # From a copy in memory: a file that is only read must never stay locked for the user.
        open_stream = ctypes.WinDLL("shlwapi").SHCreateMemStream
        open_stream.argtypes, open_stream.restype = [ctypes.c_char_p, w.UINT], unknown
        raw = path.read_bytes()
        stream = open_stream(raw, len(raw)) if raw else None
        if not stream:
            return ""
        made = comtypes.CoCreateInstance(GUID("{6C337B26-3E38-4F98-813B-FBA18BAB64F5}"), comtypes.IUnknown, 1)
        if made.QueryInterface(WithStream).Initialize(ctypes.cast(stream, ctypes.c_void_p), 0) < 0:
            return ""
    else:
        load = ctypes.WinDLL("query").LoadIFilter
        load.argtypes, load.restype = [w.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(unknown)], ctypes.c_long
        made = unknown()
        if load(str(path), None, ctypes.byref(made)) < 0:
            return ""
    reader, flags = made.QueryInterface(Reader), w.ULONG()
    if reader.Init(0x3F, 0, None, ctypes.byref(flags)) < 0:
        return ""
    parts: list[str] = []
    length = 0
    while length < MOST:
        chunk = Chunk()
        code = reader.GetChunk(ctypes.byref(chunk)) & 0xFFFFFFFF
        if code & 0x80000000:
            if code in (0x80041708, 0x80041709, 0x8004170B):  # something inside that has no text
                continue
            break
        if not chunk.flags & 1:
            continue
        parts.append("\n" if chunk.space >= 2 else " ")
        while length < MOST:
            size, room = w.ULONG(8192), ctypes.create_unicode_buffer(8193)
            code = reader.GetText(ctypes.byref(size), room) & 0xFFFFFFFF
            if code & 0x80000000:
                break
            parts.append(room.value[:size.value])
            length += size.value
            if code == 0x41709:
                break
    return "".join(parts)


# --- The kinds that are read here ---------------------------------------------------------
def _office(path: Path, inside: str, paragraph: str, text: str) -> str:
    """Word and PowerPoint: every paragraph a line, every slide a page."""
    found = []
    with zipfile.ZipFile(path) as archive:
        names = [n for n in archive.namelist() if re.fullmatch(inside, n)]
        for name in sorted(names, key=lambda n: (len(n), n)):
            root = ET.fromstring(archive.read(name))
            found.append("\n".join(filter(None, ("".join(t.text or ("\t" if t.tag.endswith("tab") else "\n" if t.tag.endswith("}br") else "") for t in p.iter() if t.tag.endswith(text)) for p in root.iter() if p.tag.endswith(paragraph)))))
    return "\f".join(found)


def _workbook(path: Path) -> str:
    from core.build.office import _place, read_xlsx
    lines = []
    for sheet, cells in read_xlsx(path).items():
        rows: dict[int, dict[int, Any]] = {}
        for ref, value in cells.items():
            row, column = _place(ref)
            rows.setdefault(row, {})[column] = value
        lines.append(f"SHEET {sheet} ({len(rows)} rows)")
        lines += [" | ".join(str(v) for _, v in sorted(row.items())) for _, row in sorted(rows.items())[:1500]]
    return "\n".join(lines)


def _table(path: Path) -> str:
    text = _decoded(path.open("rb").read(3_000_000))
    try:
        kind = csv.Sniffer().sniff(text[:6000], ",;\t|")
    except csv.Error:
        return text
    rows = list(csv.reader(io.StringIO(text), kind))
    return f"TABLE with the columns: {', '.join(rows[0][:60]) if rows else ''}. About {path.stat().st_size * len(rows) // max(1, min(path.stat().st_size, 3_000_000))} rows.\n" + "\n".join(" | ".join(r) for r in rows[:1500])


def _page(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|head|nav|svg|noscript)\b.*?</\1>", " ", html)
    html = re.sub(r"(?i)<(?:br|/p|/div|/li|/tr|/h\d)\b[^>]*>", "\n", html)
    return unescape(re.sub(r"<[^>]+>", " ", html))


def _mail(raw: bytes) -> str:
    mail = email.message_from_bytes(raw, policy=email.policy.default)
    body = mail.get_body(("plain", "html"))
    text = body.get_content() if body is not None else ""
    names = [p.get_filename() for p in mail.iter_attachments() if p.get_filename()]
    return "\n".join([f"{h}: {mail.get(h, '')}" for h in ("From", "To", "Date", "Subject")] + ([f"Attachments: {', '.join(names)}"] if names else [])) + "\n\n" + (
        _page(text) if body is not None and body.get_content_type() == "text/html" else text)


def _notebook(path: Path) -> str:
    return "\n\n".join("".join(cell.get("source", [])) for cell in json.loads(path.read_text("utf-8")).get("cells", []))


def _decoded(raw: bytes) -> str:
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "replace")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def text_of(path: Path) -> str:
    """The words of a file, or nothing if it has none or cannot be read."""
    kind = path.suffix.lower()
    if kind in (".docx", ".docm"):
        text = _office(path, r"word/(?:document|footnotes|header\d*|footer\d*)\.xml", "}p", ("}t", "}tab", "}br"))  # type: ignore[arg-type]
    elif kind == ".pptx":
        text = _office(path, r"ppt/(?:slides|notesSlides)/\w+\d+\.xml", "}p", "}t")
    elif kind in (".xlsx", ".xlsm"):
        text = _workbook(path)
    elif kind in (".csv", ".tsv"):
        text = _table(path)
    elif kind in (".html", ".htm"):
        text = _page(_decoded(path.open("rb").read(6_000_000)))
    elif kind == ".eml":
        text = _mail(path.open("rb").read(30_000_000))
    elif kind == ".ipynb":
        text = _notebook(path)
    elif kind == ".zip":
        with zipfile.ZipFile(path) as archive:
            text = "ARCHIVE with: " + ", ".join(archive.namelist()[:300])
    elif kind in PLAIN:
        text = _decoded(path.open("rb").read(3_000_000))
    else:
        text = _windows_text(path)
    pages = text[:MOST].replace("\x00", " ").replace("\r\n", "\n").replace("\r", "\n").split("\f")
    pages = [re.sub(r"\n{3,}", "\n\n", re.sub(r"[^\S\n]+", " ", page)).strip() for page in pages]
    return "\f".join(pages).strip("\f\n ")


def scans(path: Path, most: int = 3) -> list[bytes]:
    """The page pictures of a scanned PDF that has no text. Only JPEG, which nearly every scanner writes."""
    raw = path.open("rb").read(60_000_000)
    found: list[bytes] = []
    for match in re.finditer(rb"stream\r?\n", raw):
        head = raw[max(0, match.start() - 600):match.start()]
        head = head[head.rfind(b" obj"):]
        if b"/DCTDecode" not in head:
            continue
        end = raw.find(b"endstream", match.end())
        data = raw[match.end():end]
        if b"/FlateDecode" in head:
            try:
                data = zlib.decompress(data)
            except zlib.error:
                continue
        if data[:2] == b"\xff\xd8" and len(data) > 15_000:
            found.append(data)
        if len(found) >= most:
            break
    return found


# --- The helper and the one who asks it -------------------------------------------------------
def _serve() -> None:
    import comtypes  # noqa: F401  starts the part of Windows that the readers need
    for line in sys.stdin.buffer:
        try:
            answer = {"text": text_of(Path(json.loads(line)))}
        except Exception as error:  # every file may be broken in its own way
            answer = {"text": "", "problem": type(error).__name__}
        sys.stdout.buffer.write(json.dumps(answer).encode() + b"\n")
        sys.stdout.buffer.flush()


class Reader:
    """Asks the helper. If a file hangs or kills it, that file counts as unreadable and a new helper starts."""

    def __init__(self, patience: float = 25.0) -> None:
        self._patience, self._helper, self._lock = patience, None, threading.Lock()  # type: ignore[var-annotated]

    def _start(self) -> Any:
        if self._helper is None or self._helper.poll() is not None:
            root = Path(__file__).resolve().parent.parent
            self._helper = subprocess.Popen([sys.executable, "-B", "-m", "core.filetext"], cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,  # noqa: S603
                                            stderr=subprocess.DEVNULL, creationflags=0x08000000 | 0x4000)
        return self._helper

    def read(self, path: Path) -> str:
        with self._lock:
            for _ in range(2):
                helper, late = self._start(), threading.Event()
                watch = threading.Timer(self._patience, lambda: (late.set(), helper.kill()))  # noqa: B023  used within this round
                watch.start()
                try:
                    helper.stdin.write(json.dumps(str(path)).encode() + b"\n")
                    helper.stdin.flush()
                    line = helper.stdout.readline()
                    if line:
                        return str(json.loads(line)["text"])
                except OSError:
                    pass  # it had ended before
                finally:
                    watch.cancel()
                # The helper is gone: by this file, or already by the one before. So one more try, but not for one that hangs.
                helper.kill()
                self._helper = None
                if late.is_set():
                    break
        return ""

    def close(self) -> None:
        with self._lock:
            if self._helper is not None:
                self._helper.kill()
                self._helper = None


def many(paths: list[Path], readers: list[Reader]) -> Iterator[tuple[Path, str]]:
    """Several at the same time, in the order given."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(len(readers)) as pool:
        yield from zip(paths, pool.map(lambda pair: readers[pair[0] % len(readers)].read(pair[1]), enumerate(paths)))


if __name__ == "__main__":
    _serve()
