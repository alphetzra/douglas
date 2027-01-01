"""Anti-aliased drawing on numpy arrays: shapes from distance fields, text from Pillow.

Colours are premultiplied RGBA floats from 0 to 1. Nothing here touches the screen.
"""

import math
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageDraw, ImageFilter, ImageFont

Pixels = NDArray[np.float32]
Colour = tuple[float, float, float]
_FONTS = Path("C:/Windows/Fonts")


def rgb(r: int, g: int, b: int) -> Colour:
    return r / 255, g / 255, b / 255


# --- Shapes -----------------------------------------------------------------
def box_distance(width: int, height: int, x: float, y: float, w: float, h: float,
                 radius: float) -> Pixels:
    """Signed distance to a rounded box with continuous (not circular) corners."""
    radius = min(radius, w / 2, h / 2)
    px = np.abs(np.arange(width, dtype=np.float32) + 0.5 - (x + w / 2)) - (w / 2 - radius)
    py = np.abs(np.arange(height, dtype=np.float32) + 0.5 - (y + h / 2)) - (h / 2 - radius)
    qx, qy = np.maximum(px, 0)[None, :], np.maximum(py, 0)[:, None]
    xx, yy = qx * qx, qy * qy
    corner = np.sqrt(xx + yy)
    # A capsule needs round ends; a larger panel gets the softer curve.
    softness = 0.55 * (1 - radius / max(min(w, h) / 2, 1e-3))
    if softness > 0.01:
        corner += softness * (np.sqrt(np.sqrt(xx * xx + yy * yy)) - corner)
    return corner + np.minimum(np.maximum(px[None, :], py[:, None]), 0) - radius


def coverage(distance: Pixels) -> Pixels:
    return np.clip(0.5 - distance, 0, 1)


def fill(target: Pixels, x: float, y: float, w: float, h: float, radius: float,
         colour: Colour, opacity: float) -> None:
    """Draw a rounded box over ``target``."""
    left, top = max(int(x) - 1, 0), max(int(y) - 1, 0)
    right = min(math.ceil(x + w) + 1, target.shape[1])
    bottom = min(math.ceil(y + h) + 1, target.shape[0])
    if right <= left or bottom <= top or opacity <= 0.003:
        return
    alpha = coverage(box_distance(right - left, bottom - top, x - left, y - top, w, h, radius))
    alpha = (alpha * opacity)[..., None]
    area = target[top:bottom, left:right]
    area *= 1 - alpha
    area += alpha * np.array((*colour, 1), np.float32)


def stroke(target: Pixels, points: Sequence[tuple[float, float]], thickness: float,
           colour: Colour, progress: float = 1.0, opacity: float = 1.0) -> None:
    """A round line through ``points``, drawn up to ``progress`` of its length."""
    lengths = [math.dist(a, b) for a, b in zip(points, points[1:])]
    left_over = sum(lengths) * progress
    if left_over <= 0 or opacity <= 0.003:
        return
    pad = thickness + 2
    x0 = max(int(min(p[0] for p in points) - pad), 0)
    y0 = max(int(min(p[1] for p in points) - pad), 0)
    x1 = min(math.ceil(max(p[0] for p in points) + pad), target.shape[1])
    y1 = min(math.ceil(max(p[1] for p in points) + pad), target.shape[0])
    if x1 <= x0 or y1 <= y0:
        return
    gx = np.arange(x0, x1, dtype=np.float32)[None, :] + 0.5
    gy = np.arange(y0, y1, dtype=np.float32)[:, None] + 0.5
    nearest = np.full((y1 - y0, x1 - x0), 1e6, np.float32)
    for (ax, ay), (bx, by), length in zip(points, points[1:], lengths):
        if left_over <= 0:
            break
        part = min(left_over / max(length, 1e-6), 1)
        dx, dy = (bx - ax) * part, (by - ay) * part
        along = np.clip(((gx - ax) * dx + (gy - ay) * dy) / max(dx * dx + dy * dy, 1e-6), 0, 1)
        nearest = np.minimum(nearest, np.hypot(gx - ax - along * dx, gy - ay - along * dy))
        left_over -= length
    alpha = (coverage(nearest - thickness / 2) * opacity)[..., None]
    area = target[y0:y1, x0:x1]
    area *= 1 - alpha
    area += alpha * np.array((*colour, 1), np.float32)


