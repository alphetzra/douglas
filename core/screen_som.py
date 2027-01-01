"""Screen capture, OS accessibility trees and Set-of-Mark annotation.

All coordinates called "native" are physical pixels in the virtual desktop,
so monitors left of or above the primary one have negative coordinates.
"""

import base64
import ctypes
import io
import math
import os
import re
import shutil
import subprocess
import time
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import config
from core import privacy_guard
from core.app_map import Command, CommandReader
from core.apps import InstalledApp
from core.privacy_guard import Rect
from core.windows_pages import PAGES

OVERLAY_TITLE = "Douglas overlay"
TASKBAR_ROLE = "TaskbarButton"
TEXT_ROLE = "Text"
OLD_MARK = " (old)"
ENDINGS_NOTE = ("(File endings such as .txt are hidden on this PC. That is normal: a file shown as "
                "'report' keeps its ending by itself.)")
NOTHING_SELECTED = "(Nothing is selected in the list yet.)"
LIST_NOTE = "(A list here holds more than is visible: use choose with the name you need.)"
KEYPAD_NOTE = ("(This app has a number pad: enter the whole sum with one type_text, "
               "such as 12*3, then press_key enter.)")


# --- Data -------------------------------------------------------------------
@dataclass(frozen=True)
class WindowInfo:
    handle: int
    title: str
    process: str  # lower case, without extension
    rect: Rect


@dataclass(frozen=True)
class Control:
    label: str
    role: str
    rect: Rect  # native
    state: str = ""  # exact, from the system: "on", "selected", "contains 'x'"


@dataclass(frozen=True)
class Tag:
    center_x: int
    center_y: int
    label: str
    role: str
    state: str = ""


@dataclass(frozen=True)
class ScreenGeometry:
    """Maps between one monitor, the downscaled image and 0-1000 coordinates."""

    left: int
    top: int
    width: int
    height: int
    image_width: int
    image_height: int

    @classmethod
    def fit(
        cls, left: int, top: int, width: int, height: int,
        max_size: tuple[int, int] = config.VLM_MAX_SIZE,
    ) -> "ScreenGeometry":
        if width <= 0 or height <= 0:
            raise ValueError("Monitor dimensions must be positive")
        scale = min(max_size[0] / width, max_size[1] / height, 1.0)
        return cls(left, top, width, height,
                   max(1, round(width * scale)), max(1, round(height * scale)))

    def normalized_to_native(self, x: float, y: float) -> tuple[int, int]:
        if not (0 <= x <= 1000 and 0 <= y <= 1000):
            raise ValueError(f"Normalized coordinates out of range: ({x}, {y})")
        return (self.left + min(int(x * self.width / 1000), self.width - 1),
                self.top + min(int(y * self.height / 1000), self.height - 1))

    def native_to_image(self, x: float, y: float) -> tuple[int, int]:
        return (round((x - self.left) * self.image_width / self.width),
                round((y - self.top) * self.image_height / self.height))

    def rect_to_image(self, rect: Rect) -> Rect:
        return (*self.native_to_image(rect[0], rect[1]),
                *self.native_to_image(rect[2], rect[3]))

    def clip(self, rect: Rect) -> Rect | None:
        left, top = max(rect[0], self.left), max(rect[1], self.top)
        right = min(rect[2], self.left + self.width)
        bottom = min(rect[3], self.top + self.height)
        return (left, top, right, bottom) if right > left and bottom > top else None


@dataclass(frozen=True)
class Fingerprint:
    """A tiny grayscale copy of the active window, kept in memory to spot changes.

    Other windows are left out: a video playing next to it is not a reaction.
    """

    SIZE = (320, 180)

    window: int
    pixels: bytes

    @classmethod
    def of(cls, window: WindowInfo, native: Image.Image, area: Rect | None = None
           ) -> "Fingerprint":
        """``area`` is the active window inside ``native``, in its pixels."""
        small = native.resize(cls.SIZE, Image.Resampling.BOX).convert("L")
        if area is not None:
            x, y = cls.SIZE[0] / native.width, cls.SIZE[1] / native.height
            small = small.crop((int(area[0] * x), int(area[1] * y),
                                math.ceil(area[2] * x), math.ceil(area[3] * y)))
        return cls(window.handle, small.tobytes())

    def changed_cells(self, other: "Fingerprint") -> int:
        """Number of cells that differ; every cell if another window is active."""
        if self.window != other.window or len(self.pixels) != len(other.pixels):
            return max(1, len(self.pixels))
        a = np.frombuffer(self.pixels, np.uint8).astype(np.int16)
        b = np.frombuffer(other.pixels, np.uint8).astype(np.int16)
        return int(np.count_nonzero(np.abs(a - b) > 4))


