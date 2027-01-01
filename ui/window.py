"""Douglas's own window: shows a board and reacts to the mouse, the wheel and what is written into it.

One thread owns everything of Tk. Other threads only put messages into a queue. The window uses no network and keeps
nothing when it is closed.
"""

import ctypes
import gc
import queue
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from core import mishaps
from core.board import Board, Tree
from ui.page import ACCENT, CARD, FAINT, INK, RAISED, Page, Spot

TITLE = "Douglas shows"


class Window:
    def __init__(self, on_say: Callable[[str], None]) -> None:
        """``on_say`` gets what the user writes here or says with a button."""
        self._on_say = on_say
        self._queue: queue.SimpleQueue[tuple[str, Any]] = queue.SimpleQueue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.touched = 0.0  # when the user did something here last
        self.is_open = False
        self.board: Board | None = None
        self.page: Page | None = None

    # --- From every thread -----------------------------------------------------------------
    def show(self, board: Board) -> None:
        """Opens the window, or brings it up to date if it shows a board of the same name already."""
        with self._lock:
            self.board, self.is_open, self.touched = board, True, time.monotonic()
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="window", daemon=True)
                self._thread.start()
        self._queue.put(("show", board))

    def update(self, board: Board) -> None:
        """Only if the user has this very board open; it never pushes itself forward."""
        if self.is_open and self.board is not None and self.board.name == board.name:
            self.board = board
            self._queue.put(("update", board))

    def step_back(self) -> None:
        """Out of the way, because Douglas works on the screen now."""
        if self.is_open:
            self._queue.put(("hide", None))

    def stop(self) -> None:
        self._queue.put(("stop", None))
        if self._thread is not None:
            self._thread.join(2)

    # --- The thread of the window ------------------------------------------------------------
    def _run(self) -> None:
        try:
            self._live()
        except Exception as error:  # a picture less, but Douglas goes on
            mishaps.note(error, "showing the window")
        finally:
            self.is_open = False
            gc.collect()  # Tk objects must be freed on the thread that made them

    def _live(self) -> None:
        import tkinter as tk

        from PIL import ImageTk

        root = tk.Tk()
        root.withdraw()
        root.title(TITLE)
        root.configure(bg="#111214")
        canvas = tk.Canvas(root, highlightthickness=0, bd=0, bg="#111214")
        canvas.pack(fill="both", expand=True)
        entry = tk.Entry(canvas, relief="flat", bd=0, bg=CARD, fg=INK, insertbackground=INK, highlightthickness=0, selectbackground=ACCENT)
        naming = tk.Entry(canvas, relief="flat", bd=0, bg=RAISED, fg=INK, insertbackground=INK, highlightthickness=1, highlightcolor=ACCENT, highlightbackground=ACCENT)
        picture = canvas.create_image(0, 0, anchor="nw")
        user32 = ctypes.windll.user32
        try:
            root.iconbitmap(str(Path(__file__).with_name("douglas.ico")))
        except tk.TclError:
            pass
        root.update_idletasks()
        handle = int(root.wm_frame(), 16)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(handle, 20, ctypes.byref(ctypes.c_int(1)), 4)  # a dark title
        state: dict[str, Any] = {"photo": None, "dirty": False, "held": None, "from": (0, 0), "drag": False, "renames": "", "hint": False, "size": (0, 0)}

        def scale() -> float:
            return max(1.0, (user32.GetDpiForWindow(handle) or 96) / 96)

        def page() -> Page:
            assert self.page is not None
            return self.page

        def dirty() -> None:
            state["dirty"] = True

        def point(event: Any) -> tuple[float, float]:
            s = page().scale
            return (event.x_root - canvas.winfo_rootx()) / s, (event.y_root - canvas.winfo_rooty()) / s

        def touched() -> None:
            self.touched = time.monotonic()

        def hinted() -> None:
            """Grey words in the empty line that say what it is for."""
            if self.page is None:
                return
            about = page().chosen if page().tree is None and isinstance(page().chosen, str) else ""
            words = f'Ask about "{about[:50]}"' if about else page().board.hint
            if state["hint"] or not entry.get():
                entry.delete(0, "end")
                state["hint"] = root.focus_get() is not entry
                if state["hint"]:
                    entry.insert(0, words)
                entry.configure(fg=FAINT if state["hint"] else INK)

        def draw() -> None:
            p = page()
            image = p.draw()
            state["photo"] = ImageTk.PhotoImage(image, master=root)
            canvas.itemconfigure(picture, image=state["photo"])
            x, y, w, h = (v * p.scale for v in p.field)
            entry.configure(font=("Segoe UI", -round(14 * p.scale)))
            entry.place(x=round(x + 18 * p.scale), y=round(y + 7 * p.scale), width=round(w - 36 * p.scale), height=round(h - 14 * p.scale))

        def present(board: Board) -> None:
            old = self.page
            s = scale()
            self.page = Page(board, max(560, canvas.winfo_width() / s), max(360, canvas.winfo_height() / s), s)
            if old is not None and old.board.name and old.board.name == board.name:
                self.page.scrolled, self.page.side_scrolled, self.page.order = old.scrolled, old.side_scrolled, old.order
                tree = self.page.tree
                if tree is None or any(b.path == old.chosen for b in tree.branches):
                    self.page.chosen = old.chosen
            hinted()
            dirty()

        def come_forward() -> None:
            if state["size"] == (0, 0):  # the first time: in the middle, never larger than the screen
                s = scale()
                w, h = min(round(1180 * s), round(root.winfo_screenwidth() * 0.9)), min(round(800 * s), round(root.winfo_screenheight() * 0.84))
                root.geometry(f"{w}x{h}+{(root.winfo_screenwidth() - w) // 2}+{max(20, (root.winfo_screenheight() - h) // 2)}")
                root.minsize(round(640 * s), round(420 * s))
                state["size"] = (w, h)
            root.deiconify()
            root.attributes("-topmost", True)  # seen at once, but it does not take the keyboard away
            root.after(500, lambda: root.attributes("-topmost", False))
            root.update_idletasks()

        def say(text: str) -> None:
            touched()
            threading.Thread(target=self._on_say, args=(text,), name="said in the window", daemon=True).start()

        def change(what: str, one: str, other: str, third: str) -> None:
            tree = page().tree
            if tree is None or tree.edit is None:
                return
            answer = tree.edit(what, one, other, third)
            page().note = ""
            if isinstance(answer, str):
                page().note = answer
                dirty()
                return
            page().board.parts = [answer if isinstance(part, Tree) else part for part in page().board.parts]
            paths = [b.path for b in answer.branches]
            if what == "rename" and page().chosen not in paths:
                page().chosen = next((p for p in paths if p.rsplit("/", 1)[-1].lower() == other.strip().lower()), paths[0] if paths else None)
            elif page().chosen not in paths:
                page().chosen = next((p for p in paths if p.rsplit("/", 1)[-1] == one.rsplit("/", 1)[-1]), paths[0] if paths else None)
            dirty()

        # The mouse
        def moved(event: Any) -> None:
            x, y = point(event)
            held: Spot | None = state["held"]
            if held is not None and (state["drag"] or abs(x - state["from"][0]) + abs(y - state["from"][1]) > 7):
                tree = page().tree
                if tree is None or tree.edit is None or held.kind not in ("item", "branch") or held.data == "":
                    return
                state["drag"] = True
                touched()
                under = page().at(x, y)
                into = under.data if under is not None and under.kind == "branch" and not (held.kind == "branch" and (under.data == held.data or str(under.data).startswith(f"{held.data}/"))) else None
                top, room = page().body[1], page().body[3]
                if y < top + 40 or y > top + room - 40:
                    page().scroll(0, -18 if y < top + 40 else 18)
                    dirty()
                if into != page().into:
                    page().into = into
                    dirty()
                s = page().scale
                canvas.delete("held")
                words = str(held.data).rsplit("/", 1)[-1]
                label = canvas.create_text(round((x + 24) * s), round((y + 14) * s), text=words[:48], anchor="w", fill=INK, font=("Segoe UI", -round(13 * s)), tags="held")
                x0, y0, x1, y1 = canvas.bbox(label)
                canvas.tag_lower(canvas.create_rectangle(x0 - 10, y0 - 6, x1 + 10, y1 + 6, fill=RAISED, outline=ACCENT, tags="held"), label)
                return
            spot = page().at(x, y)
            if spot != page().hover:
                page().hover = spot
                canvas.configure(cursor="hand2" if spot is not None and spot.kind != "moment" else "")
                dirty()

        def pressed(event: Any) -> None:
            touched()
            keep()
            canvas.focus_set()
            hinted()
            state["from"] = point(event)
            state["held"], state["drag"] = page().at(*state["from"]), False

        def released(event: Any) -> None:
            held: Spot | None = state["held"]
            dragged, state["held"], state["drag"] = state["drag"], None, False
            canvas.delete("held")
            into, page().into = page().into, None
            if dragged:
                if held is not None and into is not None:
                    if held.kind == "item":
                        if into != page().chosen:
                            change("move", held.data, str(page().chosen), into)
                    else:
                        change("nest", held.data, into, "")
                dirty()
                return
            spot = page().at(*point(event))
            if spot is None or held is None or spot.kind != held.kind or spot.data != held.data:
                return
            if spot.kind == "action":
                say(spot.data)
            elif spot.kind == "branch" and spot.data:
                page().chosen, page().side_scrolled = spot.data, 0.0
            elif spot.kind == "about":
                page().chosen = None if page().chosen == spot.data else spot.data
                hinted()
            elif spot.kind == "sort":
                table, column = spot.data
                before = page().order.get(table)
                page().order[table] = column, before is None or before[0] != column or not before[1]
            dirty()

        def doubled(event: Any) -> None:
            spot = page().at(*point(event))
            tree = page().tree
            if spot is None or spot.kind != "branch" or not spot.data or tree is None or tree.edit is None:
                return
            s = page().scale
            state["renames"] = spot.data
            state["held"] = None
            naming.delete(0, "end")
            naming.insert(0, spot.data.rsplit("/", 1)[-1])
            naming.configure(font=("Segoe UI Semibold", -round(14 * s)))
            naming.place(x=round((spot.x + 30) * s), y=round((spot.y + 3) * s), width=round((spot.w - 38) * s), height=round(28 * s))
            naming.focus_set()
            naming.select_range(0, "end")

        def keep(_: Any = None) -> None:
            """Takes over a new name."""
            path, state["renames"] = state["renames"], ""
            naming.place_forget()
            if path:
                name = naming.get().strip()
                if name and name != path.rsplit("/", 1)[-1]:
                    change("rename", path, name, "")

        def forget(_: Any = None) -> None:
            state["renames"] = ""
            naming.place_forget()
            canvas.focus_set()
            hinted()

        def wheel(event: Any) -> None:
            touched()
            keep()
            page().scroll(point(event)[0], -event.delta * 0.6)
            page().hover = None
            dirty()

        # The line to write in
        def begins(_: Any) -> None:
            touched()
            if state["hint"]:
                state["hint"] = False
                entry.delete(0, "end")
                entry.configure(fg=INK)

        def sent(_: Any) -> None:
            text = "" if state["hint"] else entry.get().strip()
            if text:
                about = page().chosen if page().tree is None and isinstance(page().chosen, str) else ""
                entry.delete(0, "end")
                say(f'{text} (about "{about}")' if about else text)

        def hide() -> None:
            self.is_open = False
            root.withdraw()

        def sized(event: Any) -> None:
            if event.widget is canvas and self.page is not None:
                s = scale()
                page().scale, page().w, page().h = s, max(300, event.width / s), max(200, event.height / s)
                page().scroll(0, 0)
                dirty()

        canvas.bind("<Motion>", moved)
        canvas.bind("<B1-Motion>", moved)
        canvas.bind("<ButtonPress-1>", pressed)
        canvas.bind("<ButtonRelease-1>", released)
        canvas.bind("<Double-Button-1>", doubled)
        canvas.bind("<Configure>", sized)
        root.bind("<MouseWheel>", wheel)
        entry.bind("<FocusIn>", begins)
        entry.bind("<FocusOut>", lambda _: root.after(10, hinted))
        entry.bind("<Key>", lambda _: touched())
        entry.event_add("<<Send>>", "<Return>")
        entry.bind("<<Send>>", sent)
        entry.bind("<Escape>", lambda _: canvas.focus_set())
        naming.bind("<Return>", keep)
        naming.bind("<Escape>", forget)
        root.protocol("WM_DELETE_WINDOW", hide)
        root.report_callback_exception = lambda kind, error, trace: mishaps.note(error, "using the window")

        def look() -> None:
            state["next"] = root.after(15, look)  # first of all, so that no mistake can end it
            try:
                while True:
                    what, data = self._queue.get_nowait()
                    if what == "stop":
                        root.after_cancel(state["next"])
                        root.destroy()
                        return
                    if what == "hide":
                        hide()
                    elif what == "call":
                        data(root, canvas, entry)
                    else:
                        if what == "show":
                            come_forward()
                        present(data)
            except queue.Empty:
                pass
            if state["dirty"] and self.page is not None and self.is_open:
                state["dirty"] = False
                draw()
        root.after(0, look)
        root.mainloop()



