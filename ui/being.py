"""The presence in the island: a head and shoulders in halftone, a still grid of dots that grow with the light.

Behind the dots is a real form in space, lit like a bust in a dark room, and not a drawing of a face. It has no mouth and makes no
grimaces. What it feels shows in where it looks, how it holds its head, and how light travels over it: inwards while
it listens, outwards from the throat while it speaks, across the eyes while it searches. The key light follows the
pointer. It has no eyes either: where it looks is where it turns. Movements are slow and never jump.
"""

import math
import re
from dataclasses import dataclass, fields, replace
from functools import lru_cache

import numpy as np
from numpy.typing import NDArray

from ui.paint import Pixels

Array = NDArray[np.float32]


# --- How it holds itself ------------------------------------------------------------------------
@dataclass(frozen=True)
class Bearing:
    """Angles in parts of a right angle, the rest from 0 to 1."""

    yaw: float = 0.0  # to the right
    pitch: float = 0.0  # down
    tilt: float = 0.0
    lift: float = 0.0  # the shoulders
    light: float = 0.8  # how much light falls on it
    side: float = -0.55  # where the light comes from, left to right
    above: float = -0.6
    rim: float = 0.35  # light along the outline, from behind


FACES: dict[str, Bearing] = {
    "calm": Bearing(), "warm": Bearing(tilt=0.07, light=0.9, rim=0.45, side=-0.4), "proud": Bearing(pitch=-0.14, light=1.0, lift=0.05, rim=0.5),
    "curious": Bearing(yaw=0.12, pitch=-0.05, tilt=0.16, light=0.85), "thinking": Bearing(yaw=0.26, pitch=-0.2, tilt=-0.06, light=0.62, above=-0.95, side=0.2),
    "focused": Bearing(pitch=0.14, light=0.78, rim=0.3), "attentive": Bearing(yaw=-0.12, pitch=0.03, tilt=0.11, light=0.85, rim=0.5),
    "alert": Bearing(pitch=-0.07, light=1.0, lift=0.07, rim=0.6, side=0.0), "sorry": Bearing(pitch=0.3, tilt=-0.08, light=0.42, lift=-0.08, rim=0.3),
    "concerned": Bearing(pitch=0.1, tilt=-0.11, light=0.6, lift=-0.03, rim=0.45), "serious": Bearing(light=0.7, rim=0.7, side=0.0, above=-0.8),
    "resting": Bearing(pitch=0.2, tilt=0.05, light=0.34, rim=0.3, lift=-0.04)}
# How light or the head moves.
POSES = ("still", "speak", "listen", "think", "search", "read", "write", "count", "build", "work", "receive", "steady", "nod", "shake")
Mood = tuple[str, str]

# What Douglas says it is doing tells how it looks while it does it. The first that matches counts.
_DOING: tuple[tuple[str, Mood], ...] = (
    (r"\b(?:trying out|test(?:ing|ed)?|build(?:ing)?|program|helper)", ("focused", "build")),
    (r"\b(?:calculat|counting|figures|comparing|table|excel)", ("focused", "count")),
    (r"\b(?:look(?:ing)? (?:up|for|online)|search|find(?:ing)?|web|website|google)", ("curious", "search")),
    (r"\b(?:read|looking at|studying|video|guides?|manual)", ("focused", "read")),
    (r"\b(?:writ|typing|changing|draft|making|translat|draw|paint)", ("focused", "write")),
    (r"\b(?:cop(?:y|ied)|mov(?:e|ing)|saving|folder|download|zip)", ("calm", "receive")))
# It answers to what a button would do before it is pressed.
PREVIEW: dict[str, Mood] = {"yes": ("warm", "nod"), "no": ("serious", "shake"), "stop": ("alert", "steady"), "type": ("attentive", "read"), "add": ("curious", "receive"), "submit": ("warm", "nod")}


def mood_for(text: str) -> Mood:
    return next((mood for pattern, mood in _DOING if re.search(rf"(?i){pattern}", text)), ("focused", "work"))


