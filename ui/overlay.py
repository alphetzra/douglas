"""What Douglas shows on the screen: the island, plus rings and badges over other programs.

The rings and badges live in a click-through window across all monitors, excluded from
screen capture so the agent never sees its own overlay. Without the island (on Linux, or if
Windows refuses it) the same thread shows plain text banners instead.
"""

import ctypes
import gc
import queue
import threading
from collections.abc import Callable, Sequence
from typing import Any

import config
from core.screen_som import OVERLAY_TITLE, Monitor
from core.privacy_guard import Rect
from core.shown import Tray
from ui.island import Island, Look

_TRANSPARENT = "#010203"
_RING_MS = 450
_TAGS_MS = 700
_PLAIN: dict[Look, str] = {"idle": "", "loading": "Getting ready...", "listen": "Listening...",
                           "think": "Thinking..."}


class Overlay:
    def __init__(self, monitors: list[Monitor], talks: bool = False) -> None:
        """``talks``: a click on the island may open voice mode or the text field."""
        self._monitors = monitors
        self.tray = Tray()  # files, pictures and words that the user gave for the next request
        self._island = Island(monitors, talks, self.tray) if config.IS_WINDOWS else None
        self._queue: queue.SimpleQueue[tuple[str, Any]] = queue.SimpleQueue()
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self.capture_excluded = False

    # Thread-safe API
    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="overlay", daemon=True)
        self._thread.start()
        self._ready.wait(5)
        if self._island is not None:
            self._island.start()
            self.capture_excluded &= self._island.capture_excluded or not self.has_island

    @property
    def has_island(self) -> bool:
        return self._island is not None and self._island.running

    @property
    def typing(self) -> bool:
        """Whether the user is writing something into the island."""
        return self.has_island and self._island is not None and self._island.typing

    @property
    def writing(self) -> bool:
        """Whether the user has begun to write, so that a noise in the room must not answer for them."""
        return self.has_island and self._island is not None and self._island.writing

    def covers(self, x: int, y: int) -> bool:
        return self.has_island and self._island is not None and self._island.covers(x, y)

    def connect(self, on_event: Callable[[str, str], None], level: Callable[[], float], speaking: Callable[[], bool] = lambda: False) -> None:
        """Receive clicks and typed text, and supply the loudness for the wave and whether Douglas is heard."""
        if self._island is not None:
            self._island.on_event, self._island.level, self._island.speaking = on_event, level, speaking

    def feel(self, text: str, face: str, pose: str) -> None:
        """How the figure in the island looks for as long as ``text`` is shown."""
        if self._island is not None and self._island.running:
            self._island.feel(text, face, pose)

    def stop(self) -> None:
        if self._island is not None:
            self._island.stop()
        self._queue.put(("stop", None))
        if self._thread is not None:
            self._thread.join(2)

    def show(self, look: Look, text: str = "") -> None:
        """Say what Douglas is doing; an empty text uses the usual words for it."""
        if self._island is not None and self._island.running:
            self._island.show(look, text)
        else:
            self._queue.put(("status", text or _PLAIN.get(look, "")))

    def rest(self, look: Look) -> None:
        """What to show when there is nothing to say: "idle" or "listen"."""
        if self._island is not None and self._island.running:
            self._island.rest(look)

    def confirm(self, text: str | None, voice_phrase: str | None = None) -> None:
        """Show a confirmation prompt, or clear it with None."""
        if self._island is not None and self._island.running:
            self._island.confirm(text, voice_phrase)
        elif text is None:
            self._queue.put(("confirm", None))
        else:
            how = "Press Y to allow or N to refuse"
            how += f', or say "{voice_phrase}" once I stop talking' if voice_phrase else ""
            self._queue.put(("confirm", f"{text}\n{how}"))

    def make_way(self, points: Sequence[tuple[int, int]] | None) -> None:
        """Let clicks on these points through to the app below; None ends that."""
        if self._island is not None:
            self._island.make_way(points)

    def ring(self, x: int, y: int) -> None:
        if config.SHOW_MARKS:
            self._queue.put(("ring", (x, y)))

    def tags(self, rects: dict[int, Rect]) -> None:
        if config.SHOW_MARKS:
            self._queue.put(("tags", dict(rects)))

    def _run(self) -> None:
        try:
            self._run_tk()
        finally:
            self._ready.set()
            gc.collect()  # Tk objects must be freed on the thread that made them

    # Every Tk object stays local to this method.
    def _run_tk(self) -> None:
        import tkinter as tk

        try:
            root = tk.Tk()
        except tk.TclError:  # no display: the agent still works without a HUD
            return
        root.withdraw()
        root.title(OVERLAY_TITLE)
        root.overrideredirect(True)
        root.attributes("-topmost", True)

        primary = next((m for m in self._monitors if m[:2] == (0, 0)), self._monitors[0])
        full_screen = config.IS_WINDOWS
        if full_screen:
            left = min(m[0] for m in self._monitors)
            top = min(m[1] for m in self._monitors)
            width = max(m[0] + m[2] for m in self._monitors) - left
            height = max(m[1] + m[3] for m in self._monitors) - top
            background = _TRANSPARENT
            root.attributes("-transparentcolor", _TRANSPARENT)
        else:
            width, height = 640, 64
            left, top = primary[0] + (primary[2] - width) // 2, primary[1]
            background = "#111111"
        root.geometry(f"{width}x{height}+{left}+{top}")
        canvas = tk.Canvas(root, bg=background, highlightthickness=0)
        canvas.pack(fill="both", expand=True)
        if full_screen:
            user32 = ctypes.WinDLL("user32")
            user32.GetForegroundWindow.restype = ctypes.c_void_p
            user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
            focused = user32.GetForegroundWindow()
            root.update_idletasks()  # creates the window, which takes focus once
            self._show_click_through(root.winfo_id())
            root.update()
            user32.SetForegroundWindow(focused)
        else:
            root.deiconify()
        root.update()

        bar_x = primary[0] - left + primary[2] // 2 if full_screen else width // 2
        bar_y = primary[1] - top + 8 if full_screen else 4

        def banner(tag: str, text: str, y: int, fill: str, color: str) -> None:
            canvas.delete(tag)
            if not text:
                return
            label = canvas.create_text(bar_x, y + 6, text=text, fill=color, anchor="n",
                                       width=min(900, width - 20), justify="center",
                                       font=("Segoe UI", 12, "bold"), tags=tag)
            x0, y0, x1, y1 = canvas.bbox(label)
            box = canvas.create_rectangle(x0 - 12, y0 - 5, x1 + 12, y1 + 5,
                                          fill=fill, outline=color, tags=tag)
            canvas.tag_lower(box, label)

        def handle(kind: str, data: Any) -> bool:
            if kind == "stop":
                return False
            if kind == "status":
                banner("status", data[:160], bar_y, "#111111", "#7CFF5B")
            elif kind == "confirm":
                banner("confirm", data or "", bar_y + (44 if full_screen else 0),
                       "#7A0010", "#FFFFFF")
            elif kind == "ring" and full_screen:
                x, y = data[0] - left, data[1] - top
                canvas.delete("ring")
                for radius, color in ((26, "#000000"), (24, "#FF2D55"), (4, "#FF2D55")):
                    canvas.create_oval(x - radius, y - radius, x + radius, y + radius,
                                       outline=color, width=3, tags="ring")
                root.after(_RING_MS, lambda: canvas.delete("ring"))
            elif kind == "tags" and full_screen:
                canvas.delete("tags")
                for tag_id, (x0, y0, x1, y1) in data.items():
                    canvas.create_rectangle(x0 - left, y0 - top, x1 - left, y1 - top,
                                            outline="#00F0FF", tags="tags")
                    canvas.create_text(x0 - left + 2, y0 - top, text=str(tag_id), anchor="nw",
                                       fill="#00F0FF", font=("Segoe UI", 9, "bold"), tags="tags")
                root.after(_TAGS_MS, lambda: canvas.delete("tags"))
            return True

        def poll() -> None:
            while True:
                try:
                    kind, data = self._queue.get_nowait()
                except queue.Empty:
                    break
                if not handle(kind, data):
                    root.destroy()
                    return
            root.after(15, poll)

        poll()
        self._ready.set()
        root.mainloop()

    def _show_click_through(self, child: int) -> None:
        from ctypes import wintypes as w

        user32 = ctypes.WinDLL("user32")
        user32.GetAncestor.argtypes = [w.HWND, w.UINT]
        user32.GetAncestor.restype = w.HWND
        user32.GetWindowLongW.argtypes = [w.HWND, ctypes.c_int]
        user32.SetWindowLongW.argtypes = [w.HWND, ctypes.c_int, w.LONG]
        user32.SetWindowDisplayAffinity.argtypes = [w.HWND, w.DWORD]
        user32.SetWindowPos.argtypes = [w.HWND, w.HWND] + [ctypes.c_int] * 4 + [w.UINT]
        handle = user32.GetAncestor(child, 2)
        # LAYERED | TRANSPARENT | TOOLWINDOW | NOACTIVATE
        style = user32.GetWindowLongW(handle, -20) | 0x80000 | 0x20 | 0x80
        user32.SetWindowLongW(handle, -20, style | 0x8000000)
        self.capture_excluded = bool(user32.SetWindowDisplayAffinity(handle, 0x11))
        # Tk's own deiconify() would take focus away from the user's application.
        # TOPMOST with NOSIZE | NOMOVE | NOACTIVATE | SHOWWINDOW
        user32.SetWindowPos(handle, -1, 0, 0, 0, 0, 0x1 | 0x2 | 0x10 | 0x40)
