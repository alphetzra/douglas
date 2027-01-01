"""The island: a small always-on-top window that grows and shrinks with what Douglas is doing.

Two layered Win32 windows with real transparency, the shadow below the body. The body is
clickable only where it is visible. Both are left out of screen captures and never take the
focus, except while the user types into the island. Nothing is drawn while nothing moves.
Files, pictures and words can be dropped on it; while something is dragged it makes itself small.
"""

import ctypes
import math
import queue
import random
import threading
import time
from collections.abc import Callable, Sequence
from ctypes import wintypes as w
from typing import Any, Literal

import numpy as np

import config
from core import shown
from core.screen_som import OVERLAY_TITLE, Monitor
from ui.motion import Spring
from ui.paint import Pixels
from ui.stage import PAD, Given, Scene, SceneMaker, Stage

Look = Literal["idle", "loading", "listen", "heard", "say", "think", "work", "ask",
               "done", "stopped", "failed", "paused"]
RESULTS = ("done", "stopped", "failed")
_MARGIN = 8  # gap to the top edge of the screen
_SIDE = 14  # gap to the side when docked in a corner
_DRAG_START = 6
_LARGEST = (500, 560)  # no look is bigger than this
_WAKE_UP = 0x8001
_LRESULT = ctypes.c_ssize_t
_WNDPROC = ctypes.CFUNCTYPE(_LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)


class _WindowClass(ctypes.Structure):
    _fields_ = [("style", w.UINT), ("proc", _WNDPROC), ("cls_extra", ctypes.c_int),
                ("wnd_extra", ctypes.c_int), ("instance", w.HINSTANCE), ("icon", w.HANDLE),
                ("cursor", w.HANDLE), ("background", w.HANDLE), ("menu", w.LPCWSTR),
                ("name", w.LPCWSTR)]


class _Blend(ctypes.Structure):
    _fields_ = [("op", ctypes.c_byte), ("flags", ctypes.c_byte),
                ("alpha", ctypes.c_ubyte), ("format", ctypes.c_byte)]


class _BitmapInfo(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("width", w.LONG), ("height", w.LONG), ("planes", w.WORD),
                ("bits", w.WORD), ("rest", w.DWORD * 6), ("colours", w.DWORD)]


class _TrackMouse(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("flags", w.DWORD), ("window", w.HWND), ("hover", w.DWORD)]


class _InputSource(ctypes.Structure):
    _fields_ = [("device", ctypes.c_int), ("origin", ctypes.c_int)]


def _api() -> tuple[Any, Any, Any]:
    user32, gdi32, kernel32 = (ctypes.WinDLL(n) for n in ("user32", "gdi32", "kernel32"))
    p, i, u = ctypes.c_void_p, ctypes.c_int, w.UINT
    for library, name, result, arguments in (
        (kernel32, "GetModuleHandleW", w.HMODULE, [w.LPCWSTR]),
        (user32, "DefWindowProcW", _LRESULT, [w.HWND, u, w.WPARAM, w.LPARAM]),
        (user32, "CreateWindowExW", w.HWND, [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, i, i, i, i,
                                             w.HWND, w.HMENU, w.HINSTANCE, p]),
        (user32, "DestroyWindow", w.BOOL, [w.HWND]),
        (user32, "UnregisterClassW", w.BOOL, [w.LPCWSTR, w.HINSTANCE]),
        (user32, "SetWindowPos", w.BOOL, [w.HWND, w.HWND, i, i, i, i, u]),
        (user32, "GetWindowLongW", w.LONG, [w.HWND, i]),
        (user32, "SetWindowLongW", w.LONG, [w.HWND, i, w.LONG]),
        (user32, "SetWindowDisplayAffinity", w.BOOL, [w.HWND, w.DWORD]),
        (user32, "UpdateLayeredWindow", w.BOOL, [w.HWND, w.HDC, p, p, w.HDC, p, w.DWORD, p,
                                                 w.DWORD]),
        (user32, "PeekMessageW", w.BOOL, [p, w.HWND, u, u, u]),
        (user32, "DispatchMessageW", _LRESULT, [p]),
        (user32, "PostMessageW", w.BOOL, [w.HWND, u, w.WPARAM, w.LPARAM]),
        (user32, "MsgWaitForMultipleObjectsEx", w.DWORD, [w.DWORD, p, w.DWORD, w.DWORD, w.DWORD]),
        (user32, "GetDC", w.HDC, [w.HWND]),
        (user32, "ReleaseDC", i, [w.HWND, w.HDC]),
        (user32, "LoadCursorW", w.HANDLE, [w.HINSTANCE, p]),
        (user32, "SetCursor", w.HANDLE, [w.HANDLE]),
        (user32, "SetCapture", w.HWND, [w.HWND]),
        (user32, "GetForegroundWindow", w.HWND, []),
        (user32, "SetForegroundWindow", w.BOOL, [w.HWND]),
        (user32, "SetFocus", w.HWND, [w.HWND]),
        (user32, "IsWindow", w.BOOL, [w.HWND]),
        (user32, "MonitorFromPoint", w.HANDLE, [w.POINT, w.DWORD]),
        (user32, "RegisterHotKey", w.BOOL, [w.HWND, i, u, u]),
        (user32, "UnregisterHotKey", w.BOOL, [w.HWND, i]),
        (user32, "CreatePopupMenu", w.HMENU, []),
        (user32, "AppendMenuW", w.BOOL, [w.HMENU, u, ctypes.c_size_t, w.LPCWSTR]),
        (user32, "TrackPopupMenu", i, [w.HMENU, u, i, i, i, w.HWND, p]),
        (user32, "DestroyMenu", w.BOOL, [w.HMENU]),
        (user32, "GetAsyncKeyState", ctypes.c_short, [i]),
        (user32, "FindWindowW", w.HWND, [w.LPCWSTR, w.LPCWSTR]),
        (user32, "IsWindowVisible", w.BOOL, [w.HWND]),
        (gdi32, "CreateCompatibleDC", w.HDC, [w.HDC]),
        (gdi32, "CreateDIBSection", w.HANDLE, [w.HDC, p, u, p, w.HANDLE, w.DWORD]),
        (gdi32, "SelectObject", w.HANDLE, [w.HDC, w.HANDLE]),
        (gdi32, "DeleteObject", w.BOOL, [w.HANDLE]),
        (gdi32, "DeleteDC", w.BOOL, [w.HDC]),
        (gdi32, "GetDeviceCaps", i, [w.HDC, i]),
    ):
        function = getattr(library, name)
        function.restype, function.argtypes = result, arguments
    return user32, gdi32, kernel32