# --- The form -------------------------------------------------------------------------------------
# Height, half width, half depth, and how far the slice sits to the back. The head reaches from -1 to 1.
_HEAD = np.array([(-1.0, 0.05, 0.06, -0.10), (-0.97, 0.22, 0.27, -0.10), (-0.88, 0.41, 0.50, -0.09), (-0.72, 0.56, 0.69, -0.08), (-0.48, 0.665, 0.81, -0.06), (-0.18, 0.69, 0.82, -0.04), (0.08, 0.665, 0.76, 0.0),
                  (0.32, 0.625, 0.67, 0.03), (0.54, 0.555, 0.58, 0.07), (0.74, 0.46, 0.48, 0.11), (0.90, 0.335, 0.36, 0.16), (1.0, 0.17, 0.20, 0.20)], np.float32)
_BUST = np.array([(0.86, 0.33, 0.33, -0.16), (1.12, 0.315, 0.32, -0.17), (1.32, 0.36, 0.33, -0.18), (1.46, 0.48, 0.34, -0.18), (1.58, 0.74, 0.36, -0.17), (1.72, 0.99, 0.40, -0.15), (1.90, 1.17, 0.45, -0.12),
                  (2.15, 1.27, 0.50, -0.08), (2.6, 1.31, 0.55, -0.04), (3.2, 1.30, 0.56, -0.04)], np.float32)
_NECK = np.array((0.0, 0.95, -0.15), np.float32)  # the head turns around this point


def _slices(table: Array, y: Array, around: Array, face: bool) -> Array:
    """Points of the surface at heights ``y`` and angles ``around``, 0 being the front."""
    wide, deep, back = (np.interp(y, table[:, 0], table[:, k]) for k in (1, 2, 3))
    x, z = wide * np.sin(around), deep * np.cos(around) + back
    if face:
        front = np.clip(np.cos(around), 0, 1)
        nose = np.exp(-(x / 0.095) ** 2) * np.exp(-((y - 0.20) / np.where(y < 0.20, 0.21, 0.085)) ** 2) * 0.15
        sockets = np.exp(-((np.abs(x) - 0.26) / 0.135) ** 2 - ((y + 0.07) / 0.12) ** 2) * 0.085
        brow = np.exp(-((y + 0.235) / 0.07) ** 2) * np.exp(-(x / 0.48) ** 4) * 0.05
        cheek = np.exp(-((np.abs(x) - 0.40) / 0.15) ** 2 - ((y - 0.20) / 0.15) ** 2) * 0.045
        lips = np.exp(-(x / 0.17) ** 2) * (np.exp(-((y - 0.475) / 0.04) ** 2) + np.exp(-((y - 0.575) / 0.045) ** 2)) * 0.03
        chin = np.exp(-(x / 0.18) ** 2 - ((y - 0.84) / 0.09) ** 2) * 0.05
        z = z + (nose - sockets + brow + cheek + lips + chin) * front
    return np.stack([x, y, z], -1).astype(np.float32)


@lru_cache(maxsize=12)
def _form(line: float, gap: float, bust: bool) -> tuple[Array, Array, Array]:
    """Points, their directions, and how much they belong to the head. ``line``: between rows; ``gap``: within a row."""
    points, ways, heads = [], [], []
    for table, first, last, face in ((_HEAD, -0.985, 0.985, True), *(((_BUST, 1.0, 3.1, False),) if bust else ())):
        count = max(int((last - first) / line), 6)
        for row, y in enumerate(np.linspace(first, last, count)):
            wide = float(np.interp(y, table[:, 0], table[:, 1]))
            deep = float(np.interp(y, table[:, 0], table[:, 2]))
            n = max(int(math.pi * (wide + deep) / gap), 3)
            # Every second row begins half a step later, so that no columns appear.
            around = (np.arange(n) + 0.5 * (row % 2)) / n * 2 * math.pi
            around = around[np.cos(around) > -0.45]  # nobody ever sees the back
            heights = np.full(len(around), y)
            here = _slices(table, heights, around, face)
            step = 0.02
            along = _slices(table, heights, around + step, face) - _slices(table, heights, around - step, face)
            down = _slices(table, heights + step, around, face) - _slices(table, heights - step, around, face)
            way = np.cross(down, along)
            way /= np.maximum(np.linalg.norm(way, axis=1, keepdims=True), 1e-6)
            way *= np.where((way * np.stack([np.sin(around), 0 * around, np.cos(around)], 1)).sum(1, keepdims=True) < 0, -1, 1)
            points.append(here)
            ways.append(way)
            # The neck follows the head a little.
            heads.append(np.full(len(around), 1.0 if face else max(0.0, 0.55 - 1.2 * (y - 1.0))))
    return np.concatenate(points), np.concatenate(ways).astype(np.float32), np.concatenate(heads).astype(np.float32)


