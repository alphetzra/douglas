"""What the user gives to Douglas by hand: files, screenshots, words and links, dropped, pasted or chosen.

Files stay where they are; only their place is remembered. Screenshots and copied words exist in memory only and are
never written to disk, unless the user asks for a file of them.
"""

import re
import threading
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageOps

from core.filetext import PICTURES

MOST = 12  # things at a time
LONG_TEXT = 400  # letters; what is longer is something to work with and not part of a sentence
_LINK = re.compile(r"https?://\S+")


@dataclass
class Shown:
    name: str
    path: Path | None = None
    image: Image.Image | None = None  # without any hidden data such as the place where it was taken
    text: str = ""
    small: Image.Image | None = field(default=None, repr=False)  # for the island

    @property
    def is_picture(self) -> bool:
        return self.image is not None or self.path is not None and self.path.suffix.lower() in PICTURES

    @property
    def link(self) -> str:
        return self.text if _LINK.fullmatch(self.text) else ""

    def same_as(self, other: "Shown") -> bool:
        if self.path is not None or other.path is not None:
            return self.path == other.path
        return self.text == other.text if self.image is None and other.image is None else self.image is other.image

    def picture(self) -> Image.Image | None:
        """The picture itself, upright, whether it is a file or was copied."""
        if self.image is not None:
            return self.image
        if self.path is None or not self.is_picture:
            return None
        try:
            with Image.open(self.path) as opened:
                return _plain(ImageOps.exif_transpose(opened))
        except (OSError, ValueError, Image.DecompressionBombError):
            return None


def _plain(image: Image.Image) -> Image.Image:
    """Only the visible points. What is transparent becomes white."""
    if image.mode in ("RGBA", "LA", "P"):
        seen = image.convert("RGBA")
        image = Image.new("RGB", seen.size, "white")
        image.paste(seen, mask=seen.getchannel("A") if seen.getchannel("A").getextrema()[1] else None)
    fresh = Image.new("RGB", image.size)
    fresh.paste(image.convert("RGB"))
    return fresh


def _thumbnail(image: Image.Image) -> Image.Image:
    return ImageOps.fit(image, (48, 48), Image.Resampling.LANCZOS)


def of_paths(paths: Iterable[str | Path]) -> list[Shown]:
    found = []
    for path in map(Path, paths):
        if not path.is_absolute() or not path.exists():
            continue
        item = Shown(path.name or str(path), path)
        if item.is_picture and path.stat().st_size < 60_000_000:
            try:
                with Image.open(path) as opened:
                    opened.draft("RGB", (400, 400))  # a photo need not be unpacked in full for this
                    item.small = _thumbnail(_plain(ImageOps.exif_transpose(opened)))
            except (OSError, ValueError, Image.DecompressionBombError):
                pass
        found.append(item)
    return found


def of_image(image: Image.Image, name: str = "Screenshot") -> Shown:
    plain = _plain(image)
    return Shown(name, image=plain, small=_thumbnail(plain))


def of_text(text: str) -> Shown | None:
    text = text.replace("\x00", "").strip()
    if not text:
        return None
    if _LINK.fullmatch(text):
        return Shown(re.sub(r"^https?://(?:www\.)?", "", text).split("/")[0], text=text)
    return Shown(f"Text, {len(text):,} letters", text=text[:60_000])


def from_clipboard(pictures_only: bool = False) -> list[Shown]:
    """What the user copied. Asked only when they paste or speak of it."""
    from PIL import ImageGrab

    for _ in range(4):  # another program may hold it for a moment
        try:
            held = ImageGrab.grabclipboard()
            break
        except (OSError, ValueError, NotImplementedError):
            held = None
            threading.Event().wait(0.05)
    if isinstance(held, Image.Image):
        return [of_image(held)]
    return of_paths(held) if isinstance(held, list) and not pictures_only else []


def newest_screenshot(folder: Path, now: float, within_s: float = 900.0) -> list[Shown]:
    """The one Windows has just saved, if there is one."""
    files = [p for p in folder.glob("*.png") if p.is_file()] if folder.is_dir() else []
    newest = max(files, key=lambda p: p.stat().st_mtime, default=None)
    return of_paths([newest]) if newest is not None and now - newest.stat().st_mtime < within_s else []


