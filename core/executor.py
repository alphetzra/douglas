"""Runs action chunks: GUI input plus sandboxed file, shell and clipboard tools."""

import ctypes
import os
import re
import shlex
import shutil
import struct
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Any, Literal, Protocol

from PIL import Image

import config
from core import privacy_guard, safety
from core.done_check import action_buttons
from core.airgap import SecurityError
from core.app_map import Command, find_command
from core.apps import find_app
from core.control import CONTROL
from core.drawing import Stroke
from core.files import check_folder, move_files
from core.safety import ABORT_EVENT, INTERRUPT_EVENT, ConfirmationGate
from core.screen_som import TASKBAR_ROLE, Desktop, Fingerprint, Frame, Monitor, ScreenGeometry, Tag, WindowInfo, select_monitor
from core.windows_pages import PAGES
from core.vlm_client import (
    ActionStep, Choose, ClickTag, ClickXY, ClipboardGet, ClipboardSet, DoubleClickTag, HistoryEntry,
    Drag, DrawShape, Hotkey, MoveFiles, OpenApp, OpenSettings, PressKey, ReadFile, RunShell, Scroll, SetCheckbox, SetField,
    TypeText, UseCommand, Wait, WriteFile,
)


# --- Input devices ----------------------------------------------------------
class InputDriver(Protocol):
    def position(self) -> tuple[int, int]: ...
    def move(self, x: int, y: int) -> None: ...
    def click(self, x: int, y: int, count: int) -> None: ...
    def drag(self, points: Sequence[tuple[int, int]], check: Callable[[], None]) -> None: ...
    def stroke(self, points: Sequence[tuple[int, int]]) -> None: ...
    def type_text(self, text: str) -> None: ...
    def paste(self, text: str) -> None: ...
    def press(self, key: str) -> None: ...
    def hotkey(self, keys: Sequence[str]) -> None: ...
    def scroll(self, clicks: int) -> None: ...
    def is_key(self, key: str) -> bool: ...
    def clipboard_get(self) -> str: ...
    def clipboard_set(self, text: str) -> None: ...


class SystemInput:
    """Real mouse, keyboard and clipboard."""

    def __init__(self) -> None:
        import pyautogui
        import pyperclip
        from pynput.keyboard import Controller

        pyautogui.PAUSE = 0.001
        self._gui = pyautogui
        self._clipboard = pyperclip
        self._keyboard = Controller()

    def position(self) -> tuple[int, int]:
        x, y = self._gui.position()
        return int(x), int(y)

    def move(self, x: int, y: int) -> None:
        if config.IS_WINDOWS:
            self._glide(x, y, pause=0.002)  # a real movement, so that the program notices it
        else:
            self._gui.moveTo(x, y)

    def click(self, x: int, y: int, count: int) -> None:
        """Press and release like a finger: some programs miss a click without any length."""
        self.move(x, y)
        for number in range(count):
            if number:
                time.sleep(0.03)
            self._gui.mouseDown()
            time.sleep(config.PRESS_S)
            self._gui.mouseUp()

    def drag(self, points: Sequence[tuple[int, int]], check: Callable[[], None]) -> None:
        """Follow ``points`` with the button held; ``check`` may raise to stop midway."""
        self._glide(*points[0])
        self._gui.mouseDown()
        try:
            for (x0, y0), (x1, y1) in zip(points, points[1:]):
                parts = max(1, max(abs(x1 - x0), abs(y1 - y0)) // 25)
                for part in range(1, parts + 1):
                    check()
                    self._glide(x0 + (x1 - x0) * part // parts, y0 + (y1 - y0) * part // parts)
        finally:
            self._gui.mouseUp()

    def stroke(self, points: Sequence[tuple[int, int]]) -> None:
        """One quick brush stroke. The caller checks for a stop between strokes."""
        self._glide(*points[0], pause=0.001)
        self._gui.mouseDown()
        try:
            for x, y in points[1:]:
                self._glide(x, y, pause=0.001)
        finally:
            self._gui.mouseUp()

    def _glide(self, x: int, y: int, pause: float = 0.012) -> None:
        """Move with a real mouse event. Paint ignores a cursor that is merely placed."""
        if not config.IS_WINDOWS:
            self._gui.moveTo(x, y)
            time.sleep(pause)
            return
        user32 = ctypes.windll.user32
        left, top, width, height = (user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))
        # Absolute coordinates run from 0 to 65535 across all monitors together.
        user32.mouse_event(0x0001 | 0x8000 | 0x4000, ((x - left) * 65536 + 32768) // width,
                           ((y - top) * 65536 + 32768) // height, 0, 0)
        time.sleep(pause)

    def paste(self, text: str) -> None:
        """Put in a longer text in one piece. What you had copied comes back afterwards."""
        try:
            before = self._clipboard.paste()
        except Exception:  # the clipboard holds a picture or files, or is in use
            before = None
        self._clipboard.copy(text.replace("\r", "").replace("\n", "\r\n") if config.IS_WINDOWS else text)
        self.hotkey(["ctrl", "v"])
        time.sleep(0.25)  # the program reads the clipboard only now
        if before:
            self._clipboard.copy(before)

    def type_text(self, text: str) -> None:
        # pynput sends Unicode, so umlauts and symbols work on any layout.
        for char in text:
            if CONTROL.held:
                CONTROL.wait(lambda: ABORT_EVENT.is_set() or INTERRUPT_EVENT.is_set())
            if ABORT_EVENT.is_set() or INTERRUPT_EVENT.is_set():
                return
            self._keyboard.type(char)
            time.sleep(0.0005)

    def press(self, key: str) -> None:
        self._gui.press(key)

    def hotkey(self, keys: Sequence[str]) -> None:
        self._gui.hotkey(*keys, interval=0.005)

    def scroll(self, clicks: int) -> None:
        self._gui.scroll(clicks * (120 if config.IS_WINDOWS else 1))

    def is_key(self, key: str) -> bool:
        return self._gui.isValidKey(key)

    def clipboard_get(self) -> str:
        return self._clipboard.paste()

    def clipboard_set(self, text: str) -> None:
        self._clipboard.copy(text)


# Clicking one of these in the middle of a batch only selects it, so there is nothing to wait for.
_ENTRIES = frozenset({"ListItem", "TreeItem", "DataItem"})
_COMPLAINT = re.compile(r"(?i)\b(?:please|must|required|invalid|not valid|error|missing|failed|"
                        r"try again|cannot|can't|could not)\b")


# --- File sandbox -----------------------------------------------------------
_RESERVED = re.compile(r"(?i)^(?:con|prn|aux|nul|conin\$|conout\$|com\d|lpt\d)(?:\..*)?$")


def resolve_in_workspace(path: str, workspace: Path = config.WORKSPACE_DIR) -> Path:
    """Resolve a relative path, refusing anything outside the workspace."""
    windows = PureWindowsPath(path)
    # Checked before resolve(): resolving a UNC path would contact its server.
    if (windows.drive or windows.root or path.startswith("~") or ":" in path
            or "\x00" in path or any(_RESERVED.match(part) for part in windows.parts)):
        raise SecurityError(f"Path is outside the workspace: {path!r}")
    root = workspace.resolve()
    target = (root / path.replace("\\", "/")).resolve()
    if target == root or not target.is_relative_to(root):
        raise SecurityError(f"Path is outside the workspace: {path!r}")
    return target


# --- Shell sandbox ----------------------------------------------------------
def split_command(command: str) -> list[str]:
    """Split a command line into arguments without involving any shell."""
    if any(char in command for char in "\r\n\x00"):
        raise SecurityError("Shell commands must be a single line")
    if not config.IS_WINDOWS:
        return shlex.split(command)
    if not command.strip():
        return []
    shell32, kernel32 = ctypes.WinDLL("shell32"), ctypes.WinDLL("kernel32")
    shell32.CommandLineToArgvW.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_int)]
    shell32.CommandLineToArgvW.restype = ctypes.POINTER(ctypes.c_wchar_p)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    count = ctypes.c_int()
    values = shell32.CommandLineToArgvW(command.strip(), ctypes.byref(count))
    if not values:
        raise SecurityError("The command line could not be parsed")
    try:
        return [values[index] or "" for index in range(count.value)]
    finally:
        kernel32.LocalFree(values)