_ROWS = 0.87  # rows of a grid of triangles lie closer than its columns
_NAMES = [f.name for f in fields(Bearing)]


def _turn(points: Array, yaw: float, pitch: float, tilt: float) -> Array:
    cy, sy, cp, sp, ct, st = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch), math.cos(tilt), math.sin(tilt)
    x, y, z = points[:, 0], points[:, 1], points[:, 2]
    x, z = x * cy + z * sy, z * cy - x * sy
    y, z = y * cp + z * sp, z * cp - y * sp
    return np.stack([x * ct - y * st, x * st + y * ct, z], 1).astype(np.float32)


class Being:
    """Holds itself as its mood wants, always on the way and never jumping."""

    BLINK_S = 1.5  # how long a glint takes to pass

    def __init__(self, mood: Mood) -> None:
        self.mood, self.time = mood, 0.0
        self.now = self._values(FACES[mood[0]])
        self._speed = np.zeros_like(self.now)
        self._moves = {mood[1]: 1.0}  # how strongly each way of moving is felt; they fade into each other
        self._since, self._blink_at, self._level, self._voice = 9.0, -9.0, 0.0, 0.0
        self._loose = 0.0  # how far the points are from their places

    @staticmethod
    def _values(bearing: Bearing) -> Array:
        return np.array([getattr(bearing, name) for name in _NAMES], np.float32)

    def show(self, mood: Mood) -> None:
        if mood == self.mood or mood[0] not in FACES or mood[1] not in POSES:
            return
        self._loose = min(self._loose + (0.5 if mood[1] != self.mood[1] else 0.2), 1.0)
        self.mood, self._since = mood, 0.0
        self._moves.setdefault(mood[1], 0.0)

    def blink(self) -> None:
        self._blink_at = self.time

    def step(self, dt: float, level: float = 0.0, pointer: tuple[float, float] | None = None, calm: bool = False, speaks: bool = False) -> None:
        """``pointer``: where the mouse is, in heads from the middle of the face. ``speaks``: its voice is heard."""
        self.time += dt
        self._since += dt
        t = 0.0 if calm else self.time
        self._level += (level - self._level) * (1 - math.exp(-dt * 12))
        voice = 0.55 + 0.45 * math.sin(t * 9.1) * math.sin(t * 3.7 + 1) if speaks else 0.0
        self._voice += (voice - self._voice) * (1 - math.exp(-dt * 10))
        for name in list(self._moves):
            goal = 1.0 if name == self.mood[1] else 0.0
            self._moves[name] += (goal - self._moves[name]) * (1.0 if calm else 1 - math.exp(-dt * 6))
            if goal == 0 and self._moves[name] < 0.01:
                del self._moves[name]
        b, move, fade = FACES[self.mood[0]], self.mood[1], math.exp(-self._since * 1.7)
        yaw, pitch = {"search": (0.30 * math.sin(t * 1.25), 0.0), "read": (0.10 * math.sin(t * 1.7), 0.06), "write": (0.05 * math.sin(t * 1.1), 0.08), "count": (0.0, 0.04 * math.sin(t * 1.6)),
                      "think": (0.05 * math.sin(t * 0.7), 0.04 * math.sin(t * 0.9)), "speak": (0.07 * math.sin(t * 0.8), 0.035 * math.sin(t * 1.9)), "nod": (0.0, 0.26 * math.sin(self._since * 6.5) * fade),
                      "shake": (0.28 * math.sin(self._since * 7) * fade, 0.0)}.get(move, (0.03 * math.sin(t * 0.5), 0.015 * math.sin(t * 0.7)))
        if self.mood == ("calm", "still"):
            yaw = pitch = 0.0
        b = replace(b, yaw=b.yaw + yaw, pitch=b.pitch + pitch)
        if pointer is not None:  # it turns to whoever comes near, and the light comes with them
            far = math.hypot(*pointer)
            near = 1 / (1 + (far / 16) ** 2)
            to_x, to_y = pointer[0] / max(far, 2.5), pointer[1] / max(far, 2.5)
            b = replace(b, yaw=b.yaw * (1 - near) + 0.42 * to_x * near, pitch=b.pitch * (1 - near) + 0.26 * to_y * near, side=b.side * (1 - near) + 0.9 * to_x * near,
                        above=b.above * (1 - near) + near * min(to_y, 0.1) * 0.9, light=min(b.light + 0.15 * near, 1.0))
        goal = self._values(b)
        if calm:
            self.now, self._loose = goal, 0.0
            return
        left = min(dt, 0.1)
        while left > 1e-4:  # small steps keep it steady at a low frame rate
            part = min(left, 1 / 90)
            left -= part
            self._speed += ((goal - self.now) * 9.5 ** 2 - self._speed * 2 * 0.92 * 9.5) * part
            self.now = (self.now + self._speed * part).astype(np.float32)
        self._loose *= math.exp(-dt * 3.2)

    def resting(self) -> bool:
        """Only an idle island stands still; from time to time a little light passes over it."""
        return (self.mood == ("calm", "still") and self._since > 0.6 and self.time - self._blink_at > self.BLINK_S + 0.1 and self._loose < 0.012
                and len(self._moves) == 1 and float(np.abs(self._speed).max()) < 0.012 and self._level < 0.02 and self._voice < 0.02)

    # --- Light that travels ------------------------------------------------------------------
    def _travelling(self, p: Array) -> Array:
        """What the way of moving adds to the light of each point."""
        t, x, y = self.time, p[:, 0], p[:, 1]
        total = np.zeros(len(p), np.float32)

        def band(distance: Array, width: float) -> Array:
            return np.exp(-(distance / width) ** 2)
        glint = (t - self._blink_at) / self.BLINK_S
        if 0 < glint < 1:
            total += (0.5 * band((x - 0.4 * y) - (-1.3 + 2.6 * glint), 0.2) * math.sin(math.pi * glint)).astype(np.float32)
        for name, share in self._moves.items():
            if name == "speak":  # from the throat outwards
                far = np.hypot(x, y - 1.15)
                add = (0.10 + 0.75 * self._voice) * np.maximum(np.sin(far * 5.2 - t * 6.0), 0) ** 2 * np.exp(-far * 0.75)
            elif name == "listen":  # from both sides inwards
                add = (0.14 + 0.95 * self._level) * np.maximum(np.sin(np.abs(x) * 6.5 + t * 4.2), 0) ** 2 * np.clip(np.abs(x) * 1.5, 0.15, 1)
            elif name == "think":  # rises to the crown
                add = 0.62 * band(y - (0.9 - 2.1 * (t * 0.28 % 1)), 0.24) * math.sin(math.pi * (t * 0.28 % 1))
            elif name == "search":  # a beam at the height of the eyes
                add = 0.75 * band(x - 0.78 * math.sin(t * 1.25 + 0.35), 0.17) * np.exp(-((y + 0.05) / 0.75) ** 2)
            elif name == "read":  # line by line
                down = t * 0.42 % 1
                add = 0.6 * band(y - (-0.75 + 1.6 * down), 0.10) * math.sin(math.pi * down)
            elif name == "write":
                along = t * 0.5 % 1
                add = 0.6 * band(x - (-1.2 + 2.4 * along), 0.22) * np.clip((y - 0.2) * 1.2, 0, 1) * math.sin(math.pi * along)
            elif name == "count":  # step by step
                add = 0.45 * band(y - (1.6 - 2.3 * (math.floor(t * 2.6) % 7) / 6), 0.15) * (1 - 0.6 * (t * 2.6 % 1))
            elif name == "build":  # it is put together from below
                up = t * 0.3 % 1
                add = np.where(y > 2.4 - 3.5 * up, 0.16, -0.22) + 0.5 * band(y - (2.4 - 3.5 * up), 0.12)
            elif name == "work":
                add = 0.42 * band((x + 0.5 * y) - (-1.6 + 3.9 * (t * 0.36 % 1)), 0.32)
            elif name == "receive":  # from below
                add = 0.55 * band(y - (2.4 - 2.2 * (t * 0.45 % 1)), 0.34) * (1 - (t * 0.45 % 1))
            else:
                continue
            total += (share * add).astype(np.float32)
        return total

    def _lit(self, form: tuple[Array, Array, Array], r: float, body: float, room: float) -> tuple[Array, Array, Array]:
        """Where the points of a form are now, in heads, which way they face, and how much light each has."""
        b = Bearing(*(float(v) for v in self.now))
        points, ways, heads = form
        breath = 0.012 * math.sin(self.time * 1.5)
        quarter = math.pi / 2
        mine = heads[:, None]
        p = (_turn(points - _NECK, b.yaw * quarter, b.pitch * quarter, b.tilt * quarter) + _NECK) * mine + points * (1 - mine)
        n = _turn(ways, b.yaw * quarter, b.pitch * quarter, b.tilt * quarter) * mine + ways * (1 - mine)
        p[:, 1] -= (1 - heads) * (b.lift + breath)
        near = np.clip(n[:, 2] * 3.2 + 0.25, 0, 1)  # what turns away disappears
        lamp = np.array((b.side, b.above, 0.75), np.float32)
        lamp /= np.linalg.norm(lamp)
        lit = np.clip(n @ lamp, 0, 1) ** 1.45
        edge = np.clip(1 - n[:, 2], 0, 1) ** 2.4
        light = 0.09 + 1.18 * b.light * lit + 0.60 * b.rim * edge
        light += self._travelling(points) * (0.35 + 0.65 * np.clip(n[:, 2], 0, 1))
        light *= np.where(heads < 1, 0.72 * np.clip((points[:, 1] - 0.95) * 3.2, 0.25, 1), 1)  # the chin throws a shadow
        light = np.clip(light * near, 0, None) ** 0.78 * 1.12
        if body > 0.02:
            light *= np.where(heads < 1, body, 1)
            # It comes out of the dark and goes back into it; nothing is cut off.
            light *= np.clip((room / r - p[:, 1]) * 1.1, 0, 1)
            depth = np.hypot(points[:, 0] * 0.62, np.maximum(points[:, 1] - 1.25, 0))
            light *= np.where(heads < 1, np.clip(1.30 - 1.02 * depth, 0, 1) ** 1.3, 1)
        if self._loose > 0.01:
            way = np.sin(points @ np.array([[12.9, 4.1], [7.2, 15.1], [3.3, 8.8]], np.float32) * 3 + self.time * 1.2)
            p[:, :2] += (n[:, :2] * 0.16 + way * 0.07) * self._loose
        return p, n, light.astype(np.float32)

    @staticmethod
    def _shade(light: Array, palette: Array) -> Array:
        """Cool white light. The colour of the moment is only felt in the shadows and where light travels."""
        tint = np.clip(palette[0] * 0.35 + palette[1] * 0.65, 0, 1)
        share = np.clip(0.42 - 0.34 * np.clip(light, 0, 1), 0.08, 1)[:, None]
        return np.clip(np.array((0.90, 0.95, 1.0), np.float32) * (1 - share) + tint * share, 0, 1).astype(np.float32)

    def draw(self, target: Pixels, cx: float, cy: float, size: float, palette: Array, energy: float, body: float = 0.0, room: float = 1e6, opacity: float = 1.0) -> None:
        """A still grid whose dots grow with the light that falls on them, like fine print.

        ``size``: the height of the head. ``body``: 0 only the head, 1 with its shoulders. ``room``: where it has to end,
        in pixels below the middle of the head.
        """
        r = size / 2
        p, _, light = self._lit(_form(round(1.15 / r, 3), round(1.05 / r, 3), body > 0.02), r, body, room)
        # The dots keep their distance on the screen: a larger figure has more of them.
        gap = max(2.7, r * 0.088)
        row = np.round(p[:, 1] * r / (gap * _ROWS))
        column = np.round(p[:, 0] * r / gap - 0.5 * (row % 2))
        half = int(4 * r / gap) + 8
        seen = (light > 0.01) & (np.abs(row) < half) & (np.abs(column) < half)
        cells = 4 * half * half
        place = ((row[seen] + half) * 2 * half + column[seen] + half).astype(np.int64)
        count = np.bincount(place, None, cells)
        used = np.nonzero(count)[0]
        bright = (np.bincount(place, light[seen], cells)[used] / count[used]).astype(np.float32)
        row, column = used // (2 * half) - half, used % (2 * half) - half
        at = np.stack([(column + 0.5 * (row % 2)) * gap + cx, row * gap * _ROWS + cy], 1).astype(np.float32)
        radius = gap * 0.5 * np.clip(bright, 0, 1.05) ** 0.62
        strength = np.clip(bright * 3, 0, 1) * (0.55 + 0.45 * np.clip(bright, 0, 1)) * opacity
        _splat(target, at, radius.astype(np.float32), strength.astype(np.float32), self._shade(bright, palette))