@dataclass
class Frame:
    """One observation: what the VLM sees and how to act on it."""

    image: Image.Image
    geometry: ScreenGeometry
    window: WindowInfo
    tags: dict[int, Tag] = field(default_factory=dict)
    tag_rects: dict[int, Rect] = field(default_factory=dict)
    fingerprint: Fingerprint | None = None
    apps: list[str] = field(default_factory=list)  # program names of open windows
    texts: list[str] = field(default_factory=list)  # plain text in the active window
    details: dict[str, str] = field(default_factory=dict)  # what list entries say when opened
    picture: Image.Image | None = None  # the active window alone, without badges
    without: tuple[str, ...] = ()  # actions that make no sense for this task
    earlier: str = ""  # the last requests and what was done for them
    expert_way: str = ""  # how a professional reaches the goal in this program

    def changes_since(self, before: "Frame") -> list[str]:
        """What is new in the same window, in words a step can be judged by."""
        if before.window.handle != self.window.handle:
            return [f"window '{self.window.title[:60]}' is now in front"]
        moved = ([f"the window title is now '{privacy_guard.scrub(self.window.title)[:60]}'"]
                 if before.window.title != self.window.title else [])
        known = {fact.replace(OLD_MARK, "") for fact in before._facts()}
        facts = moved + [fact for fact in self._facts() if fact not in known]
        return [*self._drawn_since(before), *facts][:config.MAX_CHANGES]

    def _drawn_since(self, before: "Frame") -> list[str]:
        """Where the picture changed outside of the controls, such as on a drawing."""
        if before.image.size != self.image.size:
            return []
        now, then = (np.asarray(frame.image.convert("L"), dtype=np.int16) for frame in (self, before))
        changed = np.abs(now - then) > 28
        height, width = changed.shape
        area = self.geometry.clip(self.window.rect)
        if area is None:
            return []
        inside = np.zeros_like(changed)
        left, top, right, bottom = self.geometry.rect_to_image(area)
        inside[max(top, 0):bottom, max(left, 0):right] = True
        for frame in (self, before):  # what happens on a control is told by its name and state
            for number, rect in frame.tag_rects.items():
                x0, y0, x1, y1 = self.geometry.rect_to_image(rect)
                if (x1 - x0) * (y1 - y0) < 0.1 * width * height:
                    inside[max(y0 - 2, 0):y1 + 2, max(x0 - 2, 0):x1 + 2] = False
        rows, columns = np.nonzero(changed & inside)
        if rows.size < config.DRAWN_PIXELS:
            return []
        x0, x1 = (int(np.percentile(columns, q)) * 1000 // width for q in (0.5, 99.5))
        y0, y1 = (int(np.percentile(rows, q)) * 1000 // height for q in (0.5, 99.5))
        return [f"the picture changed between x {x0} to {x1} and y {y0} to {y1}, so your step had an "
                "effect: look at what is there now"]

    def mark_old_texts(self, before: "Frame") -> None:
        """Label texts the last step did not touch, so an old error is not taken for a new one."""
        if before.window.handle == self.window.handle:
            old = {text.removesuffix(OLD_MARK) for text in before.texts}
            self.texts = [text + OLD_MARK if text in old else text for text in self.texts]

    def _facts(self) -> list[str]:
        controls = [f"{tag.role} '{tag.label[:50]}'" + (f" is {tag.state}" if tag.state else "")
                    for tag in self.tags.values() if tag.role != TASKBAR_ROLE]
        return [f"text '{text}'" for text in self.texts] + controls

    def encode(self) -> str:
        buffer = io.BytesIO()
        privacy_guard.strip_metadata(self.image).save(buffer, format="PNG", compress_level=1)
        return base64.b64encode(buffer.getvalue()).decode("ascii")

    def tag_list(self) -> str:
        def place(tag: Tag) -> str:
            g = self.geometry
            return (f"{(tag.center_x - g.left) * 1000 // g.width},"
                    f"{(tag.center_y - g.top) * 1000 // g.height}")

        return "\n".join(
            f"[{tag_id}] {tag.role}: {tag.label[:60] or '(no label)'}"
            + (f" ({tag.state})" if tag.state else "") + f" at {place(tag)}"
            for tag_id, tag in self.tags.items())


# --- Set-of-Mark ------------------------------------------------------------
_BADGE_COLORS = ("#FFE600", "#00F0FF", "#FF9DFF", "#7CFF5B", "#FFB057")


def _center_inside(rect: Rect, areas: Sequence[Rect]) -> bool:
    x, y = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
    return any(a[0] <= x < a[2] and a[1] <= y < a[3] for a in areas)


def build_tags(
    controls: Sequence[Control], geometry: ScreenGeometry,
    hidden: Sequence[Rect] = (), limit: int = config.MAX_TAGS,
) -> tuple[dict[int, Tag], dict[int, Rect]]:
    """Number the visible controls in reading order, starting at 1.

    A crowded window is cut off at ``limit``, but never at the expense of the taskbar. Buttons and
    fields stay; what goes first are entries that repeat, such as empty boxes or colour dots.
    """
    visible: dict[Rect, Control] = {}
    for control in controls:
        rect = geometry.clip(control.rect)
        if rect is None or rect[2] - rect[0] < 6 or rect[3] - rect[1] < 6:
            continue
        if _center_inside(rect, hidden):
            continue
        known = visible.get(rect)
        if known is None or (not known.label and control.label):
            visible[rect] = control
    ordered = sorted(visible.items(), key=lambda item: (item[0][1] // 12, item[0][0]))
    taskbar = [item for item in ordered if item[1].role == TASKBAR_ROLE][:limit]
    others = [item for item in ordered if item[1].role != TASKBAR_ROLE]
    room = limit - len(taskbar)
    if len(others) > room:
        alike = Counter((control.role, control.label) for _, control in others)

        def importance(item: tuple[Rect, Control]) -> int:
            control = item[1]
            if control.role not in ("ListItem", "TreeItem", "Hyperlink"):
                return 0
            return 1 if control.label and alike[control.role, control.label] < 2 else 2

        kept = {rect for rect, _ in sorted(others, key=importance)[:room]}  # keeps their order
        others = [item for item in others if item[0] in kept]
    ordered = others[:room] + taskbar
    tags: dict[int, Tag] = {}
    rects: dict[int, Rect] = {}
    for tag_id, (rect, control) in enumerate(ordered, start=1):
        x = (rect[0] + rect[2]) // 2
        if control.role == "ListItem" and rect[2] - rect[0] > 5 * (rect[3] - rect[1]):
            x = min(x, rect[0] + 90)  # on the name of a wide row, not on another column
        tags[tag_id] = Tag(x, (rect[1] + rect[3]) // 2,
                           control.label, control.role, control.state)
        rects[tag_id] = rect
    return tags, rects


_DIGITS = (
    frozenset("0123456789"),
    frozenset("zero one two three four five six seven eight nine".split()),
    frozenset("null eins zwei drei vier fünf sechs sieben acht neun".split()),
)


_SCROLL_PARTS = frozenset({"line up", "line down", "page up", "page down"})


def endings_hidden() -> bool:
    """Whether File Explorer hides file endings, which is the Windows default."""
    if not config.IS_WINDOWS:
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows"
                            r"\CurrentVersion\Explorer\Advanced") as key:
            return bool(winreg.QueryValueEx(key, "HideFileExt")[0])
    except OSError:
        return True


def without_distractions(controls: Sequence[Control]) -> tuple[list[Control], list[str]]:
    """Leave out controls that have an exact alternative, and name that alternative."""
    notes: list[str] = []
    kept = [c for c in controls if c.role != "Button" or c.label.lower() not in _SCROLL_PARTS]
    if len(kept) < len(controls):
        notes.append(LIST_NOTE)
    items = [c for c in kept if c.role == "ListItem"]
    # The columns of File Explorer look like fields inside every entry. Only a field that is
    # being edited, such as a new folder's name, is real.
    kept = [c for c in kept if c.role != "Edit" or "focused" in c.state
            or not any(_center_inside(c.rect, [item.rect]) for item in items)]
    if items and not any("selected" in item.state for item in items):
        notes.append(NOTHING_SELECTED)
    kept, keypad = _without_keypad(kept)
    if keypad:
        notes.append(KEYPAD_NOTE)
    return kept, notes


def _without_keypad(controls: Sequence[Control]) -> tuple[list[Control], bool]:
    """On-screen number keys: typing is exact, picking small keys is not."""
    labels = {c.label.lower() for c in controls if c.role == "Button"}
    digits = next((names for names in _DIGITS if len(names & labels) >= 9), None)
    if digits is None:
        return list(controls), False
    return [c for c in controls if c.role != "Button" or c.label.lower() not in digits], True


def plain_texts(controls: Sequence[Control], hidden: Sequence[Rect] = ()) -> list[str]:
    """Texts that no badge already mentions, such as messages, errors and results."""
    labels = {c.label for c in controls if c.role != TEXT_ROLE}
    texts = [c.label for c in controls if c.role == TEXT_ROLE and len(c.label) > 1
             and c.label not in labels and not _center_inside(c.rect, hidden)]
    return [privacy_guard.scrub(text)[:100]
            for text in dict.fromkeys(texts)][:config.MAX_TEXTS]


def draw_tags(
    image: Image.Image, geometry: ScreenGeometry, rects: dict[int, Rect]
) -> Image.Image:
    """Return a copy of the downscaled image with boxes and [n] badges."""
    annotated = image.copy()
    draw = ImageDraw.Draw(annotated)
    font = ImageFont.load_default(size=13)
    placed: list[Rect] = []
    for tag_id, native in rects.items():
        color = _BADGE_COLORS[tag_id % len(_BADGE_COLORS)]
        left, top, right, bottom = geometry.rect_to_image(native)
        draw.rectangle((left, top, max(left, right - 1), max(top, bottom - 1)), outline=color)
        text = f"[{tag_id}]"
        width, height = int(draw.textlength(text, font=font)) + 4, 15
        # Prefer just above the control so its own text stays readable.
        options = ((left, top - height), (left, bottom), (right - width, top - height),
                   (right, top), (left - width, top), (left, top))
        badge: Rect = (0, 0, 0, 0)
        for x, y in options:
            x = min(max(0, x), max(0, annotated.width - width))
            y = min(max(0, y), max(0, annotated.height - height))
            badge = (x, y, x + width, y + height)
            if not any(badge[0] < p[2] and p[0] < badge[2] and badge[1] < p[3] and p[1] < badge[3]
                       for p in placed):
                break
        placed.append(badge)
        draw.rectangle(badge, fill="black", outline=color)
        draw.text((badge[0] + 2, badge[1]), text, fill=color, font=font)
    return annotated


_CLOCK = re.compile(r"(?i)^\s*(\d{1,2})(?:\s*[:.h]\s*(\d{2}))?\s*(?:(a|p)\.?\s*m\.?|uhr)?\s*$")


def clock_time(text: str) -> int | None:
    """Minutes since midnight if ``text`` is nothing but a time of day."""
    match = _CLOCK.match(text)
    if match is None or (match[2] is None and match[3] is None):
        return None  # a bare number may be anything
    hour, minute, half = int(match[1]), int(match[2] or 0), (match[3] or "").lower()
    if half:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if half == "p" else 0)
    return hour * 60 + minute if hour < 24 and minute < 60 else None


# --- Platform backends ------------------------------------------------------
class Desktop(Protocol):
    def active_window(self) -> WindowInfo: ...
    def sensitive_rects(self) -> list[Rect]: ...
    def controls(self, window: WindowInfo) -> list[Control]: ...
    def taskbar(self) -> list[Control]: ...
    def running_apps(self) -> list[str]: ...
    def switch_to(self, app: str) -> bool: ...
    def installed_apps(self) -> list[InstalledApp]: ...
    def launch(self, app: InstalledApp) -> None: ...
    def open_settings(self, page: str) -> None: ...
    def canvas(self, window: WindowInfo) -> Rect | None: ...
    def labels_at(self, x: int, y: int) -> list[str]: ...
    def field_value(self, x: int, y: int) -> str | None: ...
    def choose(self, window: WindowInfo, option: str, at: tuple[int, int] | None) -> str: ...
    def folder_of(self, window: WindowInfo) -> Path | None: ...
    def read_commands(self, window: WindowInfo, stop: Callable[[], bool]) -> list[Command]: ...
    def run_command(self, window: WindowInfo, command: Command) -> None: ...
    def read_entries(self, window: WindowInfo, points: Sequence[tuple[int, int]],
                     stop: Callable[[], bool],
                     click: Callable[[int, int], None] | None = None) -> list[str]: ...
    def focused_labels(self) -> list[str]: ...
    def minimize(self, window: WindowInfo) -> None: ...
    def restore(self, window: WindowInfo) -> None: ...


def enable_dpi_awareness() -> None:
    """Make every Win32 API report physical pixels. Call before GUI imports."""
    if not config.IS_WINDOWS:
        return
    user32 = ctypes.WinDLL("user32")
    user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    if not user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):  # per monitor v2
        ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)


