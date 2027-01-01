"""Walks through websites in a visible Chrome guest window and reads them, as a person would.

Douglas opens pages, scrolls, and refuses cookies. It presses nothing else, types nothing, and has none of the
user's accounts. If a site asks for a proof of being human or refuses, the walker says so and leaves it alone.
"""

import ctypes
import re
import shutil
import subprocess
import tempfile
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urldefrag, urlsplit

import config
from core.browser import GuestBrowser, Page, is_readable_address

_TEXT, _LINK, _IMAGE, _BUTTON, _CELL = 50020, 50005, 50006, 50000, 50029
_NAME, _TYPE, _VALUE, _ROLE = 30005, 30003, 30045, 30101
_CURRENCY = re.compile(r"(?i)^(?:CHF|EUR|USD|GBP|€|\$|£|Fr\.?)$")
_INVOKE, _SCROLL = 10000, 10004
# Only the choice that gives away the least. There is no list for "accept": Douglas never does that.
_NO_COOKIES = re.compile(
    r"(?i)^\W*(?:(?:alle[ns]? )?(?:optionale[ns]? |unnötige[ns]? )?(?:cookies )?(?:ablehnen|verweigern)|nur (?:das |die )?(?:nötigste|notwendige[ns]?|"
    r"erforderliche[ns]?|essenzielle[ns]?|technisch notwendige[ns]?)(?: cookies)?(?: (?:akzeptieren|zulassen|erlauben|verwenden))?|"
    r"(?:weiter|fortfahren) ohne (?:zustimmung|einwilligung|zu akzeptieren)|"
    r"(?:reject|decline|refuse|deny)(?: all| optional| non-essential| additional)?(?: cookies)?|"
    r"(?:only |use |accept |allow )*(?:necessary|essential|required)(?: cookies)?(?: only)?|continue without (?:accepting|agreeing|consent)|"
    r"(?:tout |tous )?refuser(?: tout| tous)?(?: les cookies)?|continuer sans accepter|"
    r"rifiuta(?: tutt[oi])?(?: i cookie)?|(?:continua|prosegui) senza accettare|solo (?:i )?(?:cookie )?necessari)\W*$")
_HUMAN = re.compile(r"(?i)captcha|are you (?:a )?(?:human|robot)|(?:not|kein|kein[ea]?) (?:a )?robot(?:er)?|verify (?:that )?you|bestätigen? sie,? dass sie|"
                    r"checking your browser|unusual traffic|ungewöhnlichen datenverkehr|sicherheitsüberprüfung|security check|"
                    r"zeichen ein,? die sie|characters you see|non sono un robot|je ne suis pas un robot")
_REFUSED = re.compile(r"(?i)access (?:to this page |has been )?(?:is )?(?:denied|blocked)|zugriff (?:verweigert|gesperrt|nicht möglich)|error 403|403 forbidden|"
                      r"your ip|ihre ip-adresse|request blocked|automated access")
# Addresses that do something instead of showing something.
_ACTS = re.compile(r"(?i)(?:^|[/?&=_-])(?:cart|basket|warenkorb|checkout|kasse|log-?(?:in|out)|sign-?(?:in|out|up)|anmelden|abmelden|register|"
                   r"registrieren|account|konto|wish-?list|merkliste|delete|remove|unsubscribe|buy-?now|order|bestellen|subscribe|newsletter|vote|"
                   r"add-?to)(?:$|[/?&=_.-])")


@dataclass
class Sheet:
    """A page in reading order. Links carry a number, so that a model can name them exactly."""

    url: str
    title: str = ""
    lines: list[str] = field(default_factory=list)
    links: dict[int, tuple[str, str]] = field(default_factory=dict)  # number: words, address
    trouble: str = ""  # "human" or "refused"

    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    @property
    def plain(self) -> str:
        """Without the numbers, to check what is really written there."""
        return re.sub(r"(?m)^\[\d+\] ", "", self.text)

    def parts(self, size: int) -> list[str]:
        """The page in pieces, cut between lines."""
        found, part, length = [], [], 0
        for line in self.lines:
            if length + len(line) > size and part:
                found.append("\n".join(part))
                part, length = part[-2:], sum(map(len, part[-2:]))
            part.append(line)
            length += len(line) + 1
        return found + (["\n".join(part)] if part else [])


def is_harmless(url: str) -> bool:
    return is_readable_address(url) and not _ACTS.search(f"{urlsplit(url).path}?{urlsplit(url).query}")


def _short(address: str) -> str:
    """Shops hang long tracking codes on their addresses; the page is the same without them."""
    address = urldefrag(address)[0]
    return address if len(address) < 200 else address.split("?")[0]


