"""Learns from videos without sitting through them: it reads every spoken word of them within seconds.

Everything happens in the same visible guest window as other web reading: no account, no sound, nothing pressed but
"more", "Show transcript" and the refusal of cookies. Only the name of the program and a topic go online.
"""

import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, quote_plus, urlsplit

from core.walker import _BUTTON, _INVOKE, _LINK, _TYPE, Walker

_LENGTH = re.compile(r"(?i)\s*((?:\d+ hours?,? ?)?(?:\d+ minutes?,? ?)?(?:\d+ seconds?)?)\s*$")
_UNIT = {"hour": 3600, "minute": 60, "second": 1}
_SPOKEN_TIME = re.compile(r"(?i)^(?:\d+ hours?,? ?)?(?:\d+ minutes?,? ?)?(?:\d+ seconds? )?(?=\S)")
_PANEL = "Transcript settings"


@dataclass(frozen=True)
class Video:
    title: str
    url: str
    seconds: int
    channel: str = ""


@dataclass(frozen=True)
class Moment:
    second: int
    words: str


def seconds_in(text: str) -> int:
    return sum(int(n) * _UNIT[unit.lower()] for n, unit in re.findall(r"(?i)(\d+) (hour|minute|second)s?", text))


def results(elements: list[tuple[int, str, str, str]]) -> list[Video]:
    """The videos on a page of results, each once, without the very short ones."""
    found: dict[str, Video] = {}
    for kind, name, address, _ in elements:
        number = parse_qs(urlsplit(address or "").query).get("v", [""])[0] if kind == _LINK and "/watch" in (address or "") else ""
        if not re.fullmatch(r"[\w-]{11}", number) or number in found:
            continue
        name = " ".join(name.split())
        length = _LENGTH.search(name)
        seconds = seconds_in(length[1]) if length and length[1] else 0
        if seconds:
            found[number] = Video(name[:length.start()].strip(), f"https://www.youtube.com/watch?v={number}", seconds)  # type: ignore[union-attr]
    return list(found.values())


def worth_it(videos: list[Video], app: str, most: int, seen: set[str]) -> list[Video]:
    """Real lessons about this program, in an order that reads well: neither clips nor whole courses first."""
    words = [w for w in re.findall(r"\w{2,}", app.lower()) if w not in ("microsoft", "google", "adobe", "the", "app")] or [app.lower()]
    fitting = [v for v in videos if 120 <= v.seconds <= 4 * 3600 and v.url not in seen and any(w in v.title.lower() for w in words)]
    return sorted(fitting, key=lambda v: (not 240 <= v.seconds <= 2700, videos.index(v)))[:most]


def spoken(elements: list[tuple[int, str, str, str]]) -> list[Moment]:
    """The transcript beside the video: every line is a button, such as "18 seconds jump around this video"."""
    begin = next((i for i, (_, name, _, _) in enumerate(elements) if name == _PANEL), None)
    found: list[Moment] = []
    for kind, name, _, _ in elements[begin:] if begin is not None else ():
        time_ = _SPOKEN_TIME.match(name) if kind == _BUTTON else None
        if time_ is None or not time_[0]:
            continue
        at, words = seconds_in(time_[0]), " ".join(name[time_.end():].split())
        if found and at < found[-1].second:
            break  # the comments below have times as well
        if words:
            found.append(Moment(at, words))
    return found if len(found) >= 5 else []


class VideoWalker(Walker):
    """One silent guest window for videos."""

    def _launch(self, url: str) -> None:
        import subprocess
        subprocess.Popen(  # noqa: S603
            [self._program, "--guest", f"--user-data-dir={self._profile}", "--no-first-run", "--no-default-browser-check", "--mute-audio", "--lang=en-US",
             "--force-renderer-accessibility", "--disable-sync", "--disable-features=Translate,CalculateNativeWinOcclusion",
             "--disable-backgrounding-occluded-windows", "--window-size=1300,950", url],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def find(self, words: str) -> list[Video]:
        self.visit(f"https://www.youtube.com/results?search_query={quote_plus(words)}&hl=en", 1, search=True)
        self._say_no()
        return results(self._seen())

    def _say_no(self) -> bool:
        """The notice about cookies covers everything. Only its refusal is ever pressed."""
        if not any(re.match(r"(?i)before you continue", name) for _, name, _, _ in self._seen()):
            return False
        refused = self._press(r"reject all|reject the use of cookies.*", 1.5)
        time.sleep(1.5 if refused else 0)
        return refused

    def _seen(self) -> list[tuple[int, str, str, str]]:
        try:
            document = self._document()
            return self._elements(document) if document is not None else []
        except Exception:  # COM errors while the page is changing
            return []

    def words_of(self, video: Video) -> list[Moment]:
        """What is said in a video, or nothing if it has no transcript."""
        sheet = self.visit(video.url + "&hl=en", 0, search=True)
        if sheet.trouble or self._should_stop():
            return []
        self._say_no()
        if not self._press(r"(?:\.\.\.|…)?\s*more", 6.0):
            return []
        for patience in (1.5, 2.5, 3.5):  # pressed before the page is ready it does nothing
            time.sleep(patience)
            if not self._press("show transcript", 2.0) or self._should_stop():
                return []
            time.sleep(patience)
            before = -1
            for _ in range(8):
                seen = self._seen()
                found = spoken(seen)
                if found and len(found) == before:
                    return found
                before = len(found)
                if not any(name == _PANEL for _, name, _, _ in seen) and not found and _ > 1:
                    break
                time.sleep(0.6)
        return []

    def _press(self, name: str, patience: float = 0.0) -> bool:
        """One button of the page by its name, without the mouse."""
        uia: Any = self._desktop.uia
        until = time.monotonic() + patience
        while True:
            try:
                document = self._document()
                found = document.FindAll(4, uia.CreatePropertyCondition(_TYPE, _BUTTON))
                for i in range(min(found.Length, 1500)):
                    element = found.GetElement(i)
                    if re.fullmatch(rf"(?i)\s*(?:{name})\s*", element.CurrentName or ""):
                        pattern = element.GetCurrentPattern(_INVOKE)
                        if pattern:
                            from comtypes.gen.UIAutomationClient import IUIAutomationInvokePattern
                            pattern.QueryInterface(IUIAutomationInvokePattern).Invoke()
                            time.sleep(0.6)
                            return True
            except Exception:  # noqa: BLE001 - COM errors while the page is changing
                pass
            if time.monotonic() >= until or self._should_stop():
                return False
            time.sleep(0.3)


def as_text(moments: list[Moment], size: int = 2400) -> list[str]:
    """What was said, in pieces that hold a whole thought."""
    parts, now = [], ""
    for moment in moments:
        now = f"{now} {moment.words}".strip()
        if len(now) >= size:
            parts.append(now)
            now = ""
    return parts + ([now] if len(now) > 200 or not parts and now else [])