def _splat(target: Pixels, at: Array, radius: Array, light: Array, colour: Array, shine: float = 0.0) -> None:
    """All points at once, placed to a part of a pixel. ``shine``: a soft glow around them."""
    keep = light > 0.02
    at, radius, light, colour = at[keep], radius[keep], light[keep], colour[keep]
    if not len(at):
        return
    reach = math.ceil(float(radius.max()) + (4 if shine else 0.5))
    x0, y0 = max(math.floor(float(at[:, 0].min())) - reach - 1, 0), max(math.floor(float(at[:, 1].min())) - reach - 1, 0)
    x1, y1 = min(math.ceil(float(at[:, 0].max())) + reach + 2, target.shape[1]), min(math.ceil(float(at[:, 1].max())) + reach + 2, target.shape[0])
    if x1 <= x0 or y1 <= y0:
        return
    steps = np.arange(-reach, reach + 1)
    base = np.floor(at).astype(np.int32)
    px, py = base[:, 0, None, None] + steps[None, None, :], base[:, 1, None, None] + steps[None, :, None]
    away = np.hypot(px + 0.5 - at[:, 0, None, None], py + 0.5 - at[:, 1, None, None])
    solid = np.clip(radius[:, None, None] + 0.5 - away, 0, 1)
    if shine:
        solid = np.maximum(solid, shine * np.exp(-np.maximum(away - radius[:, None, None], 0) / 0.9))
    solid = solid * light[:, None, None]
    px, py = np.broadcast_arrays(px, py)
    inside = (px >= x0) & (px < x1) & (py >= y0) & (py < y1) & (solid > 0.004)
    place = ((py - y0) * (x1 - x0) + (px - x0))[inside]
    which = np.broadcast_to(np.arange(len(at))[:, None, None], px.shape)[inside]
    part, count = solid[inside], (x1 - x0) * (y1 - y0)
    cover = np.zeros(count, np.float32)
    np.maximum.at(cover, place, part.astype(np.float32))
    weight = np.maximum(np.bincount(place, part, count), 1e-4)
    mixed = np.stack([np.bincount(place, part * colour[which, c], count) / weight for c in range(3)], 1).reshape(y1 - y0, x1 - x0, 3)
    alpha = cover.reshape(y1 - y0, x1 - x0)[..., None]
    area = target[y0:y1, x0:x1]
    area *= 1 - alpha
    area[..., :3] += (mixed * alpha).astype(np.float32)
    area[..., 3] += alpha[..., 0]
    np.clip(area, 0, 1, out=area)