def compose(url: str, title: str, elements: list[tuple[int, str, str, str]]) -> Sheet:
    """From the elements of a page (kind, name, address, role) to lines without the clutter that repeats."""
    sheet = Sheet(url, title)
    numbers: dict[str, int] = {}
    before, waiting = "", ""
    row: list[str] = []  # the cells of the table row that is being read
    link, cell = 0, ""
    table: set[str] = set()

    def end_row() -> None:
        nonlocal row, link, cell
        if sum(c != "-" for c in row) > 1:
            sheet.lines.append((f"[{link}] " if link else "") + " | ".join(row))
            table.add(sheet.lines[-1])
        elif row and row[0] != "-":
            sheet.lines.append((f"[{link}] " if link else "") + row[0])
        row, link, cell = [], 0, ""

    for kind, name, address, role in elements:
        name = " ".join(name.replace("\ufffc", " ").split())
        if kind == _CELL:
            if role == "row":
                end_row()
            elif role in ("gridcell", "rowheader", "columnheader", "cell") and len(name) < 220:
                row.append(re.sub(r"\s*\[(?:\d+|[a-z]|Nb \d+)\]", "", name) or "-")
                cell += f" {name}"
            else:
                end_row()  # a frame for the layout, not a table
            before = ""
            continue
        if row and (not name or name in cell):  # what stands inside the cell
            address = _short(address) if kind == _LINK else ""
            if kind == _LINK and not link and len(name) > 1 and is_harmless(address):
                link = numbers.setdefault(address, len(numbers) + 1)
                sheet.links[link] = name[:160], address
            continue
        end_row()
        if not name or (kind == _BUTTON and (not re.search(r"\d", name) or len(name) > 60)):
            continue
        if _CURRENCY.match(name):  # some pages keep it apart from its number
            waiting = name
            continue
        name, waiting = f"{waiting} {name}".strip() if re.match(r"\d", name) else name, ""
        address = _short(address) if kind == _LINK else ""
        if kind == _LINK and len(name) > 1 and is_harmless(address):
            if address not in numbers:
                numbers[address] = len(numbers) + 1
                sheet.links[numbers[address]] = name[:160], address
            line = f"[{numbers[address]}] {name[:320]}"
        else:
            line = name[:300]
        bare = re.sub(r"^\[\d+\] ", "", line)
        if bare == before or (len(bare) > 3 and not re.match(r"[\d.,'’%-]+$", bare) and bare in before):  # the text inside a link or a picture's name comes again as text
            continue
        if len(before) > 3 and not re.match(r"[\d.,'’%-]+$", before) and before in bare and sheet.lines and not sheet.lines[-1].startswith("["):
            sheet.lines.pop()
        sheet.lines.append(line)
        before = bare
    end_row()
    often = Counter(line for line in sheet.lines if not re.search(r"\d", line))
    joined: list[str] = []
    for line in (line for line in sheet.lines if often[line] < 6):
        # The cells of a table, or the words of a price tag: together they are one line.
        if joined and not line.startswith("[") and not joined[-1].startswith("[") and not {line, joined[-1]} & table and len(line) < 60 and len(joined[-1]) < 140 \
                and len(joined[-1].rsplit(" | ", 1)[-1]) < 60:
            joined[-1] += f" | {line}"
        else:
            joined.append(line)
    sheet.lines = joined
    text = sheet.plain[:6000]
    if len(sheet.plain) < 2500:
        sheet.trouble = "human" if _HUMAN.search(f"{title} {text}") else "refused" if _REFUSED.search(f"{title} {text}") else ""
    return sheet