def validate_command(command: str) -> list[str]:
    """Return a safe argv whose first item is a full path, or raise."""
    argv = split_command(command)
    if not argv:
        raise SecurityError("Empty command")
    for argument in argv:
        if "://" in argument or argument.startswith(("\\\\", "//")):
            raise SecurityError("Network addresses are not allowed in commands")
    executable = shutil.which(argv[0])
    if executable is None:
        raise SecurityError(f"Program not found: {argv[0]!r}")
    # Resolving follows links, so an alias cannot hide a denied program.
    program = Path(executable).resolve()
    names = {Path(argv[0]).name.lower(), Path(executable).name.lower(), program.name.lower()}
    for name in names:
        stem = name.removesuffix(".exe")
        if {stem, re.sub(r"[-\d.]+$", "", stem)} & config.DENIED_EXECUTABLES:
            raise SecurityError(f"{stem} is not allowed: shells, interpreters and network "
                                "tools would bypass the sandbox")
    if config.IS_WINDOWS and program.suffix.lower() != ".exe":
        raise SecurityError("Only .exe programs may be run")  # .bat would start cmd.exe
    if program.is_relative_to(config.WORKSPACE_DIR.resolve()):
        raise SecurityError("Programs inside the workspace may not be run")
    return [str(program), *argv[1:]]


def is_gui_program(path: str) -> bool:
    """True for Windows GUI executables, which should be launched, not awaited."""
    if not config.IS_WINDOWS:
        return False
    try:
        with open(path, "rb") as file:
            header = file.read(4096)
        offset = struct.unpack_from("<I", header, 0x3C)[0]
        return struct.unpack_from("<H", header, offset + 24 + 68)[0] == 2
    except (OSError, struct.error):
        return False


_SECRET_ENV = re.compile(r"(?i)key|token|secret|passw|credential")


def child_environment() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not _SECRET_ENV.search(k)}
    # Child processes are outside the socket lock. A dead proxy stops the many
    # programs that honour these variables; SECURITY_AUDIT.md covers the rest.
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        env[name] = env[name.lower()] = "http://127.0.0.1:9"
    return env


def run_command(argv: Sequence[str], timeout_s: float = config.SHELL_TIMEOUT_S) -> tuple[bool, str]:
    """Run a validated argv. Returns (success, scrubbed output)."""
    config.WORKSPACE_DIR.mkdir(exist_ok=True)
    options: dict[str, Any] = {
        "cwd": config.WORKSPACE_DIR, "env": child_environment(),
        "stdin": subprocess.DEVNULL, "shell": False,
    }
    if is_gui_program(argv[0]):
        subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options)
        return True, "program started"
    if config.IS_WINDOWS:
        options["creationflags"] = subprocess.CREATE_NO_WINDOW
    process = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **options)
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            raw, _ = process.communicate(timeout=0.1)
            break
        except subprocess.TimeoutExpired:
            if ABORT_EVENT.is_set() or time.monotonic() > deadline:
                process.kill()
                process.communicate()
                return False, "stopped: aborted" if ABORT_EVENT.is_set() else "stopped: timed out"
    text = raw.decode("oem" if config.IS_WINDOWS else "utf-8", "replace").strip()
    return (process.returncode == 0,
            privacy_guard.scrub(text)[: config.MAX_TOOL_OUTPUT_CHARS]
            or f"exit code {process.returncode}")


# --- Chunk executor ---------------------------------------------------------
StopReason = Literal[
    "completed", "aborted", "interrupted", "denied", "failed", "changed", "no_effect"]


@dataclass
class ChunkOutcome:
    stopped: StopReason = "completed"
    history: list[HistoryEntry] = field(default_factory=list)
    executed: list[ActionStep] = field(default_factory=list)


class _Stop(Exception):
    def __init__(self, reason: StopReason, message: str) -> None:
        super().__init__(message)
        self.reason: StopReason = reason