class WindowsDesktop:
    """Win32 windows plus UI Automation (batched, cached queries)."""

    ROLES: dict[int, str] = {
        50000: "Button", 50002: "CheckBox", 50003: "ComboBox", 50004: "Edit",
        50005: "Hyperlink", 50007: "ListItem", 50011: "MenuItem",
        50013: "RadioButton", 50019: "TabItem", 50024: "TreeItem",
        50031: "SplitButton",
    }
    _CONTAINERS = frozenset({50030, 50032, 50033})  # Document, Window, Pane
    _ACTIVATED_BY_ENTER = frozenset({50000, 50004, 50005, 50011, 50031})
    _NAME, _TYPE, _RECT, _OFFSCREEN, _ENABLED = 30005, 30003, 30001, 30022, 30010
    _TEXT = 50020
    _FOCUSED, _PASSWORD, _HAS_VALUE, _VALUE = 30008, 30019, 30043, 30045
    _READ_ONLY = 30046
    _SELECTED, _TOGGLED, _EXPANDED = 30079, 30086, 30070
    _OPTIONS = (50007, 50024, 50013, 50019, 50011)  # list, tree, radio, tab, menu items

    def __init__(self) -> None:
        from ctypes import wintypes as w

        self._w = w
        self._user32 = ctypes.WinDLL("user32")
        self._kernel32 = ctypes.WinDLL("kernel32")
        self._dwmapi = ctypes.WinDLL("dwmapi")
        u, k = self._user32, self._kernel32
        self._enum_proc = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        u.GetForegroundWindow.restype = w.HWND
        u.GetWindowTextLengthW.argtypes = [w.HWND]
        u.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
        u.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
        u.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
        u.EnumWindows.argtypes = [self._enum_proc, w.LPARAM]
        u.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
        u.SetForegroundWindow.argtypes = [w.HWND]
        for name in ("IsWindowVisible", "IsIconic", "IsWindow"):
            getattr(u, name).argtypes = [w.HWND]
        k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        k.OpenProcess.restype = w.HANDLE
        k.CloseHandle.argtypes = [w.HANDLE]
        k.QueryFullProcessImageNameW.argtypes = [
            w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
        self._dwmapi.DwmGetWindowAttribute.argtypes = [
            w.HWND, w.DWORD, ctypes.c_void_p, w.DWORD]
        self._uia: Any = None
        self._cache: Any = None
        self._queried: set[int] = set()
        self._xaml: dict[int, bool] = {}  # process -> whether its lists may be endless
        self._connect_uia()

    def _connect_uia(self) -> None:
        try:
            import uiautomation as auto
        except (ImportError, OSError):
            return  # pure vision mode
        # The library can log UI text to a file; nothing here may touch disk.
        auto.Logger.SetLogFile(os.devnull)
        try:
            client = auto.uiautomation._AutomationClient.instance()
            uia, core = client.IUIAutomation, client.UIAutomationCore
            try:  # keep a frozen target application from freezing the agent
                timeouts = uia.QueryInterface(core.IUIAutomation2)
                timeouts.ConnectionTimeout = 2000
                timeouts.TransactionTimeout = 3000
            except Exception:  # pre-Windows 8 interface; defaults still apply
                pass
            cache = uia.CreateCacheRequest()
            for prop in (self._NAME, self._TYPE, self._RECT, self._OFFSCREEN, self._ENABLED,
                         self._FOCUSED, self._PASSWORD, self._HAS_VALUE, self._VALUE,
                         self._READ_ONLY, self._SELECTED, self._TOGGLED, self._EXPANDED):
                cache.AddProperty(prop)
        except Exception:
            return  # accessibility service unavailable: pure vision mode
        self._uia, self._cache = uia, cache

    @property
    def has_accessibility(self) -> bool:
        return self._uia is not None

    # Windows
    def _pid(self, handle: int) -> int:
        pid = self._w.DWORD()
        self._user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
        return pid.value

    def _process_name(self, pid: int) -> str:
        handle = self._kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return "unknown"
        try:
            size = self._w.DWORD(1024)
            buffer = ctypes.create_unicode_buffer(size.value)
            if not self._kernel32.QueryFullProcessImageNameW(
                    handle, 0, buffer, ctypes.byref(size)):
                return "unknown"
            return Path(buffer.value).stem.lower()
        finally:
            self._kernel32.CloseHandle(handle)

    def _title(self, handle: int) -> str:
        buffer = ctypes.create_unicode_buffer(self._user32.GetWindowTextLengthW(handle) + 1)
        self._user32.GetWindowTextW(handle, buffer, len(buffer))
        return buffer.value

    def _rect(self, handle: int) -> Rect:
        rect = self._w.RECT()
        # Extended frame bounds exclude the invisible resize border.
        if self._dwmapi.DwmGetWindowAttribute(handle, 9, ctypes.byref(rect), ctypes.sizeof(rect)):
            self._user32.GetWindowRect(handle, ctypes.byref(rect))
        return rect.left, rect.top, rect.right, rect.bottom

    def active_window(self) -> WindowInfo:
        handle = self._user32.GetForegroundWindow() or 0
        if not handle:
            return WindowInfo(0, "", "unknown", (0, 0, 0, 0))
        return WindowInfo(handle, self._title(handle),
                          self._process_name(self._pid(handle)), self._rect(handle))

    def _visible_windows(self) -> list[int]:
        found: list[int] = []

        def visit(handle: int, _: int) -> bool:
            cloaked = self._w.DWORD()
            self._dwmapi.DwmGetWindowAttribute(handle, 14, ctypes.byref(cloaked), 4)
            if (self._user32.IsWindowVisible(handle) and not self._user32.IsIconic(handle)
                    and not cloaked.value):
                found.append(handle)
            return True

        self._user32.EnumWindows(self._enum_proc(visit), 0)
        return found

    def app_windows(self) -> list[tuple[str, int]]:
        """(program, window) of every normal window, front to back, minimised included."""
        found: list[tuple[str, int]] = []
        self._user32.GetWindowLongW.argtypes = [self._w.HWND, ctypes.c_int]

        def visit(handle: int, _: int) -> bool:
            title = self._title(handle)
            cloaked = self._w.DWORD()
            self._dwmapi.DwmGetWindowAttribute(handle, 14, ctypes.byref(cloaked), 4)
            tool_window = self._user32.GetWindowLongW(handle, -20) & 0x80
            if (self._user32.IsWindowVisible(handle) and title and not cloaked.value
                    and not tool_window and title not in ("Program Manager", OVERLAY_TITLE)
                    and not privacy_guard.blocked_keyword(title)):
                name = self._process_name(self._pid(handle))
                # Store apps such as Settings all share one host program.
                found.append((title.lower() if name == "applicationframehost" else name, handle))
            return True

        self._user32.EnumWindows(self._enum_proc(visit), 0)
        return [item for item in found if item[0] not in ("unknown", "textinputhost")]

    def running_apps(self) -> list[str]:
        return list(dict.fromkeys(name for name, _ in self.app_windows()))

    def switch_to(self, app: str) -> bool:
        """Bring the most recently used window of a running program to the front."""
        wanted = app.strip().lower().removesuffix(".exe")
        handle = next((h for name, h in self.app_windows()
                       if name == wanted or name in wanted.split()
                       # The program of Paint is "mspaint", but its title ends in "- Paint".
                       or re.split(r"\s[-–—]\s", self._title(h))[-1].strip().lower() == wanted),
                      None)
        return handle is not None and self.activate(handle)

    def installed_apps(self) -> list[InstalledApp]:
        """Everything in the Start menu's list of all apps."""
        import comtypes.client

        shell = comtypes.client.CreateObject("Shell.Application", dynamic=True)
        items = shell.NameSpace("shell:AppsFolder").Items()
        found = (items.Item(index) for index in range(items.Count))
        return [InstalledApp(item.Name, item.Path) for item in found]

    def launch(self, app: InstalledApp) -> None:
        self._allow_foreground()
        os.startfile(f"shell:AppsFolder\\{app.app_id}")

    def open_settings(self, page: str) -> None:
        if page not in PAGES.values():
            raise ValueError(f"unknown settings page {page!r}")
        self._allow_foreground()
        os.startfile(f"ms-settings:{page}")

    def canvas(self, window: WindowInfo) -> Rect | None:
        """The visible drawing area of Paint, or None in any other program."""
        if self._uia is None or window.process != "mspaint":
            return None
        try:
            found = self.find_all(self._uia.ElementFromHandle(window.handle), (),
                                  identifier="image", limit=1)
            if not found:
                return None
            box = found[0].CurrentBoundingRectangle
        except Exception:  # COM errors while the window is still loading
            return None
        rect = (box.left, box.top, box.right, box.bottom)
        return rect if rect[2] - rect[0] > 100 and rect[3] - rect[1] > 100 else None

    def _allow_foreground(self) -> None:
        # Windows only lets the program that sent the latest input change the
        # foreground window, so tap an unassigned key that no program reacts to.
        self._user32.keybd_event(0xE8, 0, 0, 0)
        self._user32.keybd_event(0xE8, 0, 2, 0)

    def activate(self, handle: int) -> bool:
        if not self._user32.IsWindow(handle):
            return False
        if self._user32.IsIconic(handle):
            self._user32.ShowWindow(handle, 9)
        self._allow_foreground()
        self._user32.SetForegroundWindow(handle)
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            if self._user32.GetForegroundWindow() == handle:
                return True
            time.sleep(0.02)
        return False

    def close_window(self, handle: int) -> None:
        self._user32.PostMessageW.argtypes = [
            self._w.HWND, self._w.UINT, self._w.WPARAM, self._w.LPARAM]
        self._user32.PostMessageW(handle, 0x10, 0, 0)  # WM_CLOSE

    def button_labels(self, handle: int) -> list[str]:
        return [c.label for c in self._find([handle]) if c.role == "Button"]

    @property
    def uia(self) -> Any:
        return self._uia

    def sensitive_rects(self) -> list[Rect]:
        return [self._rect(h) for h in self._visible_windows()
                if privacy_guard.blocked_keyword(self._title(h))]

    def minimize(self, window: WindowInfo) -> None:
        self._user32.ShowWindow(window.handle, 6)

    def restore(self, window: WindowInfo) -> None:
        if self._user32.IsWindow(window.handle):
            self._user32.ShowWindow(window.handle, 9)

    # Accessibility
    def controls(self, window: WindowInfo) -> list[Control]:
        found = self._query_controls(window)
        if not found and window.handle not in self._queried and self.has_accessibility:
            # Chromium and Electron build their tree only after a first query.
            time.sleep(0.4)
            found = self._query_controls(window)
        self._queried.add(window.handle)
        return found

    def _query_controls(self, window: WindowInfo) -> list[Control]:
        if not self.has_accessibility or not window.handle:
            return []
        # Open menus and dropdowns are separate top-level windows of the process.
        pid = self._pid(window.handle)
        handles = [window.handle] + [
            h for h in self._visible_windows()
            if h != window.handle and self._pid(h) == pid
            and self._title(h) != OVERLAY_TITLE and self._is_popup(h)]
        return self._find(handles)

    def taskbar(self) -> list[Control]:
        """Buttons of the taskbar on every monitor, unless a window covers it."""
        if not self.has_accessibility:
            return []
        self._user32.FindWindowExW.argtypes = [
            self._w.HWND, self._w.HWND, self._w.LPCWSTR, self._w.LPCWSTR]
        self._user32.FindWindowExW.restype = self._w.HWND
        bars: list[int] = []
        for name in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
            handle = self._user32.FindWindowExW(None, None, name, None)
            while handle:
                if self._user32.IsWindowVisible(handle):
                    bars.append(handle)
                handle = self._user32.FindWindowExW(None, handle, name, None)
        return [Control(c.label, TASKBAR_ROLE, c.rect) for c in self._find(bars)
                if c.label and c.role == "Button"]

    # Some modern programs report lists without end: the grid of customised colours in Paint has
    # one empty box after another. Asking for "all" then freezes that program for good. So they are
    # read element by element, with limits, and a list is left once it only repeats itself.
    _MOST_ELEMENTS, _MOST_SIBLINGS, _MOST_REPEATS, _MOST_SECONDS = 2500, 400, 12, 3.0

    def _may_be_endless(self, pid: int) -> bool:
        """Whether a process draws its windows with XAML, whose lists may never end."""
        if pid not in self._xaml:
            names: list[str] = []

            def note(handle: int, _: int) -> bool:
                buffer = ctypes.create_unicode_buffer(80)
                self._user32.GetClassNameW(self._w.HWND(handle), buffer, 80)
                names.append(buffer.value)
                return True

            callback = self._enum_proc(note)
            for handle in self._visible_windows():
                if self._pid(handle) == pid:
                    note(handle, 0)
                    self._user32.EnumChildWindows(self._w.HWND(handle), callback, 0)
            if not names:
                return True  # not known yet: be careful
            self._xaml[pid] = any(name.startswith(("Microsoft.UI.", "Windows.UI.")) for name in names)
        return self._xaml[pid]

    def find_all(self, root: Any, kinds: Sequence[int], cache: Any = None, name: str | None = None,
                 identifier: str | None = None, children_only: bool = False, limit: int = 0
                 ) -> list[Any]:
        """Elements below ``root`` of some control types, a name or an id, never without end."""
        cache = cache or self._cache
        if not root:
            return []
        if not self._may_be_endless(root.CurrentProcessId):
            tests = [self._uia.CreatePropertyCondition(self._TYPE, kind) for kind in kinds]
            condition = tests[0] if tests else self._uia.CreateTrueCondition()
            for test in tests[1:]:
                condition = self._uia.CreateOrCondition(condition, test)
            for number, value in ((self._NAME, name), (30011, identifier)):
                if value is not None:
                    condition = self._uia.CreateAndCondition(
                        condition, self._uia.CreatePropertyCondition(number, value))
            found = root.FindAllBuildCache(2 if children_only else 4, condition, cache)
            return [found.GetElement(i) for i in range(min(found.Length, limit or found.Length))]
        wanted, result = set(kinds), []
        walker = self._uia.ControlViewWalker
        waiting, seen = [root], 0
        deadline = time.monotonic() + self._MOST_SECONDS
        while waiting:
            element = walker.GetFirstChildElementBuildCache(waiting.pop(), cache)
            below: list[Any] = []
            last, repeats = None, 0
            while element and seen < self._MOST_ELEMENTS and time.monotonic() < deadline:
                seen += 1
                kind, label = element.CachedControlType, element.CachedName or ""
                repeats = repeats + 1 if (kind, label) == last else 0
                last = (kind, label)
                if repeats >= self._MOST_REPEATS or len(below) >= self._MOST_SIBLINGS:
                    break
                if (not wanted or kind in wanted) and (name is None or label == name) and (
                        identifier is None or element.CurrentAutomationId == identifier):
                    result.append(element)
                    if limit and len(result) >= limit:
                        return result
                below.append(element)
                element = walker.GetNextSiblingElementBuildCache(element, cache)
            if not children_only:
                waiting += reversed(below)
        return result

    def _dialog_in(self, root: Any) -> Any:
        """A dialog drawn inside its window. While it is open, nothing behind it can be used."""
        if not self._may_be_endless(root.CurrentProcessId):
            return None  # other programs open dialogs as windows of their own
        for popup in self.find_all(root, (50032,)):
            if (popup.CurrentClassName in ("Popup", "ContentDialog") and popup.CachedName
                    and not popup.CachedIsOffscreen
                    and popup.CachedName not in ("Pop-up", "Popup", "PopupHost")
                    and len(self.find_all(popup, (50000,), limit=2)) == 2):
                return popup
        return None

    def _find(self, handles: Sequence[int]) -> list[Control]:
        found: list[Control] = []
        for handle in handles:
            try:
                root = self._uia.ElementFromHandle(handle)
                for element in self.find_all(self._dialog_in(root) or root,
                                             (*self.ROLES, self._TEXT)):
                    if element.CachedIsOffscreen or not element.CachedIsEnabled:
                        continue
                    r = element.CachedBoundingRectangle
                    role = self.ROLES.get(element.CachedControlType, TEXT_ROLE)
                    if (role == "Edit" and element.GetCachedPropertyValue(self._HAS_VALUE)
                            and element.GetCachedPropertyValue(self._READ_ONLY)):
                        continue  # such as the columns of File Explorer: looks like a field only
                    found.append(Control(
                        " ".join((element.CachedName or "").split()), role,
                        (r.left, r.top, r.right, r.bottom),
                        "" if role == TEXT_ROLE else self._state(element, role)))
            except Exception:  # COM errors: window closed or app not responding
                continue
        return found

    def _state(self, element: Any, role: str) -> str:
        read = element.GetCachedPropertyValue
        parts: list[str] = []
        if role in ("Edit", "ComboBox"):
            if read(self._PASSWORD):
                parts.append("password, content hidden")
            elif read(self._HAS_VALUE):
                value = " ".join(str(read(self._VALUE) or "").split())
                parts.append(f"contains '{privacy_guard.scrub(value)[:50]}'" if value else "empty")
            if read(self._FOCUSED):
                parts.append("focused")
        toggled = read(self._TOGGLED)
        if role == "CheckBox" and toggled in (0, 1):
            parts.append("on" if toggled else "off")
        elif toggled == 1 or read(self._SELECTED) is True:
            parts.append("selected")
        if role == "TreeItem" and read(self._EXPANDED) in (0, 1):
            parts.append("expanded" if read(self._EXPANDED) else "collapsed, has more inside")
        return ", ".join(parts)

    def field_value(self, x: int, y: int) -> str | None:
        """What the field under a point contains, or None if unknown or a password."""
        if not self.has_accessibility:
            return None
        try:
            element = self._uia.ElementFromPoint(self._w.POINT(x, y))
            read = element.GetCurrentPropertyValue
            if read(self._PASSWORD) or not read(self._HAS_VALUE):
                return None
            return str(read(self._VALUE) or "")
        except Exception:  # COM errors
            return None

    def choose(self, window: WindowInfo, option: str, at: tuple[int, int] | None) -> str:
        """Select a list entry, tab or dropdown option by name, even one scrolled out of view."""
        if not self.has_accessibility:
            raise ValueError("options cannot be chosen by name here")
        try:
            # An open dropdown forgets a selection unless it is also closed properly.
            box = self._dropdown_at(*at) if at else self._open_dropdown(window)
            items = [] if box is None else self._unfold(window, box)
            if box is None:
                items = self._options(window, box)
            elif not items:  # it was open, so the arrow button closed it
                items = self._unfold(window, box)
            element, name = self._match_option(items, option)
            scroll = self._pattern(element, 10017, "IUIAutomationScrollItemPattern")
            if scroll is not None:
                scroll.ScrollIntoView()
            select = self._pattern(element, 10010, "IUIAutomationSelectionItemPattern")
            if select is None:
                raise ValueError(f"'{name}' cannot be selected this way; click its badge")
            select.Select()
            if box is not None:
                self._toggle_dropdown(box, "Collapse")
                if not self._took(box, name):
                    raise ValueError(f"'{name}' was selected, but the field did not keep it; "
                                     "click the field, then the entry")
            return name
        except ValueError:
            raise
        except Exception as error:  # COM errors: closed, busy or unusual control
            raise ValueError(f"could not choose '{option}'; try clicking instead") from error

    def _pattern(self, element: Any, number: int, name: str) -> Any:
        import comtypes.gen.UIAutomationClient as interfaces

        found = element.GetCurrentPattern(number)
        return found.QueryInterface(getattr(interfaces, name)) if found else None

    def _toggle_dropdown(self, box: Any, method: str) -> None:
        pattern = self._pattern(box, 10005, "IUIAutomationExpandCollapsePattern")
        if pattern is not None:
            getattr(pattern, method)()
            return
        # Older programs: press the arrow button inside the box instead.
        button = self.find_all(box, (50000,), limit=1)
        press = self._pattern(button[0], 10000, "IUIAutomationInvokePattern") if button else None
        if press is not None:
            press.Invoke()

    def _unfold(self, window: WindowInfo, box: Any) -> list[tuple[Any, str]]:
        """Open a dropdown and read its entries as soon as they are there."""
        self._toggle_dropdown(box, "Expand")
        deadline = time.monotonic() + 0.3
        while True:
            items = self._options(window, box)
            if items or time.monotonic() >= deadline:
                return items
            time.sleep(0.02)

    def _took(self, box: Any, name: str) -> bool:
        """Whether a dropdown now shows ``name``; True if it does not say."""
        deadline = time.monotonic() + 0.3
        while True:
            if not box.GetCurrentPropertyValue(self._HAS_VALUE):
                return True
            value = str(box.GetCurrentPropertyValue(self._VALUE) or "").strip()
            if not value or value.casefold() == name.strip().casefold():
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.02)

    def _open_dropdown(self, window: WindowInfo) -> Any:
        """The dropdown that is unfolded right now, if any."""
        for box in self.find_all(self._uia.ElementFromHandle(window.handle), (50003,)):
            if box.GetCurrentPropertyValue(self._EXPANDED) == 1:
                return box
        if self._popups(window):  # older dropdowns do not say so, but show a list of their own
            element = self._uia.GetFocusedElement()
            for _ in range(3):
                if not element:
                    break
                if element.CurrentControlType == 50003:
                    return element
                element = self._uia.ControlViewWalker.GetParentElement(element)
        return None

    def _popups(self, window: WindowInfo) -> list[int]:
        pid = self._pid(window.handle)
        return [h for h in self._visible_windows()
                if h != window.handle and self._pid(h) == pid and self._is_popup(h)]

    def folder_of(self, window: WindowInfo) -> Path | None:
        """The folder shown in a File Explorer window, or None if it is not certain."""
        if window.process != "explorer":
            return None
        try:
            from comtypes.client import CreateObject

            shell = CreateObject("Shell.Application", dynamic=True)
            views = shell.Windows()
            found: set[str] = set()
            for index in range(views.Count):
                view = views.Item(index)
                # Tabs share one window; the title names the one in front.
                if view is not None and view.HWND == window.handle and (
                        window.title == view.LocationName
                        or window.title.startswith((f"{view.LocationName} - ",
                                                    f"{view.LocationName} and "))):
                    found.add(str(view.Document.Folder.Self.Path))
        except Exception:  # COM errors: a tab closed meanwhile, or shows no folder
            return None
        path = Path(found.pop()) if len(found) == 1 else None
        return path if path is not None and path.is_absolute() and path.is_dir() else None

    def read_commands(self, window: WindowInfo, stop: Callable[[], bool]) -> list[Command]:
        """Everything the menus and the ribbon offer. Presses nothing."""
        if not self.has_accessibility:
            return []
        try:
            return CommandReader(self).read(window, stop)
        except Exception:  # COM errors: the program is busy or closed meanwhile
            return []

    def run_command(self, window: WindowInfo, command: Command) -> None:
        if not self.has_accessibility:
            raise ValueError("commands cannot be run by name here")
        try:
            CommandReader(self).run(window, command)
        except ValueError:
            raise
        except Exception as error:  # COM errors
            raise ValueError(f"'{command.path}' did not work; use its shortcut or badge"
                             ) from error

    def read_entries(self, window: WindowInfo, points: Sequence[tuple[int, int]],
                     stop: Callable[[], bool],
                     click: Callable[[int, int], None] | None = None) -> list[str]:
        """Select list entries one after the other and return the text each one brings up.

        Selecting is not clicking: nothing is opened or pressed. Some older lists do not tell
        their program about it; if nothing shows up, ``click`` does the same on entries that
        Windows calls selectable. Returns nothing if the first two entries show no text of their
        own. Raises PrivacyBlocked for a blocked window.
        """
        if not self.has_accessibility:
            return []
        return (self._read_entries(window, points, stop, None)
                or (self._read_entries(window, points, stop, click) if click else []))

    def _read_entries(self, window: WindowInfo, points: Sequence[tuple[int, int]],
                      stop: Callable[[], bool], click: Callable[[int, int], None] | None
                      ) -> list[str]:
        shown: list[list[str]] = []
        try:
            before = None
            for number, (x, y) in enumerate(points):
                if stop() or self.active_window().handle != window.handle:
                    return []
                element = self._uia.ElementFromPoint(self._w.POINT(x, y))
                for _ in range(4):
                    if not element or element.CurrentControlType == 50007:
                        break
                    element = self._uia.ControlViewWalker.GetParentElement(element)
                select = self._pattern(
                    element, 10010, "IUIAutomationSelectionItemPattern") if element else None
                if select is None:
                    return []
                around = self._uia.ControlViewWalker.GetParentElement(
                    element).CurrentBoundingRectangle
                area = (around.left, around.top, around.right, around.bottom)
                if before is None:
                    before = self._texts_outside(window, area)
                if click is None:
                    select.Select()
                else:
                    click(x, y)
                deadline = time.monotonic() + (0.12 if click is None else 0.3)
                while True:
                    now = self._texts_outside(window, area)
                    if now != before or time.monotonic() >= deadline:
                        break
                    time.sleep(0.01)
                if now != before:  # it may arrive in several parts
                    time.sleep(0.02)
                    now = self._texts_outside(window, area)
                privacy_guard.assert_window_allowed(self.active_window().title)
                shown.append(now)
                before = now
                if number == 1 and shown[0] == shown[1]:
                    return []
        except privacy_guard.PrivacyBlocked:
            raise
        except Exception:  # COM errors: the list changed or the program is busy
            return []
        common = set.intersection(*map(set, shown)) if len(shown) > 1 else set()
        return [" ".join(text for text in texts if text not in common) for texts in shown]

    def _texts_outside(self, window: WindowInfo, area: Rect) -> list[str]:
        """Readable text of a window without what lies inside ``area``."""
        texts: list[str] = []
        for element in self.find_all(  # texts, read-only fields and documents
                self._uia.ElementFromHandle(window.handle), (self._TEXT, 50004, 50030), limit=200):
            r = element.CachedBoundingRectangle
            if element.CachedIsOffscreen or element.GetCachedPropertyValue(self._PASSWORD) or (
                    _center_inside((r.left, r.top, r.right, r.bottom), [area])):
                continue
            text = element.CachedName or ""
            if element.CachedControlType != self._TEXT:
                read_only = element.GetCachedPropertyValue(self._READ_ONLY)
                text = (str(element.GetCachedPropertyValue(self._VALUE) or "")
                        if read_only and element.GetCachedPropertyValue(self._HAS_VALUE) else "")
            text = " ".join(text.split())
            if len(text) > 1:
                texts.append(privacy_guard.scrub(text)[:1000])
        return list(dict.fromkeys(texts))

    def _dropdown_at(self, x: int, y: int) -> Any:
        element = self._uia.ElementFromPoint(self._w.POINT(x, y))
        for _ in range(4):
            if not element:
                return None
            if element.CurrentControlType == 50003:
                return element
            element = self._uia.ControlViewWalker.GetParentElement(element)
        return None

    def _options(self, window: WindowInfo, box: Any) -> list[tuple[Any, str]]:
        popups = self._popups(window)
        roots = [box] if box is not None else []
        roots += [self._uia.ElementFromHandle(h) for h in popups]
        if box is None:
            roots.append(self._uia.ElementFromHandle(window.handle))
        for root in roots:
            items = [(element, element.CurrentName or "")
                     for element in self.find_all(root, self._OPTIONS, limit=400)]
            if items:
                return items
        return []

    @staticmethod
    def _match_option(items: Sequence[tuple[Any, str]], option: str) -> tuple[Any, str]:
        wanted = option.strip().casefold()
        for test in (lambda n: n == wanted, lambda n: n.startswith(wanted), lambda n: wanted in n):
            matches = [item for item in items if test(item[1].strip().casefold())]
            if len({name for _, name in matches}) == 1:
                return matches[0]
            if matches:
                break
        moment = clock_time(option)
        if not matches and moment is not None:  # "7:30 PM" in a list that says 19:30
            same = [item for item in items if clock_time(item[1]) == moment]
            if len({name for _, name in same}) == 1:
                return same[0]
        names = list(dict.fromkeys(name for _, name in matches or items if name))
        raise ValueError(f"'{option}' is {'not unique' if matches else 'not there'}; "
                         f"options: {privacy_guard.scrub(', '.join(names[:40]))[:600]}")

    def _is_popup(self, handle: int) -> bool:
        self._user32.GetWindowLongW.argtypes = [self._w.HWND, ctypes.c_int]
        return bool(self._user32.GetWindowLongW(handle, -16) & 0x80000000)  # WS_POPUP

    def labels_at(self, x: int, y: int) -> list[str]:
        """Names of the element under a point, up to its interactive ancestor."""
        if not self.has_accessibility:
            return []
        names: list[str] = []
        try:
            element = self._uia.ElementFromPoint(self._w.POINT(x, y))
            walker = self._uia.ControlViewWalker
            for _ in range(5):
                if not element:
                    break
                role = element.CurrentControlType
                if role in self._CONTAINERS:
                    break
                if element.CurrentName:
                    names.append(" ".join(element.CurrentName.split()))
                # A cell sits inside a row, and the row says what is really clicked.
                if role in self.ROLES and role != 50004:
                    break
                element = walker.GetParentElement(element)
        except Exception:  # element vanished while being inspected
            pass
        return names

    def focused_labels(self) -> list[str]:
        """Name of the focused control if Enter or Space would activate it."""
        if not self.has_accessibility:
            return []
        try:
            element = self._uia.GetFocusedElement()
            if element and element.CurrentControlType in self._ACTIVATED_BY_ENTER:
                return [element.CurrentName or ""]
        except Exception:  # focus moved while being inspected
            pass
        return []