class _Surface:
    """Memory that Windows can show as a window with per-pixel transparency."""

    def __init__(self, user32: Any, gdi32: Any, window: int) -> None:
        self._user32, self._gdi32, self._window = user32, gdi32, window
        self._dc = gdi32.CreateCompatibleDC(None)
        self._bitmap: int | None = None
        self._empty: int | None = None
        self._memory = np.zeros((0, 0, 4), np.uint8)

    def _reserve(self, width: int, height: int) -> None:
        if height <= self._memory.shape[0] and width <= self._memory.shape[1]:
            return
        width = max(width + 64, self._memory.shape[1])
        height = max(height + 64, self._memory.shape[0])
        info = _BitmapInfo(size=40, width=width, height=-height, planes=1, bits=32)
        bits = ctypes.c_void_p()
        bitmap = self._gdi32.CreateDIBSection(self._dc, ctypes.byref(info), 0,
                                              ctypes.byref(bits), None, 0)
        if not bitmap or not bits.value:
            raise OSError("no memory for the island")
        previous = self._gdi32.SelectObject(self._dc, bitmap)
        if self._bitmap is None:
            self._empty = previous
        else:
            self._gdi32.DeleteObject(self._bitmap)
        self._bitmap = bitmap
        block = (ctypes.c_uint8 * (width * height * 4)).from_address(bits.value)
        self._memory = np.ctypeslib.as_array(block).reshape(height, width, 4)

    def show(self, picture: Pixels, x: int, y: int) -> None:
        height, width = picture.shape[:2]
        self._reserve(width, height)
        area = self._memory[:height, :width]
        scaled = picture * 255 + 0.5
        for channel, source in enumerate((2, 1, 0, 3)):
            area[..., channel] = scaled[..., source]
        blend = _Blend(0, 0, 255, 1)
        self._user32.UpdateLayeredWindow(
            self._window, None, ctypes.byref(w.POINT(x, y)), ctypes.byref(w.SIZE(width, height)),
            self._dc, ctypes.byref(w.POINT(0, 0)), 0, ctypes.byref(blend), 2)

    def close(self) -> None:
        self._memory = np.zeros((0, 0, 4), np.uint8)
        if self._bitmap is not None:
            self._gdi32.SelectObject(self._dc, self._empty)
            self._gdi32.DeleteObject(self._bitmap)
        self._gdi32.DeleteDC(self._dc)


