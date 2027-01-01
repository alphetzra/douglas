"""Shared fakes. The air-gap lock is active for the whole test session."""

import sys
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from core.airgap import strict_airgap_lock  # noqa: E402

strict_airgap_lock()

import pytest  # noqa: E402
from PIL import Image  # noqa: E402

from core.app_map import Command  # noqa: E402
from core.apps import InstalledApp  # noqa: E402
from core.privacy_guard import Rect  # noqa: E402
from core.safety import ABORT_EVENT, INTERRUPT_EVENT  # noqa: E402
from core.screen_som import (  # noqa: E402
    TASKBAR_ROLE, Control, Frame, ScreenGeometry, WindowInfo, build_tags, draw_tags,
)

MONITORS = [(0, 0, 1920, 1080), (-1920, 0, 1920, 1080)]


class FakeDesktop:
    def __init__(self) -> None:
        self.window = WindowInfo(1, "Editor", "editor", (0, 0, 1920, 1080))
        self.launched: list[str] = []
        self.field: str | None = None
        self.options = ["Italy", "Send now"]
        self.chosen: list[tuple[str, tuple[int, int] | None]] = []
        self.starts = True  # whether a launched program shows a window
        self.installed = [InstalledApp("Paint", "Microsoft.Paint!App"),
                          InstalledApp("Windows PowerShell", r"{1}\powershell.exe"),
                          InstalledApp("Uninstall Nox", r"{1}\unins000.exe"),
                          InstalledApp("Bitwarden", "Bitwarden!App")]
        self.live_labels: list[str] = []
        self.focused: list[str] = []
        self.items: list[Control] = [
            Control("Search", "Edit", (100, 100, 500, 140)),
            Control("Delete", "Button", (600, 100, 700, 140)),
            Control("Open", "Button", (100, 300, 200, 340)),
        ]

    def active_window(self) -> WindowInfo:
        return self.window

    def sensitive_rects(self) -> list[Rect]:
        return []

    def controls(self, window: WindowInfo) -> list[Control]:
        return self.items

    def taskbar(self) -> list[Control]:
        return [Control("Google Chrome - 1 running window", TASKBAR_ROLE, (900, 1032, 944, 1080))]

    def running_apps(self) -> list[str]:
        return ["editor", "obsidian"]

    def switch_to(self, app: str) -> bool:
        if app in self.launched and self.starts:
            return True
        if app not in self.running_apps():
            return False
        self.window = WindowInfo(7, app, app, (0, 0, 1920, 1032))
        return True

    def installed_apps(self) -> list[InstalledApp]:
        return self.installed

    def launch(self, app: InstalledApp) -> None:
        self.launched.append(app.name)
        if self.starts:
            self.window = WindowInfo(9, f"Untitled - {app.name}", "started", (0, 0, 1920, 1032))

    def open_settings(self, page: str) -> None:
        self.launched.append(page)
        self.window = WindowInfo(12, "Settings", "systemsettings", (0, 0, 1920, 1032))

    def field_value(self, x: int, y: int) -> str | None:
        return self.field

    def choose(self, window: WindowInfo, option: str, at: tuple[int, int] | None) -> str:
        if option not in self.options:
            raise ValueError(f"'{option}' is not there; options: {', '.join(self.options)}")
        self.chosen.append((option, at))
        return option

    folder: Path | None = None
    menu: list[Command] = []

    def read_commands(self, window: WindowInfo, stop: Callable[[], bool]) -> list[Command]:
        return self.menu

    def run_command(self, window: WindowInfo, command: Command) -> None:
        self.launched.append(command.path)

    contents: list[str] = []  # what read_entries() finds

    def read_entries(self, window: WindowInfo, points: Sequence[tuple[int, int]],
                     stop: Callable[[], bool],
                     click: Callable[[int, int], None] | None = None) -> list[str]:
        return self.contents[:len(points)]

    def folder_of(self, window: WindowInfo) -> Path | None:
        return self.folder

    def canvas(self, window: WindowInfo) -> Rect | None:
        return (400, 300, 1400, 900) if "Paint" in window.title else None

    def labels_at(self, x: int, y: int) -> list[str]:
        return self.live_labels

    def focused_labels(self) -> list[str]:
        return self.focused

    def minimize(self, window: WindowInfo) -> None: ...
    def restore(self, window: WindowInfo) -> None: ...


class FakeInput:
    def __init__(self) -> None:
        self.log: list[tuple[object, ...]] = []
        self.pointer = (500, 500)
        self.clipboard = ""

    def position(self) -> tuple[int, int]:
        return self.pointer

    def move(self, x: int, y: int) -> None: ...

    def click(self, x: int, y: int, count: int) -> None:
        self.log.append(("click", x, y, count))

    def drag(self, points: Sequence[tuple[int, int]], check: Callable[[], None]) -> None:
        check()
        self.log.append(("drag", *points))

    def stroke(self, points: Sequence[tuple[int, int]]) -> None:
        self.log.append(("stroke", *points))

    def paste(self, text: str) -> None:
        self.log.append(("paste", text))

    def type_text(self, text: str) -> None:
        self.log.append(("type", text))

    def press(self, key: str) -> None:
        self.log.append(("press", key))

    def hotkey(self, keys: Sequence[str]) -> None:
        self.log.append(("hotkey", *keys))

    def scroll(self, clicks: int) -> None:
        self.log.append(("scroll", clicks))

    def is_key(self, key: str) -> bool:
        return key in {"enter", "esc", "space", "delete", "ctrl", "alt", "win", "r", "a", "f4"}

    def clipboard_get(self) -> str:
        return self.clipboard

    def clipboard_set(self, text: str) -> None:
        self.clipboard = text


class FakeOverlay:
    def __init__(self) -> None:
        self.prompts: list[str | None] = []
        self.looks: list[tuple[str, str]] = []

    def ring(self, x: int, y: int) -> None: ...
    def tags(self, rects: dict[int, Rect]) -> None: ...
    typing = writing = False
    covers = staticmethod(lambda x, y: False)

    def show(self, look: str, text: str = "") -> None:
        self.looks.append((look, text))

    def rest(self, look: str) -> None: ...
    def make_way(self, points: Sequence[tuple[int, int]] | None) -> None: ...

    def confirm(self, text: str | None, voice_phrase: str | None = None) -> None:
        self.prompts.append(text)


def make_frame(desktop: FakeDesktop) -> Frame:
    geometry = ScreenGeometry.fit(*MONITORS[0])
    tags, rects = build_tags(desktop.items, geometry)
    image = draw_tags(Image.new("RGB", (1280, 720), "white"), geometry, rects)
    return Frame(image, geometry, desktop.window, tags, rects)


@pytest.fixture(autouse=True)
def _own_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never write into the user's Douglas."""
    for name in ("MISHAPS_FILE", "SERVICES_FILE", "SCOUTED_FILE"):
        monkeypatch.setitem(config.__dict__, name, tmp_path / getattr(config, name).name)


@pytest.fixture(autouse=True)
def _clear_events() -> Iterator[None]:
    ABORT_EVENT.clear()
    INTERRUPT_EVENT.clear()
    yield
    ABORT_EVENT.clear()
    INTERRUPT_EVENT.clear()


@pytest.fixture
def desktop() -> FakeDesktop:
    return FakeDesktop()


@pytest.fixture
def driver() -> FakeInput:
    return FakeInput()