def blit(target: Pixels, sprite: Pixels, x: int, y: int, opacity: float = 1.0) -> None:
    left, top = max(x, 0), max(y, 0)
    right = min(x + sprite.shape[1], target.shape[1])
    bottom = min(y + sprite.shape[0], target.shape[0])
    if right <= left or bottom <= top or opacity <= 0.003:
        return
    part = sprite[top - y:bottom - y, left - x:right - x] * opacity
    area = target[top:bottom, left:right]
    area *= 1 - part[..., 3:4]
    area += part


def blurred(sprite: Pixels, radius: float) -> Pixels:
    """A blurred copy of a premultiplied sprite."""
    if radius < 0.3:
        return sprite
    image = Image.fromarray((np.clip(sprite, 0, 1) * 255).astype(np.uint8), "RGBA")
    channels = [c.filter(ImageFilter.GaussianBlur(radius)) for c in image.split()]
    return np.asarray(Image.merge("RGBA", channels), np.float32) / 255


# --- The orb ----------------------------------------------------------------
def orb(target: Pixels, cx: float, cy: float, size: float, time_s: float,
        palette: NDArray[np.float32], energy: float, opacity: float = 1.0) -> None:
    """A glassy sphere with slowly flowing colours. ``energy`` from 0 to 1 livens it up."""
    radius = size / 2
    glow = radius * (0.55 + 0.5 * energy)
    reach = radius + glow
    x0, y0 = max(int(cx - reach), 0), max(int(cy - reach), 0)
    x1, y1 = min(math.ceil(cx + reach), target.shape[1]), min(math.ceil(cy + reach), target.shape[0])
    if x1 <= x0 or y1 <= y0 or opacity <= 0.003:
        return
    u = (np.arange(x0, x1, dtype=np.float32)[None, :] + 0.5 - cx) / radius
    v = (np.arange(y0, y1, dtype=np.float32)[:, None] + 0.5 - cy) / radius
    r = np.sqrt(u * u + v * v)
    t = time_s
    # Two warped waves decide how the three colours mix, like ink in water.
    wx = u + 0.45 * np.sin(1.9 * v + 1.1 * t) + 0.2 * np.sin(3.1 * u - 0.7 * t)
    wy = v + 0.45 * np.sin(2.1 * u - 0.9 * t) + 0.2 * np.sin(2.7 * v + 1.3 * t)
    a = 0.5 + 0.5 * np.sin(1.7 * wx + 0.8 * t)
    b = 0.5 + 0.5 * np.sin(1.9 * wy - 0.6 * t + 1.7)
    colour = palette[0] * (1 - a)[..., None] + palette[1] * a[..., None]
    colour = colour * (1 - 0.65 * b)[..., None] + palette[2] * (0.65 * b)[..., None]
    # Glass: darker towards the rim, a soft light from the upper left, a thin bright edge.
    depth = np.clip(1 - r * r, 0, 1)
    colour *= (0.62 + 0.5 * np.sqrt(depth))[..., None]
    shine = np.exp(-((u + 0.36) ** 2 + (v + 0.44) ** 2) / 0.11) * 0.55
    edge = np.exp(-((r - 0.94) / 0.07) ** 2) * np.clip(0.35 - 0.45 * v, 0, 1) * 0.5
    colour += (shine + edge)[..., None]
    ball = coverage((r - 1) * radius) * opacity
    halo = np.clip(1 - (r - 1) * radius / glow, 0, 1) ** 2.6 * (0.2 + 0.3 * energy) * opacity
    halo = np.where(r > 1, halo, 0) * (1 - ball)
    tint = palette.mean(axis=0)
    area = target[y0:y1, x0:x1]
    area[..., :3] += tint * halo[..., None]  # light adds, it does not cover
    area *= (1 - ball)[..., None]
    area[..., :3] += np.clip(colour, 0, 1) * ball[..., None]
    area[..., 3] += ball
    np.clip(area, 0, 1, out=area)


