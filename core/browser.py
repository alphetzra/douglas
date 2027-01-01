"""Reads public web pages through a Chrome guest window, never through Douglas itself.

Douglas keeps its network lock: Chrome, a separate program, does the browsing. The
guest window has none of the user's accounts, cookies or history. Pages are only
read through the accessibility tree. Nothing in them is ever clicked or typed.
"""

import os
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urlsplit

import config
from core.airgap import SecurityError
from core.screen_som import WindowsDesktop


class BrowserUnavailable(RuntimeError):
    """Pages cannot be read here; the message says why."""


@dataclass(frozen=True)
class Page:
    url: str
    text: str
    links: list[tuple[str, str]] = field(default_factory=list)  # (label, address)


_SKIPPED_SITES = ("duckduckgo.", "youtube.", "youtu.be", "reddit.", "facebook.", "instagram.",
                  "pinterest.", "tiktok.", "twitter.", "x.com", "linkedin.")
_FILE = re.compile(r"\.(?!html?$|php$|aspx?$)[a-z0-9]{2,5}$", re.IGNORECASE)


def is_readable_address(url: str) -> bool:
    """Only ordinary public https pages: no downloads, local hosts or credentials."""
    try:
        parts = urlsplit(url)
        host, port = parts.hostname or "", parts.port
    except ValueError:
        return False
    return (parts.scheme == "https" and port is None and parts.username is None
            and re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,}", host) is not None
            and not host.endswith((".local", ".internal", ".localhost"))
            and not any(host.startswith(s) or f".{s}" in host for s in _SKIPPED_SITES)
            and not _FILE.search(parts.path) and len(url) < 500
            and not any(c.isspace() or c in "\"'<>" for c in url))


class GuestBrowser:
    """One temporary guest window. Use as a context manager so it always closes."""

    _DOCUMENT, _LINK, _VALUE, _TEXT_PATTERN = 50030, 50005, 30045, 10014

    def __init__(self, desktop: WindowsDesktop, should_stop: Callable[[], bool]) -> None:
        self._desktop = desktop
        self._should_stop = should_stop
        self._window: int | None = None
        self._existing: set[int] = set()
        self._previous = 0

    def __enter__(self) -> "GuestBrowser":
        if not self._desktop.has_accessibility:
            raise BrowserUnavailable("Windows accessibility is not available")
        self._program = self._find_chrome()
        self._existing = self._chrome_windows()
        self._previous = self._desktop.active_window().handle
        return self

    def __exit__(self, *_: object) -> None:
        if self._window is not None:
            self._desktop.close_window(self._window)
            self._window = None
        self._desktop.activate(self._previous)

    @staticmethod
    def _find_chrome() -> str:
        for root in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData"):
            path = Path(os.environ.get(root, "")) / "Google/Chrome/Application/chrome.exe"
            if path.is_file():
                return str(path)
        raise BrowserUnavailable("Google Chrome is not installed")

    def _chrome_windows(self) -> set[int]:
        return {handle for name, handle in self._desktop.app_windows() if name == "chrome"}

    def search(self, words: str) -> Page:
        return self._open(config.SEARCH_URL + quote_plus(words))

    def pictures(self, words: str) -> Any:
        """What a picture search shows, as one picture of the window. Only for looking: nothing is saved."""
        from core.winpic import picture_of_window
        self._open(f"{config.SEARCH_URL}{quote_plus(words)}&iax=images&ia=images")
        if self._window is not None:  # its own guest window, made larger so that more can be seen at once
            import ctypes
            ctypes.WinDLL("user32").SetWindowPos(ctypes.c_void_p(self._window), None, 40, 20, 1500, 1180, 0x0014)
        last, same = b"", 0
        for _ in range(12):  # until the small pictures have come
            if self._window is None or self._should_stop():
                return None
            time.sleep(0.4)
            image = picture_of_window(self._window)
            if image is None:
                continue
            now = image.resize((64, 48)).tobytes()
            same = same + 1 if sum(abs(a - b) for a, b in zip(now, last)) < 9000 and last else 0
            last = now
            if same >= 2:
                break
        return image

    def read(self, url: str) -> Page:
        if not is_readable_address(url):
            raise SecurityError(f"Address not allowed: {url[:80]}")
        return self._open(url)

    def _open(self, url: str) -> Page:
        subprocess.Popen([self._program, "--guest", url], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        wanted = (urlsplit(url).hostname or "").removeprefix("www.")
        deadline = time.monotonic() + config.PAGE_TIMEOUT_S
        length = -1
        best = Page(url, "")
        while time.monotonic() < deadline and not self._should_stop():
            time.sleep(0.5)
            if self._window is None:
                new = self._chrome_windows() - self._existing
                if not new:
                    continue
                self._window = new.pop()
                self._require_guest(self._window)
            page = self._read_window(self._window)
            if page is None or not (urlsplit(page.url).hostname or "").endswith(wanted):
                continue
            best = page
            if len(page.text) > 300 and len(page.text) == length:
                break  # finished loading
            length = len(page.text)
        return best

    def _require_guest(self, window: int) -> None:
        """Refuse to go on in a window that carries the user's own profile."""
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            if any(re.search(r"(?i)\b(?:guest|gast)\b", label)
                   for label in self._desktop.button_labels(window)):
                return
            time.sleep(0.3)
        raise BrowserUnavailable("Chrome did not open a guest window")

    def _read_window(self, window: int) -> Page | None:
        uia: Any = self._desktop.uia
        try:
            from comtypes.gen.UIAutomationClient import IUIAutomationTextPattern

            root = uia.ElementFromHandle(window)
            documents = root.FindAll(4, uia.CreatePropertyCondition(30003, self._DOCUMENT))
            best: tuple[str, str, Any] = ("", "", None)
            for index in range(documents.Length):
                element = documents.GetElement(index)
                pattern = element.GetCurrentPattern(self._TEXT_PATTERN)
                if not pattern:
                    continue
                text = pattern.QueryInterface(IUIAutomationTextPattern).DocumentRange.GetText(
                    config.PAGE_MAX_CHARS)
                if len(text) > len(best[1]):
                    best = (element.GetCurrentPropertyValue(self._VALUE) or "", text, element)
            url, text, document = best
            if document is None:
                return None
            found = document.FindAll(4, uia.CreatePropertyCondition(30003, self._LINK))
            links: dict[str, str] = {}
            for index in range(min(found.Length, 150)):
                link = found.GetElement(index)
                address = link.GetCurrentPropertyValue(self._VALUE) or ""
                if address not in links and is_readable_address(address):
                    links[address] = link.CurrentName or ""
            return Page(url, text, [(label, address) for address, label in links.items()])
        except Exception:  # COM errors while the page is still changing
            return None