class Executor:
    def __init__(
        self, desktop: Desktop, driver: InputDriver, gate: ConfirmationGate,
        monitors: Sequence[Monitor], highlight: Callable[[int, int], None],
        workspace: Path = config.WORKSPACE_DIR, settle_s: float = config.SETTLE_S,
        fingerprint: Callable[[], Fingerprint] | None = None, dry_run: bool = False,
        make_way: Callable[[Sequence[tuple[int, int]] | None], None] = lambda points: None,
        commands: Callable[[str], list[Command]] = lambda process: [],
    ) -> None:
        self._desktop = desktop
        self._driver = driver
        self._gate = gate
        self._monitors = monitors
        self._highlight = highlight
        self._make_way = make_way  # moves Douglas's own display out of the way of a click
        self._commands = commands  # what is known about a program's menus
        self._workspace = workspace
        self._settle_s = settle_s
        self._fingerprint = fingerprint
        self._dry_run = dry_run
        self._ineffective: ActionStep | None = None
        self._selected_entry: str | None = None  # the list entry clicked last in this batch
        self._paste_warned = False  # since the last copy or cut
        self._pending: deque[ActionStep] = deque()
        self._shape: tuple[int, tuple[int, int, int, int]] = (0, (0, 0, 0, 0))  # window and box
        self._streaming = False  # further steps are still being written
        self._lock = threading.Lock()
        self._pressed: dict[str, bool] = {}  # once-only buttons; True after one warning
        self._written: list[str] = []  # beginnings of the longer texts put in for this task

    @property
    def ordered_something(self) -> bool:
        """Whether a button that books, sends or pays was pressed, so a task must not run twice."""
        return any(re.match(config.ONCE_ONLY_BUTTONS, label.strip(), re.IGNORECASE)
                   for label in self._pressed)

    def begin_task(self) -> None:
        """Forget which buttons were pressed for the task before."""
        self._pressed.clear()
        self._written.clear()

    def clear_pending(self) -> None:
        """Drop every queued step. Called from the kill-switch thread."""
        with self._lock:
            self._pending.clear()

    def opens_quietly(self, app: str) -> bool:
        """Whether a program may be opened without asking the user."""
        return self._open_reason(app) is None

    def execute(self, actions: Sequence[ActionStep], frame: Frame,
                more: Callable[[], ActionStep | None] | None = None) -> ChunkOutcome:
        """Run a chunk, re-checking every safety condition before each step.

        ``more`` supplies further steps one by one while the model still writes them.

        Raises PrivacyBlocked if a blocked window becomes active.
        """
        if self._dry_run:
            raise SecurityError("Dry-run mode never executes actions")
        outcome = ChunkOutcome()
        with self._lock:
            self._pending = deque(actions)
            self._streaming = more is not None
        first = True
        self._selected_entry = None
        try:
            while True:
                self._check_stop()
                with self._lock:
                    step = self._pending.popleft() if self._pending else None
                if step is None and more is not None:
                    step = more()
                    self._check_stop()  # the user may have stopped it during the wait
                if step is None:
                    if self._streaming:  # now it is known that the last step was the last
                        self._streaming = False
                        self._rest()
                    break
                window = self._desktop.active_window()
                privacy_guard.assert_window_allowed(window.title)
                if window.handle != frame.window.handle:
                    # The model planned for another window; never type blindly into this one.
                    raise _Stop("changed", "Another window became active; look again")
                outcome.history.append(self._run(step, frame, first))
                outcome.executed.append(step)
                first = False
                if isinstance(step, DoubleClickTag) and (self._pending or more is not None):
                    self._wait_for_title(window)
        except _Stop as stop:
            outcome.stopped = stop.reason
            outcome.history.append(HistoryEntry(str(stop)))
        except (SecurityError, OSError, ValueError) as error:
            outcome.stopped = "failed"
            outcome.history.append(HistoryEntry(f"FAILED: {privacy_guard.scrub(str(error))}"))
        finally:
            self._streaming = False
            self.clear_pending()
            self._make_way(None)
        if len(outcome.history) > 6:  # one line, or a long batch would push out older facts
            done = outcome.history[:-1]
            if not any(entry.output for entry in done):
                text = "; ".join(entry.summary for entry in done)
                outcome.history[:-1] = [HistoryEntry(f"{len(done)} steps done: {text[:1500]}")]
        return outcome

    def undo(self, times: int) -> None:
        """Take back the last changes in the active window, as Ctrl+Z does."""
        for _ in range(min(max(times, 1), 10)):
            self._check_stop()
            self._driver.hotkey(["ctrl", "z"])
            self._pause(min(self._settle_s, 0.05))

    def select(self, x: int, y: int) -> None:
        """Click a list entry only to see what it says, with the usual stop checks."""
        self._check_stop()
        self._make_way([(x, y)])
        try:
            x, y = self._avoid_corner(x, y)
            self._driver.click(x, y, 1)
        finally:
            self._make_way(None)

    def paint(self, strokes: Sequence[Stroke], window: WindowInfo, brush: tuple[int, int] | None,
              progress: Callable[[int], None] = lambda percent: None) -> ChunkOutcome:
        """Thousands of short strokes, ordered by colour, at full speed."""
        if self._dry_run:
            raise SecurityError("Dry-run mode never executes actions")
        outcome = ChunkOutcome()
        colour: tuple[int, int] | None = None
        self._make_way([p for stroke in strokes for p in stroke.points]
                       + [stroke.swatch for stroke in strokes if stroke.swatch]
                       + ([brush] if brush else []))
        try:
            if brush is not None:
                self._check_canvas(window)
                self._driver.click(*brush, 1)
                self._pause(self._settle_s)
            for number, stroke in enumerate(strokes):
                if number % 20 == 0 or CONTROL.held:
                    self._check_canvas(window)
                if number % 400 == 0:
                    progress(100 * number // len(strokes))
                if stroke.swatch is not None and stroke.swatch != colour:
                    self._check_canvas(window)
                    self._driver.click(*stroke.swatch, 1)
                    self._pause(min(self._settle_s, 0.12))
                    colour = stroke.swatch
                self._driver.stroke(stroke.points)
            outcome.history.append(HistoryEntry(f"painted {len(strokes)} strokes"))
        except _Stop as stop:
            outcome.stopped = stop.reason
            outcome.history.append(HistoryEntry(str(stop)))
        finally:
            self._make_way(None)
        return outcome

    def draw(self, strokes: Sequence[Stroke], window: WindowInfo,
             brush: tuple[int, int] | None) -> ChunkOutcome:
        """Draw a planned picture, with the same stop and window checks as any step."""
        if self._dry_run:
            raise SecurityError("Dry-run mode never executes actions")
        outcome = ChunkOutcome()
        colour: tuple[int, int] | None = None
        self._make_way([point for stroke in strokes for point in (
            *stroke.points, *([stroke.swatch] if stroke.swatch else []))]
            + ([brush] if brush else []))
        try:
            if brush is not None:
                self._check_canvas(window)
                self._driver.click(*brush, 1)
                self._pause(self._settle_s)
            for stroke in strokes:
                self._check_canvas(window)
                if stroke.swatch is not None and stroke.swatch != colour:
                    self._driver.click(*stroke.swatch, 1)
                    self._pause(self._settle_s)
                    self._check_canvas(window)
                    colour = stroke.swatch
                self._highlight(*stroke.points[0])
                self._driver.drag(stroke.points, self._check_stop)
                outcome.history.append(HistoryEntry(f"drew {stroke.name}"))
        except _Stop as stop:
            outcome.stopped = stop.reason
            outcome.history.append(HistoryEntry(str(stop)))
        finally:
            self._make_way(None)
        return outcome

    def _check_canvas(self, window: WindowInfo) -> None:
        self._check_stop()
        active = self._desktop.active_window()
        privacy_guard.assert_window_allowed(active.title)
        if active.handle != window.handle:
            raise _Stop("changed", "Another window became active while drawing")

    def preview(self, actions: Sequence[ActionStep], frame: Frame) -> list[str]:
        """Describe each step and how the gate would treat it. Changes nothing.

        Later steps are judged against the current screen, so their real
        treatment can differ once earlier steps have changed it.
        """
        lines: list[str] = []
        for number, step in enumerate(actions, start=1):
            try:
                text, reason = self._describe(step, frame)
                verdict = f"would ask first: {reason}" if reason else "would run without asking"
            except (SecurityError, OSError, ValueError) as error:
                text, verdict = step.type, f"would be REFUSED: {error}"
            lines.append(privacy_guard.scrub(f"{number}. {text} -> {verdict}"))
        return lines

    def _describe(self, step: ActionStep, frame: Frame) -> tuple[str, str | None]:
        match step:
            case ClickTag(tag=tag_id) | DoubleClickTag(tag=tag_id):
                tag = self._tag(frame, tag_id)
                self._highlight(tag.center_x, tag.center_y)
                return (f"{step.type} {tag.role} '{tag.label[:60]}'",
                        self._click_reason(tag.center_x, tag.center_y, tag.label, frame, tag.role))
            case ClickXY(x=x, y=y, target=target):
                native = frame.geometry.normalized_to_native(x, y)
                self._highlight(*native)
                return (f"click_xy ({x}, {y}) '{target[:60]}'",
                        self._click_reason(*native, target, frame))
            case TypeText(text=text):
                return f"type '{text[:80]}'", self._typing_reason(text)
            case PressKey(key=key):
                key = self._known_key(key)
                return f"press {key}", self._keys_reason([key])
            case Hotkey(keys=keys):
                keys = [self._known_key(key) for key in keys]
                return f"press {'+'.join(keys)}", self._keys_reason(keys)
            case MoveFiles(names=names, folder=folder, keep_original=copy):
                check_folder(self._open_folder(frame))
                return (f"{'copy' if copy else 'move'} {', '.join(names)[:200] or 'nothing'} into "
                        f"'{folder}'", None)
            case UseCommand(command=name):
                known = find_command(name, self._commands(frame.window.process))
                return f"use the command '{known.path}'", self._command_reason(known, frame)
            case RunShell(command=command):
                validate_command(command)
                return f"run_shell '{command[:120]}'", self._shell_reason(command)
            case ReadFile(path=path):
                resolve_in_workspace(path, self._workspace)
                return f"read_file {path}", None
            case WriteFile(path=path, content=content):
                _, reason = self._write_target(path)
                return f"write_file {path} ({len(content)} characters)", reason
            case ClipboardSet(text=text):
                return f"copy {len(text)} characters to the clipboard", None
            case Scroll(direction=direction, amount=amount):
                return f"scroll {direction} {amount}", None
            case OpenApp(app=app):
                return f"open {app}", self._open_reason(app)
            case OpenSettings(page=page):
                return f"open the Windows settings for {page}", None
            case SetField(tag=tag_id, text=text):
                tag = self._field(frame, tag_id)
                return (f"fill '{tag.label[:60]}' with '{text[:80]}'",
                        self._click_reason(tag.center_x, tag.center_y, tag.label, frame)
                        or self._typing_reason(text))
            case SetCheckbox(tag=tag_id, on=on):
                tag = self._checkbox(frame, tag_id)
                return (f"switch '{tag.label[:60]}' {'on' if on else 'off'}",
                        self._click_reason(tag.center_x, tag.center_y, tag.label, frame))
            case Choose(option=option):
                return f"choose '{option}'", self._choose_reason(option, frame)
            case Drag(path=path):
                points = self._drag_points(path, frame)
                self._highlight(*points[0])
                return f"drag through {len(points)} points", self._drag_reason(points, frame)
            case DrawShape(shape=shape, box=box):
                self._shape_tool(shape, frame)
                return f"draw a {shape} in {box}", self._drag_reason(self._shape_points(step, frame), frame)
            case Wait(seconds=seconds):
                return f"wait {seconds:g} s", None
        return "read the clipboard", None

    # Guards
    def _check_stop(self) -> None:
        """Every step passes here. A pause waits in this place, so the plan stays as it is."""
        if CONTROL.held:
            CONTROL.wait(lambda: ABORT_EVENT.is_set() or INTERRUPT_EVENT.is_set())
        if not ABORT_EVENT.is_set() and safety.in_corner(self._driver.position(), self._monitors):
            ABORT_EVENT.set()
        if ABORT_EVENT.is_set():
            raise _Stop("aborted", "ABORTED by the user")
        if INTERRUPT_EVENT.is_set():
            raise _Stop("interrupted", "INTERRUPTED by the user speaking")

    def _pause(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self._check_stop()
            time.sleep(min(0.02, seconds))

    def _rest(self, before: Fingerprint | None = None) -> None:
        """Wait until the screen stands still, at most SETTLE_S.

        With ``before``, first wait for a change: a shortcut may take a moment to show.
        """
        if self._fingerprint is None or self._settle_s <= 0:
            self._pause(self._settle_s)
            return
        deadline = time.monotonic() + self._settle_s
        last = self._fingerprint()
        changed = before is None or last.changed_cells(before) > 0
        while time.monotonic() < deadline:
            self._pause(0.015)
            now = self._fingerprint()
            if changed and now.changed_cells(last) == 0:
                return
            changed = changed or now.changed_cells(last) > 0
            last = now

    def _more_to_come(self) -> bool:
        with self._lock:
            return bool(self._pending) or self._streaming

    def _act(
        self, step: ActionStep, check: bool, perform: Callable[[], None],
        timeout_s: float | None = None,
    ) -> None:
        """Perform input, then make sure the screen reacted before going on."""
        shortcut = isinstance(step, (Hotkey, PressKey)) and self._settle_s > 0
        before = self._fingerprint() if (check or shortcut) and self._fingerprint else None
        perform()
        if not check:
            self._ineffective = None
            if shortcut or not self._more_to_come():
                self._rest(before)
            return
        if before is not None and not self._screen_reacted(
                before, timeout_s or config.EFFECT_TIMEOUT_S):
            # The second time in a row it goes on: some steps rightly change nothing.
            if step != self._ineffective:
                self._ineffective = step
                hint = ("Some buttons show no confirmation: if nothing else is missing, reply done "
                        "instead of pressing it again" if isinstance(step, ClickTag)
                        else "It may still be working, so look before repeating it")
                raise _Stop("no_effect", f"{step.type}: no visible change yet. {hint}")
        self._ineffective = None
        # A click followed by more clicks has just been seen to work. The rest may need a moment.
        if not (isinstance(step, (ClickTag, SetCheckbox)) and self._more_to_come()):
            self._rest()

    def _screen_reacted(self, before: Fingerprint, timeout_s: float) -> bool:
        assert self._fingerprint is not None
        deadline = time.monotonic() + timeout_s
        while True:
            self._check_stop()
            if self._fingerprint().changed_cells(before) > 0:
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.01)

    def _confirm(self, description: str) -> None:
        window = self._desktop.active_window().handle
        if not self._gate.request(privacy_guard.scrub(description)):
            self._check_stop()
            raise _Stop("denied", f"DENIED by the user: {description[:120]}")
        if self._desktop.active_window().handle != window:
            raise _Stop("changed", "The active window changed during confirmation; look again")

    # Steps
    def _run(self, step: ActionStep, frame: Frame, first: bool) -> HistoryEntry:
        match step:
            case ClickTag(tag=tag_id) | DoubleClickTag(tag=tag_id):
                tag = self._tag(frame, tag_id)
                if tag.role == "Button" and tag.label.lower() in ("paste", "copy", "cut"):
                    if tag.label.lower() == "paste":
                        self._check_paste(frame)
                    else:
                        self._paste_warned = False
                once = tag.role == "Button" and isinstance(step, ClickTag) and re.match(
                    config.ONCE_ONLY_BUTTONS, tag.label.strip(), re.IGNORECASE)
                if once:
                    self._check_repeat(tag.label, frame)
                selects = (tag.role in _ENTRIES and isinstance(step, ClickTag)
                           and self._more_to_come())
                self._click(step, tag.center_x, tag.center_y, tag.label, frame,
                            stale_check=not first,
                            effect_check=tag.role != "Edit" and not selects,
                            timeout_s=config.LAUNCH_TIMEOUT_S if tag.role == TASKBAR_ROLE
                            else None)
                if once:
                    self._pressed.setdefault(tag.label, False)
                if tag.role == "ListItem" and isinstance(step, ClickTag):
                    self._selected_entry = tag.label[:60]
                return HistoryEntry(f"{step.type} {tag.role} '{tag.label[:60]}'")
            case ClickXY(x=x, y=y, target=target):
                native = frame.geometry.normalized_to_native(x, y)
                self._click(step, *native, target, frame, stale_check=False, effect_check=True)
                return HistoryEntry(f"click_xy ({x}, {y}) '{target[:60]}'")
            case TypeText(text=text):
                labels = self._desktop.focused_labels()
                self._check_address(text, labels)
                self._check_file_name(text, labels)
                self._confirm_if(self._typing_reason(text))
                if len(text) >= config.PASTE_FROM:
                    self._check_twice(text)
                    self._act(step, True, lambda: self._driver.paste(text))
                    self._written.append(self._beginning(text))
                else:
                    self._act(step, True, lambda: self._driver.type_text(text))
                return HistoryEntry(f"typed '{privacy_guard.scrub(text)[:60]}'")
            case PressKey(key=key):
                key = self._known_key(key)
                self._confirm_if(self._keys_reason([key]))
                self._act(step, key == "enter", lambda: self._driver.press(key))
                return HistoryEntry(f"pressed {key}")
            case Hotkey(keys=keys):
                keys = [self._known_key(key) for key in keys]
                if set(keys) == {"ctrl", "v"}:
                    self._check_paste(frame)
                elif set(keys) in ({"ctrl", "c"}, {"ctrl", "x"}):
                    self._paste_warned = False
                self._confirm_if(self._keys_reason(keys))
                self._act(step, False, lambda: self._driver.hotkey(keys))
                return HistoryEntry(f"pressed {'+'.join(keys)}")
            case Scroll(direction=direction, amount=amount):
                clicks = amount if direction == "up" else -amount
                self._make_way([self._driver.position()])
                self._act(step, True, lambda: self._driver.scroll(clicks))
                return HistoryEntry(f"scrolled {direction} {amount}")
            case RunShell(command=command):
                argv = validate_command(command)
                self._confirm(self._shell_reason(command))
                success, output = run_command(argv)
                self._check_stop()
                return HistoryEntry(
                    f"run_shell '{privacy_guard.scrub(command)[:80]}' "
                    f"{'succeeded' if success else 'FAILED'}", output)
            case ReadFile(path=path):
                return self._read_file(path)
            case WriteFile(path=path, content=content):
                return self._write_file(path, content)
            case ClipboardGet():
                text = privacy_guard.scrub(self._driver.clipboard_get())
                return HistoryEntry("read the clipboard", text[: config.MAX_TOOL_OUTPUT_CHARS])
            case ClipboardSet(text=text):
                self._driver.clipboard_set(text)
                return HistoryEntry(f"copied {len(text)} characters to the clipboard")
            case OpenApp(app=app):
                return self._open(app)
            case OpenSettings(page=page):
                before = self._desktop.active_window()
                self._desktop.open_settings(PAGES[page])
                deadline = time.monotonic() + config.APP_START_TIMEOUT_S / 2
                while time.monotonic() < deadline and self._desktop.active_window() == before:
                    self._pause(0.05)  # an open settings window may only change its page
                    if before.process in ("systemsettings", "applicationframehost"):
                        self._pause(self._settle_s * 2)
                        break
                self._pause(self._settle_s * 2)
                return HistoryEntry(f"opened the Windows settings for {page}")
            case SetField(tag=tag_id, text=text):
                return self._set_field(step, self._field(frame, tag_id), text, frame, first)
            case SetCheckbox(tag=tag_id, on=on):
                tag = self._checkbox(frame, tag_id)
                word = "on" if on else "off"
                if word in tag.state.split(", "):
                    return HistoryEntry(f"'{tag.label[:60]}' was already {word}, which is right")
                self._click(step, tag.center_x, tag.center_y, tag.label, frame,
                            stale_check=not first, effect_check=True)
                return HistoryEntry(f"switched '{tag.label[:60]}' {word}")
            case Choose(option=option, tag=choice_tag):
                self._confirm_if(self._choose_reason(option, frame))
                box = self._tag(frame, choice_tag) if choice_tag is not None else None
                if box is not None:
                    self._make_way([(box.center_x, box.center_y)])
                chosen = self._desktop.choose(
                    frame.window, option, (box.center_x, box.center_y) if box else None)
                self._rest()
                return HistoryEntry(f"chose '{privacy_guard.scrub(chosen)[:60]}'")
            case DrawShape(shape=shape, box=box):
                return self._draw_shape(step, shape, frame)
            case Drag(path=path):
                points = self._drag_points(path, frame)
                self._let_go_of_shape(points[0], frame)
                self._make_way(points)
                self._confirm_if(self._drag_reason(points, frame))
                self._highlight(*points[0])
                self._act(step, True, lambda: self._driver.drag(points, self._check_stop))
                return HistoryEntry(f"dragged from {path[0]} to {path[-1]} "
                                    f"through {len(path)} points")
            case MoveFiles(names=names, folder=folder, keep_original=copy):
                done = move_files(self._open_folder(frame), names, folder, copy)
                if not self._more_to_come():
                    self._rest()
                return HistoryEntry(done)
            case UseCommand(command=name):
                command = find_command(name, self._commands(frame.window.process))
                last = command.path.split(" > ")[-1]
                if re.match(config.ONCE_ONLY_BUTTONS, last, re.IGNORECASE):
                    self._check_repeat(last, frame)
                self._confirm_if(self._command_reason(command, frame))
                before = self._fingerprint() if self._fingerprint else None
                self._desktop.run_command(frame.window, command)
                self._pressed.setdefault(last, False)
                self._rest(before)
                return HistoryEntry(f"used the command '{command.path}'")
            case Wait(seconds=seconds):
                self._pause(seconds)
                return HistoryEntry(f"waited {seconds:g} s")
        raise ValueError(f"Unsupported action: {step!r}")

    @staticmethod
    def _beginning(text: str) -> str:
        return re.sub(r"[^a-z]", "", text.lower())[:60]

    def _check_twice(self, text: str) -> None:
        """A text that is in the document already must not be put into it a second time."""
        if self._beginning(text) in self._written:
            raise ValueError("this text is already in the document. Do not put it in again. If it has to "
                             "change, first select all with ctrl+a, then use set_field or type_text "
                             "with a changed beginning; if it is fine, go on")

    def _open_folder(self, frame: Frame) -> Path:
        folder = self._desktop.folder_of(frame.window)
        if folder is None:
            raise ValueError("move_files needs the folder open in File Explorer, in the active "
                             "window. Open it first, or use the clipboard keys here")
        return folder

    @staticmethod
    def _command_reason(command: Command, frame: Frame) -> str | None:
        risk = safety.find_command_risk(command.path)
        return (f"Use '{command.path}' in {frame.window.process} (high risk: {risk})"
                if risk else None)

    def _check_repeat(self, label: str, frame: Frame) -> None:
        """Ordering or booking again needs a reason: an error on the screen, or the user."""
        if label not in self._pressed or any(
                _COMPLAINT.search(text) and "(old)" not in text for text in frame.texts):
            return
        if not self._pressed[label]:
            self._pressed[label] = True
            raise ValueError(f"you already pressed '{label[:60]}' and no error is shown, so it "
                             "went through. Do not press it again: if the goal is met, reply done "
                             "with no actions. Press it again only to correct a real mistake")
        if safety.find_label_risk([label]) is None:  # otherwise the step asks anyway
            self._confirm(f"Press '{label[:60]}' again. It was already pressed for this task, "
                          "so this may order or book twice")

    def _field(self, frame: Frame, tag_id: int) -> Tag:
        tag = self._tag(frame, tag_id)
        if tag.role not in ("Edit", "ComboBox"):
            raise ValueError(f"badge [{tag_id}] is a {tag.role}, not a field")
        return tag

    @staticmethod
    def _is_address(label: str) -> bool:
        return re.search(r"(?i)\baddress|\badress", label) is not None

    def _check_address(self, text: str, labels: Sequence[str]) -> None:
        """File Explorer hands anything but a path to the web browser, so refuse the rest."""
        if (self._desktop.active_window().process == "explorer"
                and any(map(self._is_address, labels))
                and not re.match(r"[A-Za-z]:[\\/]", text.strip())):
            raise ValueError("the address bar only takes a complete path such as C:\\Users. To open "
                             "a folder you can see, use double_click_tag on it")

    def _check_file_name(self, text: str, labels: Sequence[str]) -> None:
        """While Explorer hides endings, typing one would give "name.txt.txt"."""
        ending = re.search(r"\.[A-Za-z][A-Za-z0-9]{1,4}$", text.strip())
        if ending is None or self._desktop.active_window().process != "explorer":
            return
        for label in labels:  # the name field is labelled with the current name
            if (label and "." not in label and not self._is_address(label)
                    and not re.search(r"(?i)\b(?:search|suche|new folder|neuer ordner)\b", label)):
                stem = text.strip()[:ending.start()]
                if stem in ("", label):
                    raise ValueError(f"the name '{label[:60]}' is already complete, its hidden "
                                     "ending included. Use press_key enter now")
                raise ValueError(
                    f"endings are hidden here ('{label[:60]}' shows none) and are kept by "
                    f"themselves. Type only '{stem[:60]}'")

    def _check_paste(self, frame: Frame) -> None:
        """Question pasting once while an entry is only selected: it would land next to it."""
        if frame.window.process != "explorer" or self._paste_warned:
            return
        entry = self._selected_entry or next(
            (tag.label[:60] for tag in frame.tags.values()
             if tag.role == "ListItem" and "selected" in tag.state.split(", ")), None)
        if entry:
            self._paste_warned = True
            raise ValueError(
                f"'{entry}' is only selected, so this would paste next to it. If the target is "
                "another folder, open it with double_click_tag first. Otherwise paste again")

    def _wait_for_title(self, before: WindowInfo) -> None:
        """After opening something, later steps were planned for a screen that is gone."""
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            self._pause(0.05)
            now = self._desktop.active_window()
            if (now.handle, now.title) != (before.handle, before.title):
                self._pause(self._settle_s)
                raise _Stop("changed", f"It opened, and the window is now '{now.title[:60]}'. "
                                       "The later steps were NOT done; look and continue")

    def _checkbox(self, frame: Frame, tag_id: int) -> Tag:
        tag = self._tag(frame, tag_id)
        if tag.role != "CheckBox":
            raise ValueError(f"badge [{tag_id}] is a {tag.role}, not a checkbox")
        return tag

    def _choose_reason(self, option: str, frame: Frame) -> str | None:
        risk = safety.find_entry_risk(option)
        return f"Choose '{option}' in {frame.window.process} (high risk: {risk})" if risk else None

    def _set_field(self, step: ActionStep, tag: Tag, text: str, frame: Frame, first: bool
                   ) -> HistoryEntry:
        """Replace what a field contains and read it back."""
        self._check_address(text, [tag.label])
        self._check_file_name(text, [tag.label])
        now = self._desktop.field_value(tag.center_x, tag.center_y)
        if now is not None and text and now == text:
            buttons = ", ".join(f"'{name[:30]}'" for name in action_buttons(frame)[:6])
            return HistoryEntry(f"'{tag.label[:60]}' already contains exactly that and is fine. A "
                                "message about it is from before; do not fill it in again. Next: "
                                + (f"press the right button ({buttons})" if buttons
                                   else "do the next part"))
        self._confirm_if(self._typing_reason(text))
        self._click(step, tag.center_x, tag.center_y, tag.label, frame,
                    stale_check=not first, effect_check=False)
        self._driver.hotkey(["ctrl", "a"])
        if len(text) >= config.PASTE_FROM:
            self._driver.paste(text)
        elif text:
            self._driver.type_text(text)
        else:
            self._driver.press("backspace")
        name = tag.label[:60] or "the field"
        value = self._read_back(tag, text)
        if value is not None and text and len(text) <= 300 and not self._same(value, text):
            # Some fields lose letters that arrive too fast. Once more, at a human pace.
            self._driver.hotkey(["ctrl", "a"])
            for char in text:
                self._check_stop()
                self._driver.type_text(char)
                time.sleep(min(self._settle_s, 0.012))
            value = self._read_back(tag, text)
        if not self._more_to_come():
            self._rest()
        if value is not None and not self._same(value, text):
            raise _Stop("no_effect", f"'{name}' now contains "
                                     f"'{privacy_guard.scrub(value)[:60]}', not what was typed")
        after = (". Press enter once to finish" if frame.window.process == "explorer" else "")
        return HistoryEntry(f"filled '{name}' with '{privacy_guard.scrub(text)[:60]}'{after}")

    @staticmethod
    def _same(value: str, text: str) -> bool:
        """Whether a field took a text, also if it wrote it its own way, such as #3A7BD5 or 1,200."""
        if " ".join(value.split()) == " ".join(text.split()):
            return True
        kept, wanted = (re.sub(r"[^0-9a-z]", "", part.casefold()) for part in (value, text))
        return kept == wanted and any(c.isdigit() for c in wanted) and len(wanted) <= 30

    def _read_back(self, tag: Tag, text: str) -> str | None:
        """What the field contains, as soon as it is ``text`` or no longer catching up."""
        deadline = time.monotonic() + self._settle_s
        while True:
            value = self._desktop.field_value(tag.center_x, tag.center_y)
            if value is None:
                self._pause(min(self._settle_s, 0.05))
                return None
            if self._same(value, text) or time.monotonic() >= deadline:
                return value
            self._pause(0.01)

    def _open(self, wanted: str) -> HistoryEntry:
        """Bring an app to the front, starting it if it is not open."""
        self._refuse_private(wanted)
        if self._desktop.switch_to(wanted):
            self._pause(self._settle_s)
            return HistoryEntry(f"{wanted} was open and is now in front")
        app = find_app(wanted, self._desktop.installed_apps())
        self._refuse_private(app.name)
        if self._desktop.switch_to(app.name):
            self._pause(self._settle_s)
            return HistoryEntry(f"{app.name} was open and is now in front")
        self._confirm_if(self._launch_reason(app.name, app.app_id))
        before = self._desktop.active_window().handle
        self._desktop.launch(app)
        deadline = time.monotonic() + config.APP_START_TIMEOUT_S
        other_since: float | None = None
        while time.monotonic() < deadline:
            self._pause(0.2)
            if self._desktop.switch_to(app.name):
                break
            # Some windows carry another name than their app, so accept any new one that stays.
            if self._desktop.active_window().handle in (0, before):
                other_since = None
            elif other_since is None:
                other_since = time.monotonic()
            elif time.monotonic() - other_since > 1.5:
                break
        else:
            return HistoryEntry(f"started {app.name}, but its window is not visible yet; "
                                "wait instead of opening it again")
        self._pause(max(self._settle_s * 3, self._settle_s))  # let it finish drawing
        return HistoryEntry(f"opened {app.name}; it is now in front")

    @staticmethod
    def _refuse_private(name: str) -> None:
        if privacy_guard.blocked_keyword(name):
            raise SecurityError(f"{name} is on the private list, so Douglas does not open it")

    def _open_reason(self, wanted: str) -> str | None:
        """For previews: what opening ``wanted`` would ask, without opening it."""
        self._refuse_private(wanted)
        if wanted.strip().lower() in self._desktop.running_apps():
            return None
        app = find_app(wanted, self._desktop.installed_apps())
        self._refuse_private(app.name)
        return self._launch_reason(app.name, app.app_id)

    @staticmethod
    def _launch_reason(name: str, app_id: str) -> str | None:
        risky = (safety.find_risk(name) or safety.find_risk(PureWindowsPath(app_id).stem)
                 or re.search(config.SENSITIVE_APPS, f"{name} {app_id}", re.IGNORECASE))
        return f"Open {name}, which can change the system" if risky else None

    @staticmethod
    def _drag_points(path: Sequence[Sequence[int]], frame: Frame) -> list[tuple[int, int]]:
        points = [frame.geometry.normalized_to_native(x, y) for x, y in path]
        left, top, right, bottom = frame.window.rect
        if any(not (left <= x < right and top <= y < bottom) for x, y in points):
            raise ValueError("a drag must stay inside the active window")
        return points

    def _drag_reason(self, points: Sequence[tuple[int, int]], frame: Frame) -> str | None:
        if frame.window.process == "explorer":
            return "Drag in File Explorer, which can move files"
        labels = [label for point in (points[0], points[-1])
                  for label in self._desktop.labels_at(*point)]
        risk = safety.find_label_risk(labels)
        return f"Drag in {frame.window.process} (high risk: {risk})" if risk else None

    def _click(
        self, step: ActionStep, x: int, y: int, label: str, frame: Frame,
        stale_check: bool, effect_check: bool, timeout_s: float | None = None,
    ) -> None:
        self._make_way([(x, y)])
        live = self._desktop.labels_at(x, y)
        role = (self._tag(frame, step.tag).role
                if isinstance(step, (ClickTag, DoubleClickTag)) else "")
        if role and label and label not in live:
            moved = self._where_now(label, role, frame)
            if moved is not None:  # the layout shifted since the look at the screen
                x, y = moved
                self._make_way([(x, y)])
                live = self._desktop.labels_at(x, y)
        if stale_check and label and live and label not in live:
            raise _Stop("changed", f"'{label[:60]}' is no longer there; look again")
        self._confirm_if(self._click_reason(x, y, label, frame, role, live))
        self._highlight(x, y)
        x, y = self._avoid_corner(x, y)
        # Move first, so that a hover effect is not mistaken for a reaction.
        self._driver.move(x, y)
        self._pause(min(self._settle_s, 0.03 if effect_check else 0.0))
        folded = isinstance(step, ClickTag) and "collapsed" in self._tag(frame, step.tag).state
        count = 2 if isinstance(step, DoubleClickTag) or folded else 1  # a single click hides why
        if frame.window.process == "explorer" and self._is_address(label):
            # A click opens a nameless menu that takes no text; the shortcut focuses the field.
            self._act(step, False, lambda: self._driver.hotkey(["ctrl", "l"]), timeout_s)
            self._pause(self._settle_s)
            return
        self._act(step, effect_check, lambda: self._driver.click(x, y, count), timeout_s)

    # Shapes
    _TOOLS = {"circle": ("oval", "ellipse", "circle"), "oval": ("oval", "ellipse", "circle"),
              "square": ("rectangle", "square"), "rectangle": ("rectangle", "square"),
              "line": ("line",), "arrow": ("right arrow", "arrow"), "triangle": ("triangle",),
              "star": ("five point star", "5 point star", "star"), "heart": ("heart",)}

    def _shape_tool(self, shape: str, frame: Frame) -> tuple[int, Tag]:
        """The button of the program that draws this shape."""
        buttons = [(number, " ".join(re.findall(r"\w+", tag.label.lower())), tag)
                   for number, tag in frame.tags.items() if tag.role not in (TASKBAR_ROLE, "Edit", "Document")]
        for name in self._TOOLS[shape]:
            for test in (str.__eq__, str.__contains__):
                for number, label, tag in buttons:
                    if label and test(label, name) and "outline" not in label and "fill" not in label:
                        return number, tag
        raise ValueError(f"I see no tool for a {shape}. Open the shapes of the program, or select the tool "
                         "yourself and drag from one corner to the opposite one")

    def _shape_points(self, step: DrawShape, frame: Frame) -> list[tuple[int, int]]:
        x0, y0, x1, y1 = step.box
        left, top = frame.geometry.normalized_to_native(x0, y0)
        right, bottom = frame.geometry.normalized_to_native(x1, y1)
        if step.shape in ("circle", "square"):  # equal sides, around the same middle
            side = min(abs(right - left), abs(bottom - top)) // 2
            middle, centre = (left + right) // 2, (top + bottom) // 2
            left, top, right, bottom = middle - side, centre - side, middle + side, centre + side
        if abs(right - left) + abs(bottom - top) < 8:
            raise ValueError("this box is too small to see. Give left, top, right, bottom of the whole shape")
        return [(left, top), (right, bottom)]

    def _draw_shape(self, step: DrawShape, shape: str, frame: Frame) -> HistoryEntry:
        number, tool = self._shape_tool(shape, frame)
        points = self._shape_points(step, frame)
        canvas = self._desktop.canvas(frame.window)
        if canvas is not None and not all(canvas[0] <= x < canvas[2] and canvas[1] <= y < canvas[3]
                                          for x, y in points):
            g = frame.geometry
            limits = [round((value - start) * 1000 / size) for value, start, size in zip(
                canvas, (g.left, g.top) * 2, (g.width, g.height) * 2)]
            raise ValueError(f"this box is partly outside the drawing area, which is {limits}")
        self._confirm_if(self._drag_reason(points, frame))
        self._let_go_of_shape(None, frame)
        if "selected" not in tool.state and tool.state != "on":
            self._click(ClickTag(type="click_tag", tag=number), tool.center_x, tool.center_y, tool.label,
                        frame, stale_check=False, effect_check=False)
        self._make_way(points)
        self._act(step, True, lambda: self._driver.drag(points, self._check_stop))
        self._shape = frame.window.handle, (*points[0], *points[1])
        return HistoryEntry(f"drew a {shape} in the box {step.box}")

    def let_go(self) -> None:
        """Fix the last shape on the canvas, so that undo takes back the whole shape."""
        if self._shape[0]:
            window = self._desktop.active_window()
            frame = Frame(Image.new("RGB", (1, 1)), ScreenGeometry.fit(
                *select_monitor(self._monitors, window.rect)), window)
            self._let_go_of_shape(None, frame)

    def _let_go_of_shape(self, start: tuple[int, int] | None, frame: Frame) -> None:
        """A new shape stays selected, and a drag that begins in it would move it."""
        window, box = self._shape
        self._shape = 0, (0, 0, 0, 0)
        if window != frame.window.handle or (start is not None and not (
                box[0] - 10 <= start[0] <= box[2] + 10 and box[1] - 10 <= start[1] <= box[3] + 10)):
            return
        area = self._desktop.canvas(frame.window)
        if area is None:
            return
        corners = [(x, y) for y in (area[1] + 6, area[3] - 7) for x in (area[0] + 6, area[2] - 7)
                   if not (box[0] - 14 <= x <= box[2] + 14 and box[1] - 14 <= y <= box[3] + 14)]
        if corners:
            self._make_way(corners[:1])
            self._driver.click(*corners[0], 1)
            self._pause(min(self._settle_s, 0.06))

    def _where_now(self, label: str, role: str, frame: Frame) -> tuple[int, int] | None:
        """The present middle of a control that is not where it was seen. None if unsure."""
        found = [c for c in self._desktop.controls(frame.window) if (c.label, c.role) == (label, role)]
        if len(found) != 1:
            return None
        rect = frame.geometry.clip(found[0].rect)
        return None if rect is None else ((rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2)

    @staticmethod
    def _tag(frame: Frame, tag_id: int) -> Tag:
        tag = frame.tags.get(tag_id)
        if tag is None:
            raise ValueError(f"badge [{tag_id}] does not exist")
        return tag

    def _avoid_corner(self, x: int, y: int) -> tuple[int, int]:
        """Nudge corner targets so the agent cannot trip its own failsafe."""
        if not safety.in_corner((x, y), self._monitors):
            return x, y
        for left, top, width, height in self._monitors:
            if left <= x < left + width and top <= y < top + height:
                inset = config.CORNER_MARGIN_PX + 1
                return (min(max(x, left + inset), left + width - 1 - inset),
                        min(max(y, top + inset), top + height - 1 - inset))
        return x, y

    def _known_key(self, key: str) -> str:
        key = safety.canonical_key(key)
        if not self._driver.is_key(key):
            raise ValueError(f"unknown key {key!r}")
        return key

    # Reasons to ask first. Shared by execution and dry-run, so both always agree.
    def _confirm_if(self, reason: str | None) -> None:
        if reason is not None:
            self._confirm(reason)

    def _click_reason(self, x: int, y: int, label: str, frame: Frame, role: str = "",
                      live: list[str] | None = None) -> str | None:
        # Look at what is under the point now, not only at what was captured.
        if live is None:
            live = self._desktop.labels_at(x, y)
        if role in _ENTRIES and (label in live or not live):
            # The entry itself is under the pointer, not a button inside it.
            risk = next(filter(None, map(safety.find_entry_risk, [label, *live])), None)
        else:
            risk = safety.find_label_risk([label, *live])
        if risk is None:
            return None
        return f"Click '{(label or live[0])[:100]}' in {frame.window.process} (high risk: {risk})"

    def _keys_reason(self, keys: list[str]) -> str | None:
        if safety.keys_are_risky(keys):
            return f"Press {'+'.join(keys)}"
        if "enter" in keys:
            return self._enter_reason("Press enter")
        if keys == ["space"]:
            return self._focus_reason("Press space")
        return None

    def _focus_reason(self, what: str) -> str | None:
        focused = self._desktop.focused_labels()
        risk = safety.find_label_risk(focused)
        return f"{what} on '{focused[0][:100]}' (high risk: {risk})" if risk else None

    def _enter_reason(self, what: str) -> str | None:
        process = self._desktop.active_window().process
        if process in config.TERMINAL_PROCESSES:
            return f"{what} in the terminal ({process})"
        if process in config.MESSAGING_PROCESSES:
            return f"{what} in {process}, which may send a message"
        return self._focus_reason(what)

    def _typing_reason(self, text: str) -> str | None:
        process = self._desktop.active_window().process
        if process in config.TERMINAL_PROCESSES:
            return f"Type into the terminal ({process}): {text[:200]}"
        if "\n" in text or "\r" in text:
            return self._enter_reason("Type text containing Enter")
        return None

    @staticmethod
    def _shell_reason(command: str) -> str:
        risk = safety.find_risk(command)
        return f"Run command{f' (HIGH RISK: {risk})' if risk else ''}: {command}"

    def _read_file(self, path: str) -> HistoryEntry:
        target = resolve_in_workspace(path, self._workspace)
        with target.open("rb") as file:
            data = file.read(config.MAX_FILE_BYTES)
        text = privacy_guard.scrub(data.decode("utf-8", "replace"))
        return HistoryEntry(f"read_file {path}", text[: config.MAX_TOOL_OUTPUT_CHARS])

    def _write_target(self, path: str) -> tuple[Path, str | None]:
        target = resolve_in_workspace(path, self._workspace)
        if target.suffix.lower().rstrip(". ") in config.DENIED_EXTENSIONS:
            raise SecurityError(f"Writing {target.suffix} files is not allowed")
        return target, f"Overwrite workspace file {path}" if target.exists() else None

    def _write_file(self, path: str, content: str) -> HistoryEntry:
        target, reason = self._write_target(path)
        self._confirm_if(reason)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="")
        return HistoryEntry(f"write_file {path} ({len(content)} characters)")
