"""Starts app.py shut in, presses every button once and reports the first errors. Dialogs answer themselves."""

import os
import runpy
import sys
import time
import traceback

errors: list[str] = []
pressed = 0
windows = 0
try:
    import tkinter as tk
    from tkinter import colorchooser, filedialog, messagebox, simpledialog
except ImportError:
    tk = None  # type: ignore[assignment]


def note(*error: object) -> None:
    text = "".join(traceback.format_exception(*error)) if len(error) == 3 else str(error[0])  # type: ignore[arg-type]
    if text not in errors:
        errors.append(text)


def everything(widget: "tk.Misc"):  # type: ignore[no-untyped-def]
    for child in widget.winfo_children():
        yield child
        yield from everything(child)


def cut_off(root: "tk.Tk") -> list[str]:
    """Words that do not fit where they stand, measured and not guessed."""
    found = []
    places: list[tuple[str, int, int, int, int]] = []
    right, low = root.winfo_rootx() + root.winfo_width(), root.winfo_rooty() + root.winfo_height()
    for widget in everything(root):
        try:
            if widget.winfo_toplevel() is not root or not widget.winfo_ismapped() or widget.winfo_height() < 2:
                continue
            kind = widget.winfo_class()
            if kind == "Canvas":
                if str(widget.cget("scrollregion")):  # type: ignore[attr-defined]
                    continue
                for item in widget.find_all():  # type: ignore[attr-defined]
                    if widget.type(item) == "text" and widget.itemcget(item, "text").strip() and (box := widget.bbox(item)):  # type: ignore[attr-defined]
                        if box[0] < -2 or box[1] < -2 or box[2] > widget.winfo_width() + 2 or box[3] > widget.winfo_height() + 2:
                            found.append(f'"{widget.itemcget(item, "text")[:40]}" is cut off in its drawing area')  # type: ignore[attr-defined]
                        x, y = widget.winfo_rootx(), widget.winfo_rooty()
                        places.append((widget.itemcget(item, "text")[:40], x + box[0], y + box[1], x + box[2], y + box[3]))  # type: ignore[attr-defined]
                continue
            if kind not in ("Label", "TLabel", "Button", "TButton", "Checkbutton", "TCheckbutton", "Radiobutton", "TRadiobutton", "Entry", "TEntry"):
                continue
            words = str(widget.cget("text"))[:40] if "ntry" not in kind else "an input field"
            inside, parent = False, widget.master
            while parent is not None and parent is not root:  # what scrolls may be longer than its window
                inside = inside or parent.winfo_class() == "Canvas"
                parent = parent.master
            if not words.strip() or inside:
                continue
            x, y = widget.winfo_rootx(), widget.winfo_rooty()
            places.append((words, x, y, x + widget.winfo_width(), y + widget.winfo_height()))
            if widget.winfo_reqheight() > widget.winfo_height() + 3 or "ntry" not in kind and widget.winfo_reqwidth() > widget.winfo_width() + 3:
                found.append(f'"{words}" needs {widget.winfo_reqwidth()} x {widget.winfo_reqheight()} and gets {widget.winfo_width()} x {widget.winfo_height()}, so it is cut off')
            elif widget.winfo_rootx() + widget.winfo_width() > right + 3 or widget.winfo_rooty() + widget.winfo_height() > low + 3:
                found.append(f'"{words}" runs over the edge of the window')
        except (tk.TclError, AttributeError):
            continue
    for i, one in enumerate(places):
        for other in places[i + 1:]:
            if min(one[3], other[3]) - max(one[1], other[1]) > 4 and min(one[4], other[4]) - max(one[2], other[2]) > 4:
                found.append(f'"{other[0]}" lies over "{one[0]}", {min(one[4], other[4]) - max(one[2], other[2])} pixels too high or too near')
    return found