# --- Text -------------------------------------------------------------------
@lru_cache(maxsize=32)
def font(size: float, weight: int) -> ImageFont.FreeTypeFont:
    """Segoe UI Variable, whose letter shapes adapt to the size."""
    try:
        face = ImageFont.truetype(str(_FONTS / "SegUIVar.ttf"), size)
        face.set_variation_by_axes([weight, min(max(size * 0.75, 5), 36)])
        return face
    except OSError:
        name = "seguisb.ttf" if weight >= 550 else "segoeui.ttf"
        try:
            return ImageFont.truetype(str(_FONTS / name), size)
        except OSError:
            return ImageFont.load_default(size)


@lru_cache(maxsize=8)
def icon_font(size: float) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(str(_FONTS / "SegoeIcons.ttf"), size)
    except OSError:
        return ImageFont.load_default(size)


def text_width(text: str, face: ImageFont.FreeTypeFont) -> float:
    return face.getlength(text)


def shorten(text: str, face: ImageFont.FreeTypeFont, width: float, from_end: bool = False) -> str:
    """Cut a line to ``width`` with an ellipsis; ``from_end`` keeps its last part."""
    if text_width(text, face) <= width:
        return text
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        part = "…" + text[-middle:] if from_end else text[:middle].rstrip() + "…"
        low, high = (middle, high) if text_width(part, face) <= width else (low, middle - 1)
    if from_end:
        return "…" + text[len(text) - low:]
    return text[:low].rstrip(" ,.;:") + "…"


def wrap(text: str, face: ImageFont.FreeTypeFont, width: float, lines: int) -> list[str]:
    """Break text into at most ``lines`` lines; the last one is shortened if needed."""
    result: list[str] = []
    for paragraph in text.split("\n"):
        line = ""
        for word in paragraph.split():
            longer = f"{line} {word}".strip()
            if line and text_width(longer, face) > width:
                result.append(line)
                line = word
            else:
                line = longer
        if line:
            result.append(line)
    if len(result) > lines:
        result = [*result[:lines - 1], " ".join(result[lines - 1:])]
    return [shorten(line, face, width) for line in result]


class Sheet:
    """A transparent sheet for the parts of a scene that do not move."""

    def __init__(self, width: int, height: int) -> None:
        self.size = (max(width, 1), max(height, 1))
        self.pixels: Pixels = np.zeros((self.size[1], self.size[0], 4), np.float32)

    def text(self, x: float, middle: float, text: str, face: ImageFont.FreeTypeFont,
             colour: Colour = (1, 1, 1), opacity: float = 1.0, anchor: str = "l") -> None:
        """Write one line, vertically centred on the capital letters."""
        mask = Image.new("L", self.size)
        top = face.getbbox("H", anchor="ls")[1]
        ImageDraw.Draw(mask).text((x, middle - top / 2), text, font=face, fill=255,
                                  anchor=f"{anchor}s")
        alpha = (np.asarray(mask, np.float32) / 255 * opacity)[..., None]
        self.pixels *= 1 - alpha
        self.pixels += alpha * np.array((*colour, 1), np.float32)

    def icon(self, x: float, y: float, glyph: str, size: float, opacity: float = 1.0) -> None:
        mask = Image.new("L", self.size)
        ImageDraw.Draw(mask).text((x, y), glyph, font=icon_font(size), fill=255, anchor="mm")
        alpha = (np.asarray(mask, np.float32) / 255 * opacity)[..., None]
        self.pixels *= 1 - alpha
        self.pixels += alpha
