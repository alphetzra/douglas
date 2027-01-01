"""Fetches the complete manual of a program and keeps it searchable on this PC.

Chrome does the downloading, without a window and with an empty profile that is deleted
afterwards. Douglas keeps its network lock. It stays on the site the user approved, follows its
robots.txt, stores text only, and treats that text as reference, never as instructions.
"""

import hashlib
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
from collections import Counter, deque
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urldefrag, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import config
from core.browser import GuestBrowser, is_readable_address
from core.privacy_guard import scrub

Fetch = Callable[[str], str]  # address -> HTML, empty if it could not be read


# --- One page ---------------------------------------------------------------
@dataclass(frozen=True)
class ManualPage:
    url: str
    title: str
    text: str
    links: tuple[str, ...] = ()


class _Reader(HTMLParser):
    _SKIP = frozenset({"script", "style", "noscript", "svg", "nav", "footer", "form", "template"})
    _BREAK = frozenset({"p", "li", "tr", "br", "div", "h1", "h2", "h3", "h4", "h5", "dt", "dd",
                        "pre", "table", "section", "article"})

    def __init__(self, url: str) -> None:
        super().__init__(convert_charrefs=True)
        self._url = url
        self._skipping: list[str] = []
        self._in_title = False
        self.title = ""
        self.parts: list[str] = []
        self.links: dict[str, None] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":  # also in menus: they often are the table of contents
            address = urldefrag(urljoin(self._url, (dict(attrs).get("href") or "").strip()))[0]
            if "?" not in address and is_readable_address(address):
                self.links[address] = None
        if tag in self._SKIP:
            self._skipping.append(tag)
        elif tag == "title" and not self._skipping:
            self._in_title = True
        elif tag in self._BREAK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self._skipping and tag == self._skipping[-1]:
            self._skipping.pop()
        elif tag == "title":
            self._in_title = False
        elif tag in self._BREAK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        elif not self._skipping:
            self.parts.append(data)


def read_html(url: str, html: str) -> ManualPage:
    reader = _Reader(url)
    reader.feed(html)
    lines = (" ".join(line.split()) for line in "".join(reader.parts).split("\n"))
    text = "\n".join(line for line in lines if line)
    return ManualPage(url, " ".join(reader.title.split())[:150], text, tuple(reader.links))


# --- The whole manual -------------------------------------------------------
class ChromeFetcher:
    """Reads pages with an invisible Chrome that knows nothing about the user."""

    def __init__(self) -> None:
        self._program = GuestBrowser._find_chrome()
        self._folder = Path(tempfile.mkdtemp(prefix="douglas_manual_"))
        self._number = 0

    def __enter__(self) -> "ChromeFetcher":
        return self

    def __exit__(self, *_: object) -> None:
        shutil.rmtree(self._folder, ignore_errors=True)

    def __call__(self, url: str) -> str:
        if not is_readable_address(url) and not url.endswith("/robots.txt"):
            return ""
        profile = tempfile.mkdtemp(dir=self._folder)
        try:
            done = subprocess.run(
                [self._program, "--headless=new", "--disable-gpu", "--no-first-run",
                 "--disable-extensions", "--disable-sync", "--disable-background-networking",
                 "--disable-component-update", "--mute-audio", f"--user-data-dir={profile}",
                 "--blink-settings=imagesEnabled=false", "--virtual-time-budget=2500", "--dump-dom", url],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=config.PAGE_TIMEOUT_S * 2, creationflags=0x08000000)
            return done.stdout[:config.MANUAL_PAGE_BYTES].decode("utf-8", "replace")
        except (subprocess.TimeoutExpired, OSError):
            return ""
        finally:
            shutil.rmtree(profile, ignore_errors=True)


def _rules(root: str, fetch: Fetch) -> RobotFileParser:
    parts = urlsplit(root)
    page = read_html(root, fetch(f"{parts.scheme}://{parts.netloc}/robots.txt"))
    _check_welcome(page)
    text = page.text
    rules = RobotFileParser()
    rules.parse(text.splitlines() if re.search(r"(?im)^\s*user-agent\s*:", text) else [])
    return rules


_MANUAL_FOLDER = re.compile(
    r"(?i)^(.*?/(?:manual|manuals|docs|documentation|help|kb|guide|user-?guide|handbook)/)")


def manual_folder(url: str) -> str:
    """The path below which the manual's pages lie, for any of its pages."""
    path = urlsplit(url).path or "/"
    if not path.endswith("/"):
        head, _, last = path.rpartition("/")
        path = f"{head}/" if "." in last else f"{path}/"
    whole = _MANUAL_FOLDER.match(path)
    return whole.group(1) if whole else path