def use(root: "tk.Tk") -> None:
    """What the program would do in its main loop, but driven from here."""
    global pressed, windows
    windows += 1
    end = time.monotonic() + 12
    root.report_callback_exception = note  # type: ignore[assignment]

    def settle(seconds: float = 0.05) -> bool:
        until = time.monotonic() + seconds
        while time.monotonic() < min(until, end):
            try:
                root.update()
            except tk.TclError:
                return False
            time.sleep(0.005)
        return True

    try:
        root.attributes("-alpha", 0.0)  # tested out of sight, so that nothing flashes on the screen
        root.geometry("+12000+200")
    except tk.TclError:
        pass
    if not settle(0.6):
        return
    if os.path.exists("show.txt"):  # only its picture is wanted, which the process outside takes
        with open("faults.txt", "w", encoding="utf-8") as file:
            file.write("\n".join(cut_off(root)[:8]))
        with open("window.txt", "w", encoding="utf-8") as file:
            file.write(root.wm_frame())
        settle(3)
        root.destroy()
        return
    done: set[str] = set()
    for _ in range(3):  # pressing a button may show new ones
        try:
            now = [w for w in everything(root) if w.winfo_class() in ("Button", "TButton", "Checkbutton", "TCheckbutton",
                   "Radiobutton", "TRadiobutton") and str(w) not in done]
        except tk.TclError:
            return
        for widget in now:
            done.add(str(widget))
            try:
                if not widget.winfo_exists() or str(widget.cget("state")) == "disabled":
                    continue
                label = str(widget.cget("text"))
                if any(word in label.lower() for word in ("quit", "exit", "close")):
                    continue
                widget.invoke()  # type: ignore[attr-defined]
                pressed += 1
            except tk.TclError as error:
                if "application has been destroyed" in str(error):
                    return
            except Exception:  # noqa: BLE001
                note(*sys.exc_info())
            if not settle():
                return
    for size in ("700x480", "1200x800"):
        try:
            root.geometry(size)
        except tk.TclError:
            return
        settle(0.15)
    try:
        root.destroy()
    except tk.TclError:
        pass


if tk is not None:
    tk.Misc.mainloop = lambda self, n=0: use(self._root())  # type: ignore[method-assign,assignment]
    tk.mainloop = lambda n=0: use(tk._get_default_root())  # type: ignore[attr-defined,assignment]
    make = tk.Toplevel.__init__

    def unseen(self, *a, **k):  # type: ignore[no-untyped-def]
        make(self, *a, **k)
        self.attributes("-alpha", 0.0)

    tk.Toplevel.__init__ = unseen  # type: ignore[method-assign]
    tk.Misc.wait_window = lambda self, window=None: (window or self).destroy()  # type: ignore[method-assign,assignment]
    tk.Misc.grab_set = lambda self: None  # type: ignore[method-assign]
    for name in ("showinfo", "showwarning", "showerror"):
        setattr(messagebox, name, lambda *a, **k: "ok")
    for name in ("askyesno", "askokcancel", "askretrycancel"):
        setattr(messagebox, name, lambda *a, **k: False)
    messagebox.askyesnocancel = lambda *a, **k: None  # type: ignore[assignment]
    messagebox.askquestion = lambda *a, **k: "no"  # type: ignore[assignment]
    for name in ("askopenfilename", "asksaveasfilename", "askdirectory"):
        setattr(filedialog, name, lambda *a, **k: "")
    filedialog.askopenfilenames = lambda *a, **k: ()  # type: ignore[assignment]
    for name in ("askopenfile", "asksaveasfile"):
        setattr(filedialog, name, lambda *a, **k: None)
    for name in ("askstring", "askinteger", "askfloat"):
        setattr(simpledialog, name, lambda *a, **k: None)
    colorchooser.askcolor = lambda *a, **k: (None, None)  # type: ignore[assignment]
try:
    runpy.run_path("app.py", run_name="__main__")
except SystemExit:
    pass
except EOFError:
    print("It works in a text window, so I could only check that it starts")
    sys.exit(0)
except BaseException:  # noqa: BLE001
    note(*sys.exc_info())
if errors:
    lines = [line for line in errors[0].strip().splitlines() if "windowcheck" not in line and "runpy" not in line]
    sys.exit("While it was used, this error came up:\n" + "\n".join(lines[-7:]))
print(f"I pressed {pressed} buttons and no error came up" if windows else "It starts and ends without an error")