class LinuxDesktop:
    """X11 windows via xdotool / wmctrl plus AT-SPI when pyatspi is present."""

    _ROLES: dict[str, str] = {
        "push button": "Button", "button": "Button", "toggle button": "Button",
        "check box": "CheckBox", "combo box": "ComboBox", "entry": "Edit",
        "password text": "Edit", "text": "Edit", "link": "Hyperlink",
        "list item": "ListItem", "menu item": "MenuItem", "menu": "MenuItem",
        "check menu item": "MenuItem", "radio button": "RadioButton",
        "page tab": "TabItem", "tree item": "TreeItem",
    }
    _MAX_NODES = 4000

    def __init__(self) -> None:
        try:
            import pyatspi
        except (ImportError, ValueError):
            self._atspi: Any = None
        else:
            self._atspi = pyatspi

    @property
    def has_accessibility(self) -> bool:
        return self._atspi is not None

    @staticmethod
    def _run(*command: str) -> str:
        if shutil.which(command[0]) is None:
            return ""
        try:
            return subprocess.run(command, capture_output=True, text=True,
                                  timeout=2, check=False).stdout.strip()
        except subprocess.TimeoutExpired:
            return ""

    def active_window(self) -> WindowInfo:
        window_id = self._run("xdotool", "getactivewindow")
        if not window_id.isdigit():
            return WindowInfo(0, "", "unknown", (0, 0, 0, 0))
        pid = self._run("xdotool", "getwindowpid", window_id)
        process = "unknown"
        if pid.isdigit():
            try:
                process = Path(f"/proc/{pid}/comm").read_text().strip().lower()
            except OSError:
                pass
        geometry = dict(re.findall(
            r"^(\w+)=(-?\d+)$", self._run("xdotool", "getwindowgeometry", "--shell", window_id),
            re.M))
        x, y = int(geometry.get("X", 0)), int(geometry.get("Y", 0))
        return WindowInfo(int(window_id), self._run("xdotool", "getwindowname", window_id),
                          process, (x, y, x + int(geometry.get("WIDTH", 0)),
                                    y + int(geometry.get("HEIGHT", 0))))

    def sensitive_rects(self) -> list[Rect]:
        rects: list[Rect] = []
        for line in self._run("wmctrl", "-lG").splitlines():
            parts = line.split(None, 7)
            if len(parts) == 8 and privacy_guard.blocked_keyword(parts[7]):
                x, y, width, height = (int(value) for value in parts[2:6])
                rects.append((x, y, x + width, y + height))
        return rects

    def minimize(self, window: WindowInfo) -> None:
        self._run("xdotool", "windowminimize", str(window.handle))

    def restore(self, window: WindowInfo) -> None:
        self._run("xdotool", "windowactivate", str(window.handle))

    def _active_frame(self) -> Any:
        for app in self._atspi.Registry.getDesktop(0):
            for frame in app or ():
                if frame and frame.getState().contains(self._atspi.STATE_ACTIVE):
                    return frame
        return None

    def _walk(self, root: Any) -> Iterator[Any]:
        stack, seen = [root], 0
        while stack and seen < self._MAX_NODES:
            node = stack.pop()
            seen += 1
            if node.getState().contains(self._atspi.STATE_SHOWING):
                yield node
                stack.extend(child for child in node if child)

    def controls(self, window: WindowInfo) -> list[Control]:
        if self._atspi is None:
            return []
        found: list[Control] = []
        try:
            frame = self._active_frame()
            for node in self._walk(frame) if frame else ():
                role = self._ROLES.get(node.getRoleName())
                if role is None:
                    continue
                box = node.queryComponent().getExtents(self._atspi.DESKTOP_COORDS)
                found.append(Control(" ".join((node.name or "").split()), role,
                                     (box.x, box.y, box.x + box.width, box.y + box.height)))
        except Exception:  # D-Bus errors: application closed or not responding
            pass
        return found

    def taskbar(self) -> list[Control]:
        return []  # panels differ per desktop environment; click_xy covers them

    def running_apps(self) -> list[str]:
        return sorted({line.split()[2].split(".")[-1].lower()
                       for line in self._run("wmctrl", "-lx").splitlines()
                       if len(line.split()) > 2 and not privacy_guard.blocked_keyword(line)})

    def switch_to(self, app: str) -> bool:
        wanted = app.strip().lower()
        if wanted not in self.running_apps():
            return False
        self._run("wmctrl", "-x", "-a", wanted)
        return True

    def installed_apps(self) -> list[InstalledApp]:
        return []  # only programs that are already open can be used directly on Linux

    def launch(self, app: InstalledApp) -> None:
        raise ValueError("Programs can only be started directly on Windows")

    def open_settings(self, page: str) -> None:
        raise ValueError("The settings can only be opened directly on Windows")

    def canvas(self, window: WindowInfo) -> Rect | None:
        return None

    def field_value(self, x: int, y: int) -> str | None:
        return None

    def choose(self, window: WindowInfo, option: str, at: tuple[int, int] | None) -> str:
        raise ValueError("options cannot be chosen by name on Linux; click them")

    def folder_of(self, window: WindowInfo) -> Path | None:
        return None

    def read_commands(self, window: WindowInfo, stop: Callable[[], bool]) -> list[Command]:
        return []

    def run_command(self, window: WindowInfo, command: Command) -> None:
        raise ValueError("commands cannot be run by name on Linux")

    def read_entries(self, window: WindowInfo, points: Sequence[tuple[int, int]],
                     stop: Callable[[], bool],
                     click: Callable[[int, int], None] | None = None) -> list[str]:
        return []

    def labels_at(self, x: int, y: int) -> list[str]:
        if self._atspi is None:
            return []
        hits = [c for c in self.controls(self.active_window())
                if c.rect[0] <= x < c.rect[2] and c.rect[1] <= y < c.rect[3]]
        if not hits:
            return []
        smallest = min(hits, key=lambda c: (c.rect[2] - c.rect[0]) * (c.rect[3] - c.rect[1]))
        return [smallest.label] if smallest.label else []

    def focused_labels(self) -> list[str]:
        if self._atspi is None:
            return []
        try:
            frame = self._active_frame()
            for node in self._walk(frame) if frame else ():
                if (node.getState().contains(self._atspi.STATE_FOCUSED)
                        and node.getRoleName() in self._ROLES):
                    return [node.name or ""]
        except Exception:  # D-Bus errors: application closed or not responding
            pass
        return []