class Walker(GuestBrowser):
    """One visible window with an empty profile of its own, so the user's Chrome is never touched."""

    def __enter__(self) -> "Walker":
        super().__enter__()
        for old in Path(tempfile.gettempdir()).glob("douglas_walk_*"):  # left behind when Douglas was ended in the middle
            if time.time() - old.stat().st_mtime > 3600:
                shutil.rmtree(old, ignore_errors=True)
        self._profile = tempfile.mkdtemp(prefix="douglas_walk_")
        self.visited: list[str] = []
        return self

    def __exit__(self, *problem: object) -> None:
        super().__exit__(*problem)
        for _ in range(8):  # Chrome needs a moment to let go of its files
            shutil.rmtree(self._profile, ignore_errors=True)
            if not Path(self._profile).exists():
                break
            time.sleep(0.25)

    def _launch(self, url: str) -> None:
        subprocess.Popen(
            [self._program, "--guest", f"--user-data-dir={self._profile}", "--no-first-run", "--no-default-browser-check",
             "--force-renderer-accessibility", "--disable-sync", "--disable-features=Translate,CalculateNativeWinOcclusion",
             "--disable-backgrounding-occluded-windows", "--window-size=1300,950", url],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def visit(self, url: str, scrolls: int = 2, search: bool = False) -> Sheet:
        """Open a page, refuse cookies, scroll down for what loads late, and read all of it."""
        if not search and not is_harmless(url):
            return Sheet(url, trouble="refused")
        self._launch(url)
        self.visited.append(url)
        wanted = ".".join((urlsplit(url).hostname or "").split(".")[-2:])
        deadline = time.monotonic() + config.PAGE_TIMEOUT_S * 1.5
        sheet, length, asked = Sheet(url), -1, 0
        while time.monotonic() < deadline and not self._should_stop():
            time.sleep(0.4)
            if self._window is not None and not ctypes.WinDLL("user32").IsWindow(ctypes.c_void_p(self._window)):
                self._window = None  # somebody has closed it; the page opened in a new one
            if self._window is None:
                new = self._chrome_windows() - self._existing
                if not new:
                    continue
                self._window = new.pop()
                self._require_guest(self._window)
            seen = self._sheet(wanted)
            if seen is None:
                continue
            if asked < 2 and self._refuse_cookies():
                asked += 1
                length = -1
                continue
            sheet = seen
            if len(seen.text) == length and length > 250:
                if scrolls <= 0 or seen.trouble:
                    break
                self._scroll_down(scrolls)
                scrolls -= 1
                length = -1
                deadline = max(deadline, time.monotonic() + 3)
                continue
            length = len(seen.text)
        return sheet

    def look_again(self, sheet: Sheet) -> Sheet:
        """The same page once more, after the user has helped."""
        wanted = ".".join((urlsplit(sheet.url).hostname or "").split(".")[-2:])
        return self._sheet(wanted) or sheet

    def as_page(self, words: str) -> Page:
        """A web search in the same window."""
        sheet = self.visit(config.SEARCH_URL + quote_plus(words), 0, search=True)
        return Page(sheet.url, sheet.text, [sheet.links[n] for n in sheet.links])

    # Reading, without mouse and keyboard
    def _document(self) -> Any:
        uia: Any = self._desktop.uia
        root = uia.ElementFromHandle(self._window)
        documents = root.FindAll(4, uia.CreatePropertyCondition(_TYPE, self._DOCUMENT))
        best, size = None, -1
        for i in range(documents.Length):
            element = documents.GetElement(i)
            box = element.CurrentBoundingRectangle
            area = max(0, box.right - box.left) * max(0, box.bottom - box.top)
            if (element.GetCurrentPropertyValue(_VALUE) or "").startswith("https://") and area > size:
                best, size = element, area
        return best

    def _elements(self, document: Any) -> list[tuple[int, str, str, str]]:
        uia: Any = self._desktop.uia
        cache = uia.CreateCacheRequest()
        for wish in (_NAME, _TYPE, _VALUE, _ROLE):
            cache.AddProperty(wish)
        condition = uia.CreatePropertyCondition(_TYPE, _TEXT)
        for kind in (_LINK, _IMAGE, _BUTTON, _CELL):
            condition = uia.CreateOrCondition(condition, uia.CreatePropertyCondition(_TYPE, kind))
        found = document.FindAllBuildCache(4, condition, cache)
        elements = []
        for i in range(min(found.Length, 12_000)):
            element = found.GetElement(i)
            kind = element.CachedControlType
            elements.append((kind, element.CachedName or "", (element.GetCachedPropertyValue(_VALUE) or "") if kind == _LINK else "",
                             str(element.GetCachedPropertyValue(_ROLE) or "") if kind == _CELL else ""))
        return elements

    def _sheet(self, wanted: str) -> Sheet | None:
        try:
            document = self._document()
            if document is None:
                return None
            url = document.GetCurrentPropertyValue(_VALUE) or ""
            if not (urlsplit(url).hostname or "").endswith(wanted):
                return None
            return compose(url, document.CurrentName or "", self._elements(document))
        except Exception:  # COM errors while the page is still changing
            return None

    def _refuse_cookies(self) -> bool:
        uia: Any = self._desktop.uia
        try:
            root = uia.ElementFromHandle(self._window)
            kinds = uia.CreateOrCondition(uia.CreatePropertyCondition(_TYPE, _BUTTON), uia.CreatePropertyCondition(_TYPE, _LINK))
            found = root.FindAll(4, kinds)
            for i in range(min(found.Length, 1500)):
                element = found.GetElement(i)
                if _NO_COOKIES.match(element.CurrentName or ""):
                    pattern = element.GetCurrentPattern(_INVOKE)
                    if pattern:
                        from comtypes.gen.UIAutomationClient import IUIAutomationInvokePattern
                        pattern.QueryInterface(IUIAutomationInvokePattern).Invoke()
                        time.sleep(0.8)
                        return True
        except Exception:
            return False
        return False

    def _scroll_down(self, left: int) -> None:
        try:
            from comtypes.gen.UIAutomationClient import IUIAutomationScrollPattern
            pattern = self._document().GetCurrentPattern(_SCROLL)
            if pattern:
                pattern.QueryInterface(IUIAutomationScrollPattern).SetScrollPercent(-1, 60 if left > 1 else 100)
                time.sleep(0.9)
        except Exception:
            time.sleep(0.2)