def _is_about(page: ManualPage, name: str) -> bool:
    """Whether a page of a shared help site treats this program, not merely links to it."""
    if re.search(rf"(?i)\b{re.escape(name)}\b", f"{page.title} {urlsplit(page.url).path}"):
        return True
    text = page.text.lower()
    applies = text.find("applies to")
    return (applies >= 0 and name in text[applies:applies + 150]) or text.count(name) >= 6


def without_repeats(pages: Sequence[ManualPage]) -> list[ManualPage]:
    """Leave out menus and footers, which are the lines that most pages share."""
    if len(pages) < 8:
        return list(pages)
    counts = Counter(line for page in pages for line in set(page.text.split("\n")))
    common = {line for line, count in counts.items() if count > len(pages) * 0.3}
    cleaned = (replace(page, text="\n".join(
        line for line in page.text.split("\n") if line not in common)) for page in pages)
    return [page for page in cleaned if len(page.text) >= 150]


_REFUSAL = re.compile(r"(?i)request is blocked|access denied|unusual traffic|captcha|are you a robot|"
                      r"verify you are human|too many requests|403 forbidden")


class DownloadRefused(RuntimeError):
    """The site does not want automatic downloads. That is respected, never worked around."""


def _check_welcome(page: ManualPage) -> None:
    if len(page.text) < 1500 and _REFUSAL.search(f"{page.title} {page.text}"):
        raise DownloadRefused(f"{urlsplit(page.url).hostname} does not allow automatic downloads")


def download(root: str, app: str, fetch: Fetch, stop: Callable[[], bool],
             progress: Callable[[int, int], None] = lambda done, left: None,
             limit: int = config.MANUAL_PAGES) -> list[ManualPage]:
    """Every page of the manual that starts at ``root``.

    Pages below the starting address belong to it. Help sites that keep all programs in one
    place are followed too, but there a page must be about ``app``. Raises DownloadRefused.
    """
    host = urlsplit(root).hostname
    below = manual_folder(root)
    first = below.strip("/").split("/")[0]
    language = re.fullmatch(r"(?i)[a-z]{2}(?:-[a-z]{2,4})?", first)
    shared = f"/{first}/" if first and (language or below.count("/") > 2) else "/"
    name = re.sub(r"[\d.]+|\b(?:microsoft|adobe|google)\b", "", app.lower()).strip() or app.lower()
    rules = _rules(root, fetch)
    if not rules.can_fetch("Douglas", root):
        raise DownloadRefused(f"{host} does not allow automatic downloads")
    start = urljoin(root, below)
    waiting, seen = deque(dict.fromkeys((root, start))), {root, start}
    later: deque[str] = deque()
    pages: list[ManualPage] = []
    contents: set[str] = set()
    deadline = time.monotonic() + config.MANUAL_TIME_S
    with ThreadPoolExecutor(config.MANUAL_PARALLEL) as pool:
        while ((waiting or later) and len(pages) < limit and time.monotonic() < deadline
               and not stop()):
            if not waiting:
                waiting, later = later, waiting
            batch = [waiting.popleft() for _ in range(min(
                config.MANUAL_PARALLEL, len(waiting), limit - len(pages)))]
            for url, html in zip(batch, pool.map(fetch, batch)):
                page = read_html(url, html)
                _check_welcome(page)
                inside = urlsplit(url).path.startswith(below)
                about = inside or _is_about(page, name)
                digest = hashlib.sha256(page.text.encode()).hexdigest()
                if not about or (digest in contents and page.text):
                    continue
                contents.add(digest)
                if len(page.text) >= 200:
                    pages.append(page)
                for link in page.links:
                    parts = urlsplit(link)
                    if (link not in seen and parts.hostname == host
                            and parts.path.startswith((below, shared))
                            and rules.can_fetch("Douglas", link)):
                        seen.add(link)
                        # The manual's own chapters come before the rest of a help site.
                        (waiting if parts.path.startswith(below) else later).append(link)
            progress(len(pages), len(waiting) + len(later))
    return without_repeats(pages)