def create_desktop() -> Desktop:
    return WindowsDesktop() if config.IS_WINDOWS else LinuxDesktop()


# --- Capture ----------------------------------------------------------------
Monitor = tuple[int, int, int, int]  # left, top, width, height


def list_monitors() -> list[Monitor]:
    from mss import MSS

    with MSS() as capture:
        return [(m["left"], m["top"], m["width"], m["height"]) for m in capture.monitors[1:]]


def select_monitor(monitors: Sequence[Monitor], window: Rect) -> Monitor:
    """The monitor showing most of the window; the first one if none does."""
    def overlap(monitor: Monitor) -> int:
        left, top, width, height = monitor
        w = min(window[2], left + width) - max(window[0], left)
        h = min(window[3], top + height) - max(window[1], top)
        return max(0, w) * max(0, h)

    return max(monitors, key=overlap)


def covers(window: Rect, geometry: ScreenGeometry) -> bool:
    return geometry.clip(window) == (geometry.left, geometry.top,
                                     geometry.left + geometry.width,
                                     geometry.top + geometry.height)


_WITHOUT_NAME = frozenset({"Edit", "ComboBox", "CheckBox", "Document"})  # used by number


def covers_monitor(window: WindowInfo) -> bool:
    """Whether a window fills its whole monitor, as a film or a presentation does."""
    return covers(window.rect, ScreenGeometry.fit(*select_monitor(list_monitors(), window.rect)))


