"""Shows every look of the island on the real screen. Uses no microphone, model or mouse.

Usage: python -m ui.demo [--icon]   (--icon only redraws ui/douglas.ico)
"""

import math
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

from core.screen_som import enable_dpi_awareness, list_monitors
from ui import paint
from ui.being import Being
from ui.island import Island, Look
from ui.stage import PALETTES

STORY: list[tuple[float, Look, str]] = [
    (2.0, "idle", ""), (1.4, "loading", ""), (3.2, "listen", ""),
    (1.6, "heard", "Reserve a table at Trattoria Roma for tonight"),
    (2.2, "think", "Reserve a table at Trattoria Roma for tonight"),
    (2.4, "work", "Opening the reservation page"),
    (3.6, "ask", "How many people, and at what time?"),
    (1.4, "heard", "Four people at eight"),
    (2.4, "work", "Filling in four people and 8 PM, then I will check that it worked"),
]


def speech(now: float) -> float:
    """An imitation of how loud a talking person is."""
    return max(0.0, math.sin(now * 2.1)) * (0.45 + 0.35 * math.sin(now * 11) * math.sin(now * 4.7))


def write_icon(path: Path) -> None:
    size = 256
    canvas = np.zeros((size, size, 4), np.float32)
    palette = np.array(PALETTES["calm"], np.float32)
    paint.fill(canvas, 8, 8, size - 16, size - 16, 62, (0.05, 0.05, 0.075), 1.0)
    Being(("warm", "still")).draw(canvas, size / 2, size * 0.46, size * 0.62, palette, 0.3, 1.0, size * 0.5)
    colour = canvas[..., :3] / np.maximum(canvas[..., 3:], 1e-3)
    pixels = np.dstack([colour.clip(0, 1), canvas[..., 3]])
    image = Image.fromarray((pixels * 255).astype(np.uint8), "RGBA")
    image.save(path, sizes=[(n, n) for n in (16, 20, 24, 32, 48, 64, 128, 256)])


def main() -> int:
    if "--icon" in sys.argv:
        write_icon(Path(__file__).with_name("douglas.ico"))
        return 0
    enable_dpi_awareness()
    island = Island(list_monitors(), talks=False)
    if not island.start():
        return 1
    try:
        for seconds, look, text in STORY:
            island.level = (lambda: speech(time.monotonic())) if look in ("listen", "ask") else (
                lambda: 0.0)
            island.show(look, text)
            time.sleep(seconds)
        island.confirm("Click 'Reserve now', which sends your name and number to the restaurant",
                       "confirm action")
        time.sleep(3.2)
        island.confirm(None)
        island.show("done", "Your table is reserved")
        time.sleep(4.5)
    except KeyboardInterrupt:
        pass
    finally:
        island.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
