"""No single mistake may end Douglas, and each one leaves a trace that can be mended.

The trace says what kind of error happened and where in the program, never with what words: those could be yours.
"""

import sys
import traceback
from datetime import datetime
from pathlib import Path

import config


def speak_every_language() -> None:
    """Started from the icon, Windows gives Douglas an output that only knows western letters. Printing a name such as
    Łódź from a web page would then be an error that ends everything."""
    for stream in (sys.stdout, sys.stderr):
        change = getattr(stream, "reconfigure", None)
        if change is not None:
            change(encoding="utf-8", errors="replace")


def note(error: BaseException, doing: str, path: Path | None = None) -> None:
    """Adds the error to a small file. It must never fail itself."""
    try:
        path = path or config.MISHAPS_FILE
        steps = [f"  {Path(step.filename).name}:{step.lineno} in {step.name}" for step in traceback.extract_tb(error.__traceback__)[-12:]]
        entry = f"{datetime.now():%Y-%m-%d %H:%M:%S} {type(error).__name__} while {doing}\n" + "\n".join(steps) + "\n\n"
        before = path.read_text("utf-8") if path.is_file() else ""
        path.write_text((before + entry)[-20_000:], "utf-8")
        print(f"[douglas] {entry}", flush=True)
    except Exception:  # nothing helps then, and Douglas goes on
        return