class ScreenEngine:
    def __init__(self, desktop: Desktop) -> None:
        self.desktop = desktop
        self._taskbar: list[Control] = []  # rarely changes and takes as long to read as a window
        self._taskbar_at = -1e9

    def _grab(self, monitor: Monitor) -> Image.Image:
        from mss import MSS

        left, top, width, height = monitor
        with MSS() as capture:
            shot = capture.grab({"left": left, "top": top, "width": width, "height": height})
            return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

    def _grab_redacted(self) -> tuple[WindowInfo, ScreenGeometry, Image.Image, list[Rect]]:
        """Grab the active monitor. Raises PrivacyBlocked before any capture."""
        window = self.desktop.active_window()
        privacy_guard.assert_window_allowed(window.title)
        geometry = ScreenGeometry.fit(*select_monitor(list_monitors(), window.rect))
        hidden_before = self.desktop.sensitive_rects()
        native = self._grab((geometry.left, geometry.top, geometry.width, geometry.height))
        # Windows may have moved or switched during the grab: check again and
        # hide the area a sensitive window occupied before or after it.
        privacy_guard.assert_window_allowed(self.desktop.active_window().title)
        hidden = hidden_before + self.desktop.sensitive_rects()
        clipped = [r for r in map(geometry.clip, hidden) if r]
        privacy_guard.redact(native, [
            (r[0] - geometry.left, r[1] - geometry.top,
             r[2] - geometry.left, r[3] - geometry.top) for r in clipped])
        return window, geometry, native, clipped

    def fingerprint(self) -> Fingerprint:
        """Cheap view of the current screen under the same privacy rules."""
        window, geometry, native, _ = self._grab_redacted()
        return self._fingerprint_of(window, geometry, native)

    @staticmethod
    def _fingerprint_of(window: WindowInfo, geometry: ScreenGeometry, native: Image.Image
                        ) -> Fingerprint:
        area = geometry.clip(window.rect)
        if area is not None:
            area = (area[0] - geometry.left, area[1] - geometry.top,
                    area[2] - geometry.left, area[3] - geometry.top)
        return Fingerprint.of(window, native, area)

    def capture(self) -> Frame:
        """Observe the active monitor with numbered controls."""
        window, geometry, native, clipped = self._grab_redacted()
        image = native.resize((geometry.image_width, geometry.image_height),
                              Image.Resampling.LANCZOS)
        controls = self.desktop.controls(window)
        if not covers(window.rect, geometry):  # full screen hides the taskbar
            if time.monotonic() - self._taskbar_at > config.TASKBAR_CACHE_S:
                self._taskbar, self._taskbar_at = self.desktop.taskbar(), time.monotonic()
            controls = controls + self._taskbar
        controls, notes = without_distractions(controls)
        texts = plain_texts(controls, self.desktop.sensitive_rects())
        texts += notes
        if window.process == "explorer" and endings_hidden():
            texts.append(ENDINGS_NOTE)
        # Without a name only the picture tells what a button is, so the model points at it itself.
        tags, rects = build_tags([c for c in controls if c.role != TEXT_ROLE
                                  and (c.label or c.role in _WITHOUT_NAME)], geometry, clipped)
        frame = Frame(image, geometry, window, tags, rects,
                      self._fingerprint_of(window, geometry, native), self.desktop.running_apps(),
                      texts)
        area = geometry.clip(window.rect)
        if area is not None:
            frame.picture = native.crop((area[0] - geometry.left, area[1] - geometry.top,
                                         area[2] - geometry.left, area[3] - geometry.top))
            frame.picture.thumbnail(config.VLM_MAX_SIZE)
        return frame