def read_files(folder: Path, app: str) -> list[ManualPage]:
    """Manuals the user saved as ``manuals/<program>...`` themselves."""
    words = re.findall(r"[a-z]{3,}", app.lower())
    pages: list[ManualPage] = []
    for file in sorted(folder.glob("*.*")) if folder.is_dir() and words else []:
        if words[0] not in file.stem.lower():
            continue
        kind = file.suffix.lower()
        if kind in (".html", ".htm"):
            page = read_html("", file.read_text(encoding="utf-8", errors="replace"))
            pages.append(ManualPage(file.name, page.title or file.stem, page.text))
        elif kind in (".txt", ".md"):
            pages.append(ManualPage(file.name, file.stem,
                                    file.read_text(encoding="utf-8", errors="replace")))
        elif kind == ".pdf":
            pages += _read_pdf(file)
    return [page for page in pages if len(page.text) >= 200]


def _read_pdf(file: Path) -> list[ManualPage]:
    try:
        from pypdf import PdfReader
        from pypdf.errors import PyPdfError
    except ImportError as error:
        raise ValueError(f"to read {file.name} I need the package pypdf (SETUP_AND_RUN.md, "
                         "How it learns a new app)") from error
    try:
        return [ManualPage(f"{file.name}, page {number}", f"{file.stem}, page {number}",
                           page.extract_text() or "")
                for number, page in enumerate(PdfReader(file).pages, start=1)]
    except (PyPdfError, OSError) as error:
        raise ValueError(f"{file.name} could not be read: {error}") from error


# --- Store and search -------------------------------------------------------
def passages(page: ManualPage, size: int = 1200) -> list[str]:
    """Pieces of about ``size`` characters that end between two lines."""
    pieces: list[str] = []
    current = ""
    for line in page.text.split("\n"):
        for part in (line[i:i + size] for i in range(0, len(line), size)):
            if current and len(current) + len(part) > size:
                pieces.append(current)
                current = ""
            current += part + "\n"
    if len(current) > 80 or not pieces:
        pieces.append(current)
    return pieces


GUIDES = "guides and videos"  # instead of an address, if there is no official manual


class ManualStore:
    """Complete manuals, cut into passages, with an index over every word."""

    def __init__(self, path: Path = config.MANUALS_DB) -> None:
        self._path = path
        with closing(self._connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS manuals (
                app TEXT PRIMARY KEY, source TEXT NOT NULL, pages INTEGER NOT NULL,
                fetched_on TEXT NOT NULL)""")
            db.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS passages USING fts5(
                app UNINDEXED, title, text, url UNINDEXED, tokenize = 'porter unicode61')""")

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._path)

    def save(self, app: str, source: str, pages: Sequence[ManualPage]) -> None:
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM passages WHERE app = ?", (app,))
            db.executemany("INSERT INTO passages VALUES (?, ?, ?, ?)",
                           [(app, page.title, scrub(piece), page.url)
                            for page in pages for piece in passages(page)])
            db.execute("INSERT OR REPLACE INTO manuals VALUES (?, ?, ?, ?)",
                       (app, source, len(pages), date.today().isoformat()))

    def pages(self, app: str) -> int:
        with closing(self._connect()) as db:
            row = db.execute("SELECT pages FROM manuals WHERE app = ?", (app,)).fetchone()
        return row[0] if row else 0

    def is_official(self, app: str) -> bool:
        """Whether what is here is the real manual and not what others wrote and said."""
        with closing(self._connect()) as db:
            row = db.execute("SELECT source FROM manuals WHERE app = ?", (app,)).fetchone()
        return row is not None and row[0] != GUIDES

    def search(self, app: str, words: str, limit: int) -> list[tuple[str, str]]:
        """The best (title, passage) pairs, at most two from the same page."""
        terms = dict.fromkeys(w for w in re.findall(r"\w{2,}", words.lower()) if w not in _COMMON)
        if not terms:
            return []
        query = " OR ".join(f'"{term}"' for term in list(terms)[:40])
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT title, text, url FROM passages WHERE passages MATCH ? AND app = ? "
                "ORDER BY bm25(passages, 0, 4.0, 1.0) LIMIT ?", (query, app, limit * 6)).fetchall()
        found: list[tuple[str, str]] = []
        used: dict[str, int] = {}
        for title, text, url in rows:
            if used.get(url, 0) < 2 and len(found) < limit:
                used[url] = used.get(url, 0) + 1
                found.append((title, text))
        return found

    def forget(self, app: str) -> int:
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM manuals WHERE app = ?", (app,))
            return db.execute("DELETE FROM passages WHERE app = ?", (app,)).rowcount


_COMMON = frozenset("""the and for with this that from into your you are can will its it is of to in on
an as at by or be if then use used using select click choose open press menu make want how do what
when all not my me so""".split())