class Island:
    """Thread-safe from outside; everything with a leading underscore runs on its own thread."""

    def __init__(self, monitors: Sequence[Monitor], talks: bool = True, tray: shown.Tray | None = None) -> None:
        self._monitors = list(monitors)
        self._talks = talks  # whether a click may open voice mode or the text field
        self.tray = tray if tray is not None else shown.Tray()  # what the user gave for the next request
        self.tray.on_change = lambda: self._post("tray", None)
        self.on_event: Callable[[str, str], None] = lambda kind, text: None
        self.level: Callable[[], float] = lambda: 0.0
        self.speaking: Callable[[], bool] = lambda: False  # whether Douglas is heard at the moment
        self.capture_excluded = False
        self.hotkey_works = False
        self.running = False
        self.typing = False
        self._queue: queue.SimpleQueue[tuple[str, Any]] = queue.SimpleQueue()
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._window: int | None = None
        self._clear_lock = threading.Lock()
        self._making_way = False
        self._confirming = False

        self._look: tuple[Look, str] = ("idle", "")
        self._rest: Look = "idle"
        self._mood: tuple[str, tuple[str, str]] | None = None  # a text and how the model wants to look with it
        self._blink_at = time.monotonic() + 4.0
        self._until = math.inf
        self._question: tuple[str, str | None] | None = None
        self._typed = ""
        self._carrying = self._over = False  # something is being dragged; it is right above the island
        self._carried_until = 0.0
        self._fetching = False  # a window for choosing something is open
        self._focus_before: int | None = None
        self._hovering = False
        self._pressed: tuple[str | None, bool] | None = None
        self._down_at = (0, 0)
        self._dragging = False
        self._grip = (0.0, 0.0)
        self._monitor: Monitor = next((m for m in self._monitors if m[:2] == (0, 0)),
                                      self._monitors[0])
        self._dock = 0  # -1 left corner, 0 centre, 1 right corner
        self._offset = (Spring.at(0.0, 0.5, 0.78), Spring.at(0.0, 0.5, 0.78))
        self._scale = 1.0
        self._make = SceneMaker(1.0)
        self._stage = Stage(1.0, self._make.idle(False))

    # --- From any thread ----------------------------------------------------
    def start(self) -> bool:
        self._thread = threading.Thread(target=self._run, name="island", daemon=True)
        self._thread.start()
        self._ready.wait(5)
        return self.running

    def stop(self) -> None:
        self._post("stop", None)
        if self._thread is not None:
            self._thread.join(2)

    def show(self, look: Look, text: str = "") -> None:
        """Change the look. An empty text keeps the one shown while thinking."""
        self._post("show", (look, text))

    def rest(self, look: Look) -> None:
        """The look to return to when there is nothing else to say."""
        self._post("rest", look)

    @property
    def writing(self) -> bool:
        """Whether something is already written in the field."""
        return self.typing and bool(self._typed.strip())

    def feel(self, text: str, face: str, pose: str) -> None:
        """How the figure looks for as long as ``text`` is shown."""
        self._post("feel", (text, (face, pose)))

    def confirm(self, text: str | None, voice_phrase: str | None = None) -> None:
        self._confirming = text is not None
        self._apply_click_through()
        self._post("confirm", None if text is None else (text, voice_phrase))

    def make_way(self, points: Sequence[tuple[int, int]] | None) -> None:
        """Let clicks on these points reach the app below; None makes the island solid again.

        Takes effect before it returns, because Douglas clicks right afterwards.
        """
        if points is None:
            self._making_way = False
        else:
            left, top, right, bottom = self._reach()
            self._making_way = any(left <= x < right and top <= y < bottom for x, y in points)
        self._apply_click_through()

    def _post(self, kind: str, data: Any) -> None:
        self._queue.put((kind, data))
        if self._window:
            self._user32.PostMessageW(self._window, _WAKE_UP, 0, 0)

    def _reach(self) -> tuple[float, float, float, float]:
        """The area any look could cover at the current place."""
        width, height = (v * self._scale for v in _LARGEST)
        centre = self._home(width)
        return centre - width / 2, self._monitor[1], centre + width / 2, self._monitor[1] + height

    def covers(self, x: int, y: int) -> bool:
        """Whether a point of the screen lies on the island as it is now."""
        width, height = (size * self._scale for size in self._stage.size())
        centre, top = self._home(width) + self._offset[0].value, self._monitor[1] + self._offset[1].value
        return abs(x - centre) <= width / 2 + 10 and top - 10 <= y <= top + _MARGIN * self._scale + height + 10

    def _apply_click_through(self) -> None:
        if not self._window:
            return
        with self._clear_lock:
            style = self._user32.GetWindowLongW(self._window, -20)
            through = self._making_way and not self._confirming
            wanted = style | 0x20 if through else style & ~0x20
            if wanted != style:
                self._user32.SetWindowLongW(self._window, -20, wanted)

    # --- Window -------------------------------------------------------------
    def _run(self) -> None:
        try:
            self._user32, self._gdi32, kernel32 = _api()
            self._loop(kernel32.GetModuleHandleW(None))
        except Exception as error:  # Douglas must keep working without its island
            print(f"[douglas] The island is not available: {error}", flush=True)
        finally:
            self.running = False
            self._ready.set()

    def _loop(self, instance: int) -> None:
        user32 = self._user32
        name = f"DouglasIsland{id(self)}"
        self._cursors = [user32.LoadCursorW(None, ctypes.c_void_p(n)) for n in (32512, 32649)]
        procedure = _WNDPROC(self._message)
        window_class = _WindowClass(proc=procedure, instance=instance, name=name)
        if not user32.RegisterClassW(ctypes.byref(window_class)):
            raise ctypes.WinError()
        # LAYERED | TOOLWINDOW | TOPMOST | NOACTIVATE; the shadow also lets clicks through.
        extended = 0x80000 | 0x80 | 0x8 | 0x8000000
        shadow, body = (user32.CreateWindowExW(style, name, OVERLAY_TITLE, 0x80000000, 0, 0, 1, 1,
                                               None, None, instance, None)
                        for style in (extended | 0x20, extended))
        if not shadow or not body:
            raise ctypes.WinError()
        self._window = body
        surfaces = [_Surface(user32, self._gdi32, handle) for handle in (shadow, body)]
        dropping = None
        try:
            self.capture_excluded = all(
                [bool(user32.SetWindowDisplayAffinity(h, 0x11)) for h in (shadow, body)])
            self.hotkey_works = bool(
                self._talks and user32.RegisterHotKey(body, 1, *config.VOICE_HOTKEY))
            dropping = self._take_drops(body)
            self._use_monitor(self._monitor)
            calm = w.BOOL(True)
            user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(calm), 0)
            self._stage = Stage(self._scale, self._make.idle(False), calm=not calm.value)
            self._present(surfaces)
            for handle, above in ((body, -1), (shadow, body)):
                # NOSIZE | NOMOVE | NOACTIVATE | SHOWWINDOW
                user32.SetWindowPos(handle, above, 0, 0, 0, 0, 0x1 | 0x2 | 0x10 | 0x40)
            self.running = True
            self._ready.set()
            self._animate(surfaces)
        finally:
            window, self._window = self._window, None
            user32.UnregisterHotKey(window, 1)
            if dropping is not None:
                dropping.close()
            for surface in surfaces:
                surface.close()
            for handle in (body, shadow):
                user32.DestroyWindow(handle)
            user32.UnregisterClassW(name, instance)

    def _animate(self, surfaces: list[_Surface]) -> None:
        message = w.MSG()
        dwmapi = ctypes.WinDLL("dwmapi")
        screen = self._user32.GetDC(None)
        refresh = self._gdi32.GetDeviceCaps(screen, 116)
        self._user32.ReleaseDC(None, screen)
        every = max(1, round(refresh / 60)) if refresh > 1 else 1
        last = time.perf_counter()
        while True:
            still = self._still()
            if still:
                # Nothing moves: sleep until a message or the end of a result.
                left = min(self._until, self._blink_at) - time.monotonic()
                wait = max(int(left * 1000) + 1, 0)
                self._user32.MsgWaitForMultipleObjectsEx(0, None, wait, 0x4FF, 4)
                last = time.perf_counter() - 1 / 60
            while self._user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                self._user32.TranslateMessage(ctypes.byref(message))
                self._user32.DispatchMessageW(ctypes.byref(message))
            while True:
                try:
                    kind, data = self._queue.get_nowait()
                except queue.Empty:
                    break
                if kind == "stop":
                    return
                self._handle(kind, data)
            self._watch_dragging()
            if time.monotonic() >= self._blink_at:
                self._stage.being.blink()
                self._blink_at = time.monotonic() + random.uniform(3.5, 8.0)
            if time.monotonic() >= self._until and self._look[0] == "say" and (self._hovering or self.typing):
                self._until = time.monotonic() + 3.0  # somebody is still reading or writing
            if time.monotonic() >= self._until:
                self._set_look(self._rest, "")
            now = time.perf_counter()
            self._stage.level = max(min(self.level(), 1.0), 0.0)
            self._stage.speaking = self.speaking()
            self._stage.step(now - last)
            if not self._dragging:
                for spring in self._offset:
                    spring.step(now - last)
                    if self._stage.calm:
                        spring.snap()
            last = now
            self._present(surfaces)
            # Follow the monitor's rhythm; half of it is enough when only the orb flows.
            for _ in range(every if self._stage.moving() or self._dragging else every * 2):
                if dwmapi.DwmFlush() != 0:
                    time.sleep(1 / 60)

    def _still(self) -> bool:
        return (self._queue.empty() and self._stage.resting() and not self._dragging and not self._carrying
                and all(spring.settled() for spring in self._offset))

    def _present(self, surfaces: list[_Surface]) -> None:
        width = self._stage.size()[0] * self._scale
        centre = self._home(width) + self._offset[0].value
        x = math.floor(centre)
        y = round(self._monitor[1] + _MARGIN * self._scale + self._offset[1].value)
        body, shadow, half, top = self._stage.draw(centre - x)
        black = np.zeros((*shadow.shape, 4), np.float32)
        black[..., 3] = shadow
        surfaces[0].show(black, x - half, y - top)
        surfaces[1].show(body, x - half, y - top)
        self._origin = (x - half, y - top)  # of the window, on the screen

    # --- Place --------------------------------------------------------------
    def _home(self, width: float) -> float:
        """Where the island's centre belongs, so that it grows away from the screen edge."""
        left, _, across, _ = self._monitor
        side = _SIDE * self._scale
        if self._dock < 0:
            return left + side + width / 2
        if self._dock > 0:
            return left + across - side - width / 2
        return left + across / 2

    def _use_monitor(self, monitor: Monitor) -> None:
        self._monitor = monitor
        dpi_x, dpi_y = w.UINT(96), w.UINT(96)
        point = w.POINT(monitor[0] + monitor[2] // 2, monitor[1] + monitor[3] // 2)
        handle = self._user32.MonitorFromPoint(point, 2)
        get_dpi = ctypes.WinDLL("shcore").GetDpiForMonitor
        get_dpi.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]
        get_dpi(handle, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y))
        scale = dpi_x.value / 96 * config.ISLAND_SCALE
        if scale != self._scale:
            self._scale = scale
            self._make = SceneMaker(scale)
            self._stage = Stage(scale, self._scene(), calm=self._stage.calm)

    def _drop(self) -> None:
        """Glide to the nearest of the three places at the top of this monitor."""
        width = self._stage.size()[0] * self._scale
        x = self._home(width) + self._offset[0].value
        y = self._monitor[1] + self._offset[1].value
        for monitor in self._monitors:
            if monitor[0] <= x < monitor[0] + monitor[2] and (
                    monitor[1] <= y + 20 < monitor[1] + monitor[3]):
                self._use_monitor(monitor)
        share = (x - self._monitor[0]) / self._monitor[2]
        self._dock = -1 if share < 0.3 else 1 if share > 0.7 else 0
        self._offset[0].value = x - self._home(self._stage.size()[0] * self._scale)
        self._offset[1].value = y - self._monitor[1]
        for spring in self._offset:
            spring.target = spring.velocity = 0.0

    # --- Looks --------------------------------------------------------------
    def _handle(self, kind: str, data: Any) -> None:
        if kind == "show":
            look, text = data
            if look in ("think", "work", "loading"):
                self._stop_typing()  # Douglas needs the user's window in front again
            self._set_look(look, text)
        elif kind == "rest":
            before, self._rest = self._rest, data
            if self._look[0] == "say":  # the answer stays, but it must show whether Douglas listens
                self._until = math.inf if data == "listen" else time.monotonic() + 12.0
                self._refresh()
            elif self._look[0] in ("idle", "loading", "heard") or self._look == (before, ""):
                self._set_look(data, "")
            else:
                self._refresh()
        elif kind == "feel":
            self._mood = data
            self._refresh()
        elif kind == "tray":
            if len(self.tray) and self._look[0] in RESULTS:
                self._look, self._until = (self._rest, ""), math.inf
            self._refresh()
        elif kind == "given":  # not while it is being dropped: the other program still waits for an answer then
            self._ready_to_write()
        elif kind == "sorry":
            if self._look[0] in ("idle", "listen", "heard", *RESULTS):
                self._set_look("stopped", data)
        elif kind == "confirm":
            self._question = data
            if data is not None:
                self._stop_typing()
            self._refresh()

    def _set_look(self, look: Look, text: str) -> None:
        if not text and look == "think":
            text = self._look[1] if self._look[0] in ("think", "work", "heard") else ""
        self._look = (look, text)
        # A longer message stays longer.
        self._until = (time.monotonic() + 2.2 + 0.035 * len(text) if look in RESULTS
                       else time.monotonic() + 8.0 + 0.09 * len(text) if look == "say" and self._rest != "listen"
                       else math.inf)
        self._refresh()

    def _scene(self) -> Scene:
        look, text = self._look
        make = self._make
        if self._question is not None:
            return make.confirming(*self._question)
        if self._carrying:
            return make.dropping(self._over)
        given = self._given() if self._talks else []
        if self.typing:
            if look == "ask":  # what it is about stays in sight
                return make.asking(text, True, self._typed, self._rest == "listen", given)
            if look == "say":
                return make.saying(text, self._rest == "listen", self._typed, given)
            if given:
                return make.sharing(given, self._typed, self._rest == "listen")
            return make.typing(self._typed, "Ask Douglas to do something")
        if look == "loading":
            return make.loading(text or "Getting ready")
        if given and look in ("idle", "listen", "heard"):
            return make.sharing(given, None, self._rest == "listen", text)
        if look in ("listen", "heard"):
            return make.listening(text, can_type=self._talks)
        if look == "say":
            return make.saying(text, self._rest == "listen", None, given)
        if look == "paused":
            return make.paused(text or "Say “go on” or click here")
        if look in ("think", "work"):
            title = "Thinking" if look == "think" else "Working"
            if self._rest == "listen":
                title += "  ·  listening"
            if given:
                title += f"  ·  {given[0][0][:28] if len(given) == 1 else f'{len(given)} things'} ready for after this"
            return make.working(title, text or "One moment", look == "think")
        if look == "ask":
            return make.asking(text, self._talks, None, self._rest == "listen", given)
        if look in RESULTS:
            return make.result(text, look)
        return make.idle(self._hovering and self._talks)

    def _refresh(self) -> None:
        self._stage.show(self._scene())
        self._stage.feel(self._mood[1] if self._mood is not None and self._question is None and self._look[1].strip() == self._mood[0].strip() else None)
        if self._window:  # another program may have put itself on top meanwhile
            self._user32.SetWindowPos(self._window, -1, 0, 0, 0, 0, 0x1 | 0x2 | 0x10)

    # --- What the user gives ------------------------------------------------
    def _given(self) -> Given:
        return [(item.name, "link" if item.link else "folder" if item.path is not None and item.path.is_dir() else "file", item.small) for item in self.tray.items]

    def _take_drops(self, window: int) -> Any:
        if not self._talks:
            return None
        try:
            from ui.dropping import Dropping
            return Dropping(window, self._held_above, self._dropped)
        except Exception as error:  # noqa: BLE001 - without it everything else still works
            print(f"[douglas] Nothing can be dropped on the island: {error!r}", flush=True)
            return None

    def _held_above(self, over: bool) -> None:
        if over:
            self._carrying, self._carried_until = True, time.monotonic() + 0.25
        elif self._look[0] in ("idle", "listen", "heard") and not len(self.tray):
            self._carrying = False  # it only passes by
        self._over = over
        self._refresh()

    def _dropped(self, items: list[shown.Shown]) -> None:
        self._carrying = self._over = False
        self._take(items)
        self._refresh()

    def _take(self, items: list[shown.Shown]) -> None:
        if self.tray.add(items):
            self._post("given", None)
        elif not items:
            self._post("sorry", "I cannot use that. Files, pictures, words and links are fine.")

    def _watch_dragging(self) -> None:
        """A large look makes room as soon as something is dragged anywhere, and comes back afterwards."""
        now = time.monotonic()
        if self._carrying:
            if self._held():
                self._carried_until = now + 0.25
            elif now > self._carried_until:
                self._carrying = self._over = False
                self._refresh()
        elif (self._talks and self._question is None and self._pressed is None and self._stage.scene.h > 62 and self._held()):
            dragged = self._user32.FindWindowW("SysDragImage", None)  # what Windows shows below the pointer
            if dragged and self._user32.IsWindowVisible(dragged):
                self._carrying, self._carried_until = True, now + 0.25
                self._refresh()

    def _held(self) -> bool:
        return any(self._user32.GetAsyncKeyState(button) < 0 for button in (1, 2))

    def _ready_to_write(self) -> None:
        """After something was given the next words are for Douglas. Whoever talks to it need not write."""
        if self._rest != "listen" and not self.typing and self._question is None and self._look[0] in ("idle", "say", "ask", *RESULTS):
            self._start_typing()
            if self._user32.GetForegroundWindow() != self._window:  # Windows gave the keyboard to nobody new
                self.typing = False
                self._refresh()

    def _fetch(self, how: Callable[[], list[shown.Shown]]) -> None:
        """Choosing files or a part of the screen takes as long as the user wants, so it has a thread of its own."""
        if self._fetching:
            return
        self._fetching = True

        def work() -> None:
            try:
                items = how()
                if items:
                    self._take(items)
            except OSError as error:
                print(f"[douglas] Island: {error!r}", flush=True)
                self._post("sorry", "Windows did not open that")
            finally:
                self._fetching = False
        threading.Thread(target=work, name="choosing", daemon=True).start()

    def _open_adding(self, x: int, y: int) -> None:
        chosen = self._menu([(1, "Files…"), (2, "Part of the screen…"), (3, "Paste what I copied")], x, y)
        if chosen == 1:
            self._fetch(shown.choose_files)
        elif chosen == 2:
            self._fetch(shown.cut_from_screen)
        elif chosen == 3:
            self._paste()

    def _paste(self) -> None:
        import pyperclip
        try:
            text = pyperclip.paste()
        except pyperclip.PyperclipException:
            text = ""
        if not text.strip():
            self._take(shown.from_clipboard())
            return
        item = shown.of_text(text)
        if item is not None and (item.link or len(text.strip()) > shown.LONG_TEXT or not self.typing):
            self.tray.add([item])
        else:
            self._typed = (self._typed + " ".join(text.split()))[:2000]
            self._refresh()

    # --- Typing -------------------------------------------------------------
    def _start_typing(self) -> None:
        self._focus_before = self._user32.GetForegroundWindow()
        self._typed = ""
        self.typing = True
        self._user32.SetForegroundWindow(self._window)
        self._user32.SetFocus(self._window)
        self._refresh()

    def _stop_typing(self) -> None:
        if not self.typing:
            return
        self.typing = False
        self._typed = ""
        if (self._user32.GetForegroundWindow() == self._window and self._focus_before
                and self._user32.IsWindow(self._focus_before)):
            self._user32.SetForegroundWindow(self._focus_before)
        self._refresh()

    def _submit(self) -> None:
        text = self._typed.strip()
        if not text and len(self.tray):  # giving something says enough
            text = "Here it is." if self._look[0] == "ask" else "What is this?" if len(self.tray) == 1 else "What are these?"
        if text:
            self._stop_typing()
            self.on_event("text", text)

    def _character(self, code: int) -> None:
        if code == 13:
            self._submit()
            return
        if code == 27:
            self._stop_typing()
            return
        if code == 8:
            self._typed = self._typed[:-1]
        elif code == 127:  # Ctrl+Backspace removes a word
            self._typed = self._typed.rstrip().rpartition(" ")[0]
            self._typed += " " if self._typed else ""
        elif code == 22:  # Ctrl+V
            self._paste()
            return
        elif code >= 32:
            self._typed += chr(code)
            # Emoji arrive in two halves.
            joined = self._typed.encode("utf-16-le", "surrogatepass")
            self._typed = joined.decode("utf-16-le", "surrogatepass")
        self._typed = self._typed[:2000]
        self._refresh()

    # --- Mouse --------------------------------------------------------------
    def _message(self, window: int, message: int, wide: int, long: int) -> int:
        try:
            result = self._react(window, message, wide, long)
        except Exception as error:  # an exception must not travel through Windows
            print(f"[douglas] Island: {error!r}", flush=True)
            result = None
        if result is not None:
            return result
        return int(self._user32.DefWindowProcW(window, message, wide, long))

    def _react(self, window: int, message: int, wide: int, long: int) -> int | None:
        if window != self._window:
            return None
        if message == 0x21:  # WM_MOUSEACTIVATE
            return 1 if self.typing else 3  # MA_ACTIVATE, MA_NOACTIVATE
        if message == 0x20:  # WM_SETCURSOR
            clickable = self._stage.hovered is not None or self._look[0] == "idle"
            self._user32.SetCursor(self._cursors[1 if clickable else 0])
            return 1
        if message == 0x312:  # WM_HOTKEY
            self.on_event("toggle", "")
            return 0
        if message == 0x102 and self.typing:  # WM_CHAR
            self._character(wide)
            return 0
        if message not in (0x200, 0x201, 0x202, 0x205, 0x2A3, 0x215):
            return None
        x = ctypes.c_short(long & 0xFFFF).value + self._origin[0]
        y = ctypes.c_short(long >> 16 & 0xFFFF).value + self._origin[1]
        if message == 0x200:
            self._mouse_moved(x, y)
        elif message == 0x201:
            self._pressed = (self._button_at(x, y), self._from_a_person())
            self._down_at = (x, y)
            self._grip = (x - self._offset[0].value, y - self._offset[1].value)
            self._stage.press.target = 1.0
            self._user32.SetCapture(self._window)
        elif message == 0x202:
            pressed, self._pressed = self._pressed, None
            dragged, self._dragging = self._dragging, False
            self._stage.press.target = 0.0
            self._user32.ReleaseCapture()
            if dragged:
                self._drop()
            elif pressed is not None and pressed[0] == self._button_at(x, y):
                self._clicked(pressed[0], pressed[1] and self._from_a_person())
        elif message == 0x205:  # right button
            self._open_menu(x, y)
        elif message == 0x2A3:  # the pointer left
            self._hovering = False
            self._stage.hovered = self._stage.pointer = None
            self._refresh()
        elif self._dragging:  # WM_CAPTURECHANGED: something else took the mouse
            self._dragging, self._pressed = False, None
            self._stage.press.target = 0.0
            self._drop()
        return 0

    def _open_menu(self, x: int, y: int) -> None:
        if self._question is not None or self.typing:
            return
        entries: list[tuple[int, str]] = []
        if self._talks:
            entries = [(1, "Stop listening\tCtrl+Space" if self._rest == "listen" else "Talk\tCtrl+Space"), (0, ""),
                       (3, "Show Douglas files…"), (4, "Show Douglas a part of the screen…"), (0, ""), (5, "See what Douglas thinks"), (0, "")]
        chosen = self._menu([*entries, (2, "Quit Douglas")], x, y)
        if chosen in (3, 4):
            self._fetch(shown.choose_files if chosen == 3 else shown.cut_from_screen)
        elif chosen:
            self.on_event({1: "toggle", 5: "thoughts"}.get(chosen, "quit"), "")

    def _menu(self, entries: Sequence[tuple[int, str]], x: int, y: int) -> int:
        """Windows' own small menu. The number of what was chosen, 0 for nothing and for a line."""
        before = self._user32.GetForegroundWindow()
        menu = self._user32.CreatePopupMenu()
        try:
            for number, text in entries:
                self._user32.AppendMenuW(menu, 0 if number else 0x800, number, text or None)
            self._user32.SetForegroundWindow(self._window)  # or it would not close by itself
            # RETURNCMD | NONOTIFY | RIGHTBUTTON
            chosen = self._user32.TrackPopupMenu(menu, 0x100 | 0x80 | 0x2, x, y, 0,
                                                 self._window, None)
        finally:
            self._user32.DestroyMenu(menu)
        if before and self._user32.IsWindow(before):
            self._user32.SetForegroundWindow(before)
        return int(chosen)

    def _from_a_person(self) -> bool:
        """Whether Windows says that this click came from a device, not from a program."""
        source = _InputSource()
        self._user32.GetCurrentInputMessageSource(ctypes.byref(source))
        return source.origin == 1  # IMO_HARDWARE

    def _button_at(self, x: int, y: int) -> str | None:
        return self._stage.button_at(*self._inside(x, y))

    def _inside(self, x: int, y: int) -> tuple[float, float]:
        """A point of the screen as seen from the top left of the island, before scaling."""
        width = self._stage.size()[0] * self._scale
        left = self._home(width) + self._offset[0].value - width / 2
        top = self._origin[1] + int(PAD * self._scale)
        return (x - left) / self._scale, (y - top) / self._scale

    def _mouse_moved(self, x: int, y: int) -> None:
        if not self._hovering:
            self._hovering = True
            track = _TrackMouse(ctypes.sizeof(_TrackMouse), 2, self._window, 0)
            self._user32.TrackMouseEvent(ctypes.byref(track))
            self._refresh()
        if self._pressed is not None and not self._dragging:
            self._dragging = math.dist((x, y), self._down_at) > _DRAG_START * self._scale
        if self._dragging:
            for spring, at, grip in zip(self._offset, (x, y), self._grip):
                spring.value = spring.target = at - grip
        self._stage.hovered = None if self._dragging else self._button_at(x, y)
        self._stage.pointer = self._inside(x, y)

    def _clicked(self, button: str | None, genuine: bool) -> None:
        look = self._look[0]
        if self._question is not None:
            # Douglas's own simulated clicks must never count as the user's approval.
            if button in ("yes", "no") and genuine:
                self.on_event(button, "")
        elif button == "add":
            self._open_adding(*self._down_at)
        elif button is not None and button.startswith("remove:"):
            self.tray.remove(int(button.partition(":")[2]))
        elif self.typing:
            if button == "submit":
                self._submit()
            else:
                self._user32.SetForegroundWindow(self._window)
        elif button == "type":
            self._start_typing()
        elif button == "stop":
            self.on_event("stop", "")
        elif look in RESULTS:
            self._set_look(self._rest, "")
        elif look == "paused":
            self.on_event("resume", "")
        elif look == "say" and self._rest == "listen":
            self._set_look("listen", "")  # read; the microphone stays on
        elif look == "ask" and self._talks:
            self._start_typing()
        elif look in ("idle", "listen", "heard", "say", "think", "work") and self._talks:
            self.on_event("toggle", "")