class Tray:
    """What lies ready for the next request. The island shows it, the agent takes it."""

    def __init__(self) -> None:
        self._items: list[Shown] = []
        self._lock = threading.Lock()
        self.on_change: Callable[[], None] = lambda: None

    @property
    def items(self) -> list[Shown]:
        with self._lock:
            return list(self._items)

    def __len__(self) -> int:
        return len(self.items)

    def add(self, new: Sequence[Shown]) -> int:
        """How many were taken. The same thing twice counts once."""
        taken = 0
        with self._lock:
            for item in new:
                if len(self._items) < MOST and not any(item.same_as(old) for old in self._items):
                    self._items.append(item)
                    taken += 1
        if taken:
            self.on_change()
        return taken

    def remove(self, number: int) -> None:
        with self._lock:
            if not 0 <= number < len(self._items):
                return
            del self._items[number]
        self.on_change()

    def take(self) -> list[Shown]:
        with self._lock:
            items, self._items = self._items, []
        if items:
            self.on_change()
        return items


# --- Asking Windows -------------------------------------------------------------------------------
def choose_files() -> list[Shown]:
    """Windows' own window for choosing files. Blocks until it is closed."""
    import ctypes
    from ctypes import wintypes as w

    class Opening(ctypes.Structure):
        _fields_ = [("size", w.DWORD), ("owner", w.HWND), ("instance", w.HINSTANCE), ("filter", w.LPCWSTR), ("own_filter", w.LPWSTR), ("own_size", w.DWORD), ("index", w.DWORD),
                    ("file", ctypes.c_void_p), ("room", w.DWORD), ("title_file", w.LPWSTR), ("title_room", w.DWORD), ("start", w.LPCWSTR), ("title", w.LPCWSTR), ("flags", w.DWORD),
                    ("offset", w.WORD), ("extension", w.WORD), ("default", w.LPCWSTR), ("data", w.LPARAM), ("hook", ctypes.c_void_p), ("template", w.LPCWSTR),
                    ("reserved", ctypes.c_void_p), ("reserved2", w.DWORD), ("more", w.DWORD)]
    room = ctypes.create_unicode_buffer(32_768)
    # ALLOWMULTISELECT | EXPLORER | FILEMUSTEXIST | HIDEREADONLY | NOCHANGEDIR
    asked = Opening(size=ctypes.sizeof(Opening), filter="All files\0*.*\0\0", file=ctypes.addressof(room), room=len(room), title="Show Douglas", flags=0x200 | 0x80000 | 0x1000 | 0x4 | 0x8)
    ole = ctypes.WinDLL("ole32")
    started = ole.CoInitializeEx(None, 2) >= 0
    try:
        if not ctypes.WinDLL("comdlg32").GetOpenFileNameW(ctypes.byref(asked)):
            return []
    finally:
        if started:
            ole.CoUninitialize()
    return of_paths(chosen_names(room[:]))


def chosen_names(raw: str) -> list[Path]:
    """One name is a whole path; several are the folder and then the names."""
    parts = raw.split("\0\0", 1)[0].split("\0")
    return [Path(parts[0])] if len(parts) == 1 else [Path(parts[0]) / name for name in parts[1:] if name]


def _in_front() -> str:
    """The program file of the window in front."""
    import ctypes
    from ctypes import wintypes as w

    user, kernel = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    user.GetForegroundWindow.restype, user.GetWindowThreadProcessId.argtypes = w.HWND, [w.HWND, ctypes.POINTER(w.DWORD)]
    kernel.OpenProcess.restype, kernel.CloseHandle.argtypes = w.HANDLE, [w.HANDLE]
    kernel.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
    number = w.DWORD()
    user.GetWindowThreadProcessId(user.GetForegroundWindow(), ctypes.byref(number))
    process = kernel.OpenProcess(0x1000, False, number.value)
    if not process:
        return ""
    room, length = ctypes.create_unicode_buffer(1024), w.DWORD(1024)
    kernel.QueryFullProcessImageNameW(process, 0, room, ctypes.byref(length))
    kernel.CloseHandle(process)
    return Path(room.value).name


def cut_from_screen(process_in_front: Callable[[], str] = _in_front, stopped: Callable[[], bool] = lambda: False) -> list[Shown]:
    """The user marks a part of the screen with the Snipping Tool of Windows. Blocks until they did or gave up."""
    import ctypes
    import os
    import time

    changed = ctypes.WinDLL("user32").GetClipboardSequenceNumber
    before, begun, seen_at, gone_at = changed(), time.monotonic(), 0.0, 0.0
    os.startfile("ms-screenclip:")  # noqa: S606  a fixed address of Windows itself
    while not stopped():
        time.sleep(0.1)
        now = time.monotonic()
        if changed() != before:
            found = from_clipboard(pictures_only=True)
            if found:
                return found
            before = changed()
        cutting = re.search(r"(?i)snipping|screenclipping", process_in_front()) is not None
        if cutting:
            seen_at, gone_at = now, 0.0
        elif seen_at and not gone_at:
            gone_at = now
        # Closed without a picture, never opened, or forgotten.
        if gone_at and now - gone_at > 4 or not seen_at and now - begun > 20 or now - begun > 120:
            return []
    return []
