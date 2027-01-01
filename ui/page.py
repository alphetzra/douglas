"""Draws a board: trees, graphs, charts, tables, points and words. Measures are in points of a screen at 100 %.

Nothing here opens a window or listens to the mouse: a page is a picture, and a list of the places that react to a click.
"""

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from PIL import Image, ImageDraw

from core.board import Board, Branch, Chart, Graph, Points, Table, Tree, Words, number
from ui import paint

BACK, CARD, RAISED, LINE = "#111214", "#1a1b1f", "#24262b", "#34363d"
INK, SOFT, FAINT = "#efefef", "#a3a5ab", "#74767d"
ACCENT, ACCENT_DIM = "#338ced", "#1d3a5c"
# One colour for each series, in this order, checked for people who see colours differently.
SERIES = ("#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263")
_FINE = 3  # shapes are drawn this much larger and then made smaller, for smooth edges
MARGIN = 28.0
FOOT = 74.0
SIDE = 330.0
ROW = 46.0
_FOLDER, _FILE = "\ue8b7", "\ue8a5"


@dataclass(frozen=True)
class Spot:
    """A place that reacts: what it is, and which one."""

    x: float
    y: float
    w: float
    h: float
    kind: str
    data: Any

    def holds(self, x: float, y: float) -> bool:
        return self.x <= x < self.x + self.w and self.y <= y < self.y + self.h


class Draw:
    """Shapes below, letters above, both as sharp as the screen allows."""

    def __init__(self, w: float, h: float, scale: float, back: str = BACK) -> None:
        self.scale, self.size = scale, (max(1, round(w * scale)), max(1, round(h * scale)))
        self._k = scale * _FINE
        self._big = Image.new("RGB", (self.size[0] * _FINE, self.size[1] * _FINE), back)
        self._pen = ImageDraw.Draw(self._big)
        self._letters: list[tuple[float, float, str, Any, str, str]] = []

    def box(self, x: float, y: float, w: float, h: float, radius: float, fill: str | None, edge: str | None = None, thick: float = 1.0) -> None:
        if w <= 0 or h <= 0:
            return
        k = self._k
        self._pen.rounded_rectangle((x * k, y * k, (x + w) * k - 1, (y + h) * k - 1), min(radius, w / 2, h / 2) * k, fill, edge, round(thick * k) if edge else 0)

    def line(self, points: Sequence[tuple[float, float]], colour: str, thick: float = 1.0) -> None:
        k = self._k
        self._pen.line([(x * k, y * k) for x, y in points], colour, max(1, round(thick * k)), "curve")

    def curve(self, a: tuple[float, float], b: tuple[float, float], colour: str, thick: float = 1.2, upright: bool = False) -> None:
        (x0, y0), (x1, y1) = a, b
        mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        c, d = ((x0, my), (x1, my)) if upright else ((mx, y0), (mx, y1))
        self.line([((1 - t) ** 3 * x0 + 3 * (1 - t) ** 2 * t * c[0] + 3 * (1 - t) * t * t * d[0] + t ** 3 * x1,
                    (1 - t) ** 3 * y0 + 3 * (1 - t) ** 2 * t * c[1] + 3 * (1 - t) * t * t * d[1] + t ** 3 * y1) for t in (i / 24 for i in range(25))], colour, thick)

    def corner(self, a: tuple[float, float], by: tuple[float, float], b: tuple[float, float], colour: str, thick: float = 1.2) -> None:
        """A round corner from ``a`` to ``b`` around ``by``."""
        self.line([((1 - t) ** 2 * a[0] + 2 * (1 - t) * t * by[0] + t * t * b[0], (1 - t) ** 2 * a[1] + 2 * (1 - t) * t * by[1] + t * t * b[1]) for t in (i / 10 for i in range(11))], colour, thick)

    def dot(self, x: float, y: float, r: float, fill: str) -> None:
        k = self._k
        self._pen.ellipse(((x - r) * k, (y - r) * k, (x + r) * k, (y + r) * k), fill)

    def tip(self, x: float, y: float, colour: str, size: float = 5.0) -> None:
        """An arrow head that points down to (x, y)."""
        k = self._k
        self._pen.polygon([(x * k, y * k), ((x - size) * k, (y - size * 1.5) * k), ((x + size) * k, (y - size * 1.5) * k)], colour)

    def font(self, size: float, weight: int = 400) -> Any:
        return paint.font(round(size * self.scale, 1), weight)

    def width(self, text: str, size: float, weight: int = 400) -> float:
        return paint.text_width(text, self.font(size, weight)) / self.scale

    def cut(self, text: str, size: float, room: float, weight: int = 400) -> str:
        return paint.shorten(text, self.font(size, weight), room * self.scale)

    def text(self, x: float, y: float, text: str, size: float, colour: str = INK, weight: int = 400, anchor: str = "l") -> None:
        """One line, its middle at ``y``."""
        self._letters.append((x, y, text, self.font(size, weight), colour, f"{anchor}m"))

    def icon(self, x: float, y: float, glyph: str, size: float, colour: str) -> None:
        self._letters.append((x, y, glyph, paint.icon_font(round(size * self.scale, 1)), colour, "mm"))

    def wrapped(self, x: float, y: float, text: str, size: float, room: float, colour: str = INK, weight: int = 400, most: int = 99, gap: float = 1.45) -> float:
        """Several lines from the top ``y`` on. Returns where they end."""
        for line in lines_of(self, text, size, room, weight, most):
            self.text(x, y + size * gap / 2, line, size, colour, weight)
            y += size * gap
        return y

    def done(self) -> Image.Image:
        image = self._big.reduce(_FINE)
        pen = ImageDraw.Draw(image)
        for x, y, text, face, colour, anchor in self._letters:
            pen.text((x * self.scale, y * self.scale), text, colour, face, anchor)
        return image


def lines_of(d: Draw, text: str, size: float, room: float, weight: int = 400, most: int = 99) -> list[str]:
    out: list[str] = []
    for paragraph in text.split("\n"):
        out += paint.wrap(paragraph, d.font(size, weight), room * d.scale, 99) or [""]
    return out if len(out) <= most else [*out[:most - 1], d.cut(" ".join(out[most - 1:]), size, room, weight)]


def short(value: float) -> str:
    """A figure for a label: whole numbers whole, thousands apart, very large ones shortened."""
    if abs(value) >= 1e6:
        return f"{value / 1e6:,.1f}".rstrip("0").rstrip(".") + " M"
    return f"{value:,.0f}" if abs(value - round(value)) < 1e-9 or abs(value) >= 1000 else f"{value:,.2f}".rstrip("0").rstrip(".")


def steps_to(top: float) -> list[float]:
    """Round numbers for an axis from 0 to at least ``top``."""
    if top <= 0:
        return [0.0, 1.0]
    raw = top / 4
    power = 10 ** math.floor(math.log10(raw))
    step = next(power * m for m in (1, 2, 2.5, 5, 10) if power * m >= raw - 1e-12)
    return [step * i for i in range(math.ceil(top / step - 1e-9) + 1)]


class Page:
    """One look at a board: how far it is scrolled, what is chosen, where the mouse is."""

    def __init__(self, board: Board, w: float = 1120, h: float = 760, scale: float = 1.0) -> None:
        self.board, self.w, self.h, self.scale = board, w, h, scale
        self.scrolled = self.side_scrolled = 0.0
        self.tall = self.side_tall = 0.0
        self.chosen: Any = None
        self.hover: Spot | None = None
        self.into: str | None = None  # the branch something is held above
        self.order: dict[int, tuple[int, bool]] = {}  # how tables are sorted by a click
        self.note = ""
        self._head: tuple[tuple[str, float, float], float] | None = None
        self.spots: list[Spot] = []
        tree = self.tree
        if tree is not None and tree.branches:
            self.chosen = max(tree.branches, key=lambda b: len(b.items)).path

    @property
    def tree(self) -> Tree | None:
        return next((part for part in self.board.parts if isinstance(part, Tree)), None)

    @property
    def body(self) -> tuple[float, float, float, float]:
        """Where the parts are."""
        side = SIDE if self.tree is not None else 0.0
        return 0.0, self.head, self.w - side, self.h - self.head - FOOT

    @property
    def head(self) -> float:
        now = self.board.intro, self.w, self.scale
        if self._head is None or self._head[0] != now:
            lines = len(lines_of(Draw(1, 1, self.scale), self.board.intro, 14, min(self.w - 2 * MARGIN, 980), 400, 4)) if self.board.intro else 0
            self._head = now, 70.0 + 21.0 * lines
        return self._head[1]

    def at(self, x: float, y: float) -> Spot | None:
        return next((spot for spot in reversed(self.spots) if spot.holds(x, y)), None)

    def scroll(self, x: float, by: float) -> None:
        room = self.body[3]
        if self.tree is not None and x > self.w - SIDE:
            self.side_scrolled = min(max(0.0, self.side_scrolled + by), max(0.0, self.side_tall - room))
        else:
            self.scrolled = min(max(0.0, self.scrolled + by), max(0.0, self.tall - room))

    def _is(self, kind: str, data: Any) -> bool:
        return self.hover is not None and self.hover.kind == kind and self.hover.data == data

    # --- The whole page ---------------------------------------------------------------------
    def draw(self) -> Image.Image:
        self.spots = []
        d = Draw(self.w, self.h, self.scale)
        d.text(MARGIN, 38, d.cut(self.board.title, 22, self.w - 2 * MARGIN, 600), 22, INK, 600)
        if self.board.intro:
            d.wrapped(MARGIN, 60, self.board.intro, 14, min(self.w - 2 * MARGIN, 980), SOFT, most=4, gap=1.5)
        self._foot(d)
        page = d.done()
        x, y, w, h = self.body
        if w > 60 and h > 30:
            page.paste(self._parts(w, h, y), (round(x * self.scale), round(y * self.scale)))
            if self.tree is not None:
                page.paste(self._side(self.tree, SIDE, h, w, y), (round(w * self.scale), round(y * self.scale)))
        return page

    def _foot(self, d: Draw) -> None:
        top = self.h - FOOT
        d.line([(0, top), (self.w, top)], LINE)
        x = self.w - MARGIN
        for i, (label, say) in reversed(list(enumerate(self.board.actions))):
            w = d.width(label, 14, 600) + 36
            x -= w
            lit = self._is("action", say)
            d.box(x, top + 18, w, 38, 19, ("#4b9df2" if lit else ACCENT) if i == 0 else (LINE if lit else RAISED))
            d.text(x + w / 2, top + 37, label, 14, "#ffffff" if i == 0 else INK, 600, "m")
            self.spots.append(Spot(x, top + 18, w, 38, "action", say))
            x -= 10
        self.field = MARGIN, top + 18, max(120.0, x - MARGIN - 4), 38.0  # where the window puts the line to write in
        d.box(*self.field, 19, CARD, LINE)
        if self.note:
            d.text(MARGIN + 4, top - 14, self.note, 13, "#f18a59")

    def _parts(self, w: float, h: float, top: float) -> Image.Image:
        d = Draw(w, h, self.scale)
        y = 10.0 - self.scrolled
        for number_, part in enumerate(self.board.parts):
            if part.title and not isinstance(part, Tree) and part.title.strip().lower() != self.board.title.strip().lower():
                d.text(MARGIN, y + 12, d.cut(part.title, 15, w - 2 * MARGIN, 600), 15, INK, 600)
                y += 34
            before = len(self.spots)
            if isinstance(part, Words):
                y = d.wrapped(MARGIN, y, part.text, 15, min(w - 2 * MARGIN, 820), INK, gap=1.55)
            elif isinstance(part, Points):
                y = self._points(d, part, y, w, h)
            elif isinstance(part, Table):
                y = self._table(d, part, number_, y, w, h)
            elif isinstance(part, Chart):
                y = {"bars": self._bars, "lines": self._lines, "shares": self._shares}[part.kind](d, part, y, w)
            elif isinstance(part, Graph):
                y = self._graph(d, part, y, w)
            else:
                y = self._tree(d, part, y, w)
            # What is scrolled out of sight must not react.
            self.spots[before:] = [Spot(s.x, max(s.y, 0) + top, s.w, min(s.y + s.h, h) - max(s.y, 0), s.kind, s.data) for s in self.spots[before:] if s.y + s.h > 0 and s.y < h]
            y += 26
        self.tall = y + self.scrolled
        self._bar(d, w, h, self.scrolled, self.tall)
        return d.done()

    @staticmethod
    def _bar(d: Draw, w: float, h: float, scrolled: float, tall: float) -> None:
        """A quiet sign that there is more."""
        if tall > h + 2:
            size = max(36.0, h * h / tall)
            d.box(w - 8, 4 + (h - 8 - size) * scrolled / max(1.0, tall - h), 4, size, 2, LINE)

    # --- Words in order -----------------------------------------------------------------------
    def _points(self, d: Draw, part: Points, y: float, w: float, h: float) -> float:
        room = min(w - 2 * MARGIN, 900)
        for i, (head, more) in enumerate(part.items, 1):
            first, rest = lines_of(d, head, 15, room - 58, 600, 4), lines_of(d, more, 14, room - 58, 400, 12) if more else []
            tall = 22 + len(first) * 21 + len(rest) * 21
            if y + tall > 0 and y < h:
                chosen = self.chosen == head
                d.box(MARGIN, y, room, tall, 12, ACCENT_DIM if chosen else RAISED if self._is("about", head) else CARD)
                if part.numbered:
                    d.text(MARGIN + 23, y + 22, str(i), 14, SOFT, 600, "m")
                else:
                    d.dot(MARGIN + 23, y + 22, 3.5, ACCENT)
                at = d.wrapped(MARGIN + 44, y + 11, head, 15, room - 58, INK, 600, 4, 1.4)
                if more:
                    d.wrapped(MARGIN + 44, at, more, 14, room - 58, SOFT, 400, 12, 1.5)
                self.spots.append(Spot(MARGIN, y, room, tall, "about", head))
            y += tall + 8
        return y

    def _table(self, d: Draw, part: Table, which: int, y: float, w: float, h: float) -> float:
        room, count = w - 2 * MARGIN, max(1, len(part.columns))
        rows = [[*row, *[""] * (count - len(row))][:count] for row in part.rows]
        if which in self.order:
            by, down = self.order[which]
            figures = [number(row[by]) for row in rows]
            if all(f is not None for f in figures):
                rows = [row for _, row in sorted(zip(figures, rows), key=lambda p: p[0], reverse=down)]  # type: ignore[arg-type, return-value]
            else:
                rows.sort(key=lambda row: row[by].lower(), reverse=down)
        figure = [sum(bool(re.fullmatch(r"[^\d]{0,5}[-−+]?[\d'’.,\s]+[^\d]{0,5}", row[i])) for row in rows if row[i]) > 0.6 * max(1, sum(bool(row[i]) for row in rows)) for i in range(count)]
        want = [min(360.0, max([d.width(part.columns[i], 13, 600) + 18, *(d.width(row[i], 14) for row in rows[:80])]) + 26) for i in range(count)]
        least = [min(wide, 90.0) for wide in want]
        if sum(want) > room:  # the long ones give way
            spare = max(0.0, room - sum(least))
            over = sum(a - b for a, b in zip(want, least)) or 1.0
            want = [b + (a - b) * spare / over for a, b in zip(want, least)]
        elif sum(want) < room:
            grow = [i for i in range(count) if not figure[i]] or list(range(count))
            want = [a + (min(room, sum(want) * 1.35) - sum(want)) / len(grow) if i in grow else a for i, a in enumerate(want)]
        whole = sum(want)
        x = MARGIN
        for i, name in enumerate(part.columns):
            sign = "" if self.order.get(which, (-1, False))[0] != i else " ↓" if self.order[which][1] else " ↑"
            text = d.cut(name, 13, want[i] - 34, 600) + sign
            d.text(x + want[i] - 13 if figure[i] else x + 13, y + 15, text, 13, INK if self._is("sort", (which, i)) else SOFT, 600, "r" if figure[i] else "l")
            self.spots.append(Spot(x, y, want[i], 30, "sort", (which, i)))
            x += want[i]
        y += 32
        d.line([(MARGIN, y), (MARGIN + whole, y)], LINE, 1.4)
        for row in rows:
            cells = [lines_of(d, cell, 14, want[i] - 26, 400, 4) for i, cell in enumerate(row)]
            tall = 16 + 20 * max(len(c) for c in cells)
            if y + tall > 0 and y < h:
                name = row[0] or " ".join(row)[:60]
                if self.chosen == name or self._is("about", name):
                    d.box(MARGIN, y + 1, whole, tall - 2, 6, ACCENT_DIM if self.chosen == name else CARD)
                x = MARGIN
                for i, lines in enumerate(cells):
                    for n, line in enumerate(lines):
                        d.text(x + want[i] - 13 if figure[i] else x + 13, y + 18 + n * 20, line, 14, INK if i == 0 or figure[i] else "#cfd0d4", 600 if i == 0 else 400, "r" if figure[i] else "l")
                    x += want[i]
                self.spots.append(Spot(MARGIN, y, whole, tall, "about", name))
                d.line([(MARGIN, y + tall), (MARGIN + whole, y + tall)], "#26282d")
            y += tall
        return y + 4

    # --- Charts ----------------------------------------------------------------------------------
    @staticmethod
    def _legend(d: Draw, names: Sequence[str], y: float) -> float:
        if len(names) < 2:
            return y
        x = MARGIN
        for i, name in enumerate(names):
            d.box(x, y + 5, 12, 12, 3, SERIES[i])
            d.text(x + 19, y + 11, name, 13, SOFT)
            x += d.width(name, 13) + 42
        return y + 30

    def _bars(self, d: Draw, part: Chart, y: float, w: float) -> float:
        y = self._legend(d, [name for name, _ in part.series], y)
        wide = min(260.0, max(d.width(label, 14) for label in part.labels) + 4)
        every = [v for _, values in part.series for v in values]
        low, high = min(0.0, *every), max(0.0, *every)
        left, room = MARGIN + wide + 14, w - 2 * MARGIN - wide - 14 - 80
        if low < 0:
            left, room = left + 60, room - 60
        unit = room / max(high - low, 1e-9)
        zero, thick = left - low * unit, 20.0 if len(part.series) == 1 else 13.0
        for n, label in enumerate(part.labels):
            tall = len(part.series) * (thick + 2) + 14
            lit = self._is("about", label)
            if lit or self.chosen == label:
                d.box(MARGIN - 8, y, w - 2 * MARGIN + 16, tall, 8, ACCENT_DIM if self.chosen == label else CARD)
            d.text(MARGIN + wide, y + tall / 2, d.cut(label, 14, wide), 14, INK, anchor="r")
            for s, (_, values) in enumerate(part.series):
                size, top = abs(values[n]) * unit, y + 7 + s * (thick + 2)
                x = zero if values[n] >= 0 else zero - size
                d.box(x, top, max(size, 1.5), thick, 4, SERIES[s])
                if size > 8:  # round at its end only, straight where it begins
                    d.box(x if values[n] >= 0 else x + size - 5, top, 5, thick, 0, SERIES[s])
                d.text(x + size + 8 if values[n] >= 0 else x - 8, top + thick / 2, short(values[n]), 13, INK if len(part.series) == 1 else SOFT, anchor="l" if values[n] >= 0 else "r")
            self.spots.append(Spot(MARGIN, y, w - 2 * MARGIN, tall, "about", label))
            y += tall
        if part.series[0][0] and len(part.series) == 1:
            d.text(left, y + 12, part.series[0][0], 12, FAINT)
            y += 24
        return y

    def _lines(self, d: Draw, part: Chart, y: float, w: float) -> float:
        y = self._legend(d, [name for name, _ in part.series], y) + 8
        every = [v for _, values in part.series for v in values]
        low, high, tall = min(0.0, *every), max(every), 270.0
        ticks = steps_to(max(high, 1e-9)) if low >= 0 else [low + (high - low) * i / 4 for i in range(5)]
        bottom, top = ticks[0], ticks[-1]
        left = MARGIN + max(d.width(short(t), 12) for t in ticks) + 12
        room, count = w - MARGIN - 64 - left, len(part.labels)

        def point(i: int, value: float) -> tuple[float, float]:
            return left + room * (i / max(1, count - 1) if count > 1 else 0.5), y + tall - tall * (value - bottom) / max(top - bottom, 1e-9)
        for tick in ticks:
            at = point(0, tick)[1]
            d.line([(left, at), (left + room, at)], "#26282d" if tick != 0 else LINE)
            d.text(left - 10, at, short(tick), 12, FAINT, anchor="r")
        every_ = max(1, math.ceil(max(d.width(label, 12) + 18 for label in part.labels) * count / max(room, 1)))
        for i, label in enumerate(part.labels):
            if i % every_ == 0:
                d.text(point(i, bottom)[0], y + tall + 18, label, 12, FAINT, anchor="m")
        lit = next((i for i in range(count) if self._is("moment", i)), None)
        if lit is not None:
            d.line([(point(lit, bottom)[0], y), (point(lit, bottom)[0], y + tall)], FAINT)
        for s, (_, values) in enumerate(part.series):
            spots = [point(i, v) for i, v in enumerate(values)]
            if len(spots) > 1:
                d.line(spots, SERIES[s], 2)
            for i in {len(spots) - 1, *([lit] if lit is not None else []), *(range(count) if count <= 12 else ())}:
                d.dot(*spots[i], 6, BACK)
                d.dot(*spots[i], 4, SERIES[s])
            if len(part.series) == 1 or all(abs(values[-1] - other[-1]) * tall / max(top - bottom, 1e-9) > 16 for _, other in part.series if other is not values):
                d.text(spots[-1][0] + 12, spots[-1][1], short(values[-1]), 13, INK)
        if lit is not None:
            lines = [part.labels[lit], *(f"{name + ': ' if name and len(part.series) > 1 else ''}{short(values[lit])}" for name, values in part.series)]
            wide = max(d.width(line, 13, 600) for line in lines) + 26
            x = min(point(lit, bottom)[0] + 12, left + room - wide)
            d.box(x, y + 6, wide, 20 * len(lines) + 14, 8, RAISED, LINE)
            for n, line in enumerate(lines):
                d.text(x + 13, y + 23 + 20 * n, line, 13, SOFT if n == 0 else INK, 400 if n == 0 else 600)
        step = room / max(1, count - 1) if count > 1 else room
        for i in range(count):
            self.spots.append(Spot(point(i, bottom)[0] - step / 2, y, step, tall + 28, "moment", i))
        return y + tall + 34

    def _shares(self, d: Draw, part: Chart, y: float, w: float) -> float:
        pairs = sorted(zip(part.labels, part.series[0][1] if part.series else []), key=lambda p: -p[1])
        if len(pairs) > 8:  # more colours could not be told apart
            pairs = [*pairs[:7], ("Other", sum(v for _, v in pairs[7:]))]
        whole, room, x = sum(v for _, v in pairs) or 1.0, w - 2 * MARGIN, MARGIN
        for i, (label, value) in enumerate(pairs):
            size = room * value / whole
            d.box(x, y, max(1.0, size - 2), 28, 4, SERIES[i])
            share = f"{100 * value / whole:.0f} %"
            if size > d.width(share, 13, 600) + 18:
                d.text(x + 8, y + 14, share, 13, "#ffffff" if i in (0, 5) else "#101010", 600)
            self.spots.append(Spot(x, y, size, 28, "about", label))
            x += size
        y += 44
        for i, (label, value) in enumerate(pairs):
            if self._is("about", label) or self.chosen == label:
                d.box(MARGIN - 8, y, min(room, 560) + 16, 30, 8, ACCENT_DIM if self.chosen == label else CARD)
            d.box(MARGIN, y + 9, 12, 12, 3, SERIES[i])
            d.text(MARGIN + 22, y + 15, d.cut(label, 14, 330), 14)
            d.text(MARGIN + 450, y + 15, short(value), 14, INK, 600, "r")
            d.text(MARGIN + min(room, 560) - 8, y + 15, f"{100 * value / whole:.1f} %", 14, SOFT, anchor="r")
            self.spots.append(Spot(MARGIN, y, min(room, 560), 30, "about", label))
            y += 30
        return y

    # --- How things hang together --------------------------------------------------------------
    def _graph(self, d: Draw, part: Graph, y: float, w: float) -> float:
        names = list(dict.fromkeys(name for a, b, _ in part.links for name in (a, b)))
        level = layers(names, [(a, b) for a, b, _ in part.links])
        rows: list[list[str]] = [[] for _ in range(max(level.values()) + 1)]
        for name in names:
            rows[level[name]].append(name)
        # A line that passes a row gets a place of its own there, so that it never runs behind a box.
        ways: list[list[str]] = []
        for i, (a, b, _) in enumerate(part.links):
            between = [f"\0{i}.{row}" for row in range(level[a] + 1, level[b])]
            for row, stop in zip(range(level[a] + 1, level[b]), between):
                rows[row].append(stop)
            ways.append([a, *between, b])
        above: dict[str, list[str]] = {}
        below: dict[str, list[str]] = {}
        for way in ways:
            for a, b in zip(way, way[1:]):
                if level.get(a, -1) < level.get(b, 10**6) or a[0] == "\0":
                    above.setdefault(b, []).append(a)
                    below.setdefault(a, []).append(b)
        spot = {name: (i + 0.5) / len(row) for row in rows for i, name in enumerate(row)}
        for turn in range(6):  # close to what they belong to, so that few lines cross
            near = below if turn % 2 else above
            for row in reversed(rows) if turn % 2 else rows:
                row.sort(key=lambda name: sum(spot[o] for o in near[name]) / len(near[name]) if name in near else spot[name])
                spot.update({name: (i + 0.5) / len(row) for i, name in enumerate(row)})
        back = any(level[b] <= level[a] for a, b, _ in part.links)
        room, size, gap = w - 2 * MARGIN - (110 if back else 0), 190.0, 18.0
        boxes: dict[str, tuple[float, float, float, float]] = {}
        for row in rows:
            real = sum(name[0] != "\0" for name in row)
            wide = max(70.0, min(size, (room - gap * (len(row) - 1) - 20 * (len(row) - real)) / max(1, real)))
            texts = {name: lines_of(d, name, 14, wide - 24, 600, 4) for name in row if name[0] != "\0"}
            tall = 22 + 20 * max([1, *(len(t) for t in texts.values())])
            x = MARGIN + max(0.0, room - (wide * real + 20 * (len(row) - real) + gap * (len(row) - 1))) / 2
            for name in row:
                own = wide if name in texts else 20.0
                boxes[name] = x, y, own, tall
                x += own + gap
            y += tall + 62
        labels = []
        leaves, comes = [a for a, _, _ in part.links], [b for _, b, _ in part.links]
        outer = max(x + wide for x, _, wide, _ in boxes.values()) + 26
        for (a, b, what), way in zip(part.links, ways):
            lit = self.chosen in (a, b) or self._is("about", a) or self._is("about", b)
            colour, thick = (ACCENT, 1.8) if lit else ("#585b63", 1.3)
            ax, ay, aw, ah = boxes[a]
            bx, by, bw, bh = boxes[b]
            if by > ay:
                at = ax + aw / 2, ay + ah
                for n, name in enumerate(way[1:], 1):
                    x, top, wide, tall = boxes[name]
                    to = x + wide / 2, top - (6 if n == len(way) - 1 else 0)
                    d.curve(at, to, colour, thick, upright=True)
                    if n == 1 and what:
                        share = 0.8 if leaves.count(a) > 1 else 0.2 if comes.count(b) > 1 else 0.5  # where its line is alone
                        labels.append((at[0] + (to[0] - at[0]) * share, (at[1] + to[1]) / 2, what))
                    at = to[0], top + tall
                    if n < len(way) - 1:
                        d.line([to, at], colour, thick)
                d.tip(bx + bw / 2, by, colour)
            else:  # back to something above, around the outside
                start, end, r = (ax + aw, ay + ah / 2), (bx + bw, by + bh / 2), 12.0
                d.line([start, (outer - r, start[1])], colour, thick)
                d.corner((outer - r, start[1]), (outer, start[1]), (outer, start[1] - r), colour, thick)
                d.line([(outer, start[1] - r), (outer, end[1] + r)], colour, thick)
                d.corner((outer, end[1] + r), (outer, end[1]), (outer - r, end[1]), colour, thick)
                d.line([(outer - r, end[1]), (end[0] + 6, end[1])], colour, thick)
                d.dot(end[0] + 4, end[1], 3.5, colour)
                if what:
                    labels.append((outer, (start[1] + end[1]) / 2, what))
                outer += 16
        for name, (x, top, wide, tall) in boxes.items():
            if name[0] == "\0":
                continue
            lit = self.chosen == name or self._is("about", name)
            d.box(x, top, wide, tall, 11, ACCENT_DIM if self.chosen == name else RAISED if lit else CARD, ACCENT if lit else LINE, 1.2)
            lines = lines_of(d, name, 14, wide - 24, 600, 4)
            for n, line in enumerate(lines):
                d.text(x + wide / 2, top + tall / 2 + (n - (len(lines) - 1) / 2) * 20, line, 14, INK, 600, "m")
            self.spots.append(Spot(x, top, wide, tall, "about", name))
        taken: list[tuple[float, float, float]] = []
        for x, mid, what in labels:
            lines = lines_of(d, what, 12, 150, 400, 2)
            half, high = max(d.width(line, 12) for line in lines) / 2 + 6, 8.0 * len(lines)
            x = max(half + 6, min(x, w - half - 6))
            for shift in (0, -17, 17):  # beside another one, a little higher or lower
                if not any(abs(mid + shift - o) < 17 and abs(x - u) < half + v for u, o, v in taken):
                    mid += shift
                    break
            taken.append((x, mid, half))
            d.box(x - half, mid - high - 1, 2 * half, 2 * high + 2, 6, BACK)
            for n, line in enumerate(lines):
                d.text(x, mid + (n - (len(lines) - 1) / 2) * 15, line, 12, SOFT, anchor="m")
        return y - 50

    # --- A structure of folders ----------------------------------------------------------------
    def _tree(self, d: Draw, part: Tree, y: float, w: float) -> float:
        d.icon(MARGIN + 8, y + 9, _FOLDER, 15, ACCENT)
        d.text(MARGIN + 24, y + 9, "new folder", 13, SOFT)
        d.icon(MARGIN + 124, y + 9, _FOLDER, 15, FAINT)
        d.text(MARGIN + 140, y + 9, "is there already", 13, SOFT)
        if part.edit is not None and w > 560:
            d.text(w - MARGIN, y + 9, d.cut("Drag files and folders. Double-click for another name.", 13, w - MARGIN - 290), 13, FAINT, anchor="r")
        y += 34
        by_path = {b.path: b for b in part.branches}
        kids: dict[str, list[str]] = {"": []}
        for path in by_path:
            above = path.rsplit("/", 1)[0] if "/" in path else ""
            kids.setdefault(above if above in by_path else "", []).append(path)
        total = {path: sum(len(b.items) for p, b in by_path.items() if p == path or p.startswith(f"{path}/")) for path in by_path}
        most, deep = max([1, *total.values()]), 1 + max([0, *(p.count("/") for p in by_path)])
        step = (w - 2 * MARGIN) / (deep + 0.62)
        root_wide, wide, gap = step * 0.62 - 34, step - 34, 34.0
        at: dict[str, float] = {}

        def put(path: str, top: float) -> float:
            below = kids.get(path, [])
            if not below:
                at[path] = top + ROW / 2
                return top + ROW
            first = top
            for kid in below:
                top = put(kid, top)
            at[path] = (at[below[0]] + at[below[-1]]) / 2 if below else first + ROW / 2
            return top
        end = put("", y)
        at[""] = max(min(max(self.body[3] / 2, y + 20), end - 26), y + 20)  # where it all begins stays in sight

        def column(path: str) -> float:
            return MARGIN if not path else MARGIN + root_wide + gap + path.count("/") * (wide + gap)
        for path in ["", *by_path]:
            size = wide if path else root_wide
            for kid in kids.get(path, []):
                near = self.chosen == kid or str(self.chosen).startswith(f"{kid}/")
                d.curve((column(path) + size, at[path]), (column(kid), at[kid]), ACCENT if near else LINE, 1.8 if near else 1.3)
        root = self.into == ""
        d.box(MARGIN, at[""] - 20, root_wide, 40, 11, ACCENT_DIM if root else RAISED, ACCENT if root else LINE)
        d.text(MARGIN + 14, at[""], d.cut(part.root, 14, root_wide - 24, 600), 14, INK, 600)
        self.spots.append(Spot(MARGIN, at[""] - 20, root_wide, 40, "branch", ""))
        for path, branch in by_path.items():
            x, top = column(path), at[path] - 19
            chosen, held = self.chosen == path, self.into == path
            d.box(x, top, wide, 38, 10, ACCENT_DIM if chosen or held else RAISED if self._is("branch", path) else CARD, ACCENT if chosen or held else None, 1.2)
            count = str(total[path])
            room = wide - 34 - d.width(count, 13) - 26
            d.icon(x + 19, top + 17, _FOLDER, 15, ACCENT if branch.new else FAINT)
            d.text(x + 34, top + 17, d.cut(path.rsplit("/", 1)[-1], 14, room, 600), 14, INK, 600)
            d.text(x + wide - 13, top + 17, count, 13, SOFT, anchor="r")
            d.box(x + 12, top + 31, max(2.0, (wide - 24) * total[path] / most), 2.5, 1.2, "#519ced" if branch.new else FAINT)
            self.spots.append(Spot(x, top, wide, 38, "branch", path))
        return end

    def _side(self, tree: Tree, w: float, h: float, left: float, top: float) -> Image.Image:
        """What is in the chosen folder, and why it is there."""
        d = Draw(w, h, self.scale, CARD)
        branch: Branch | None = next((b for b in tree.branches if b.path == self.chosen), None)
        if branch is None:
            d.wrapped(20, 20, "Click a folder to see what goes into it.", 14, w - 40, SOFT)
            return d.done()
        y = 18.0 - self.side_scrolled
        y = d.wrapped(20, y, branch.path.replace("/", " / "), 16, w - 40, INK, 600, 3)
        if branch.note:
            y = d.wrapped(20, y + 4, branch.note, 13, w - 40, SOFT, most=6, gap=1.5)
        y += 14
        d.text(20, y + 6, f"{len(branch.items)} file{'s' if len(branch.items) != 1 else ''} in this folder itself", 12, FAINT, 600)
        y += 24
        for name in branch.items:
            if y > -30 and y < h:
                if self._is("item", name):
                    d.box(10, y, w - 24, 28, 7, RAISED)
                d.icon(28, y + 14, _FILE, 13, FAINT)
                d.text(42, y + 14, d.cut(name, 13, w - 66), 13, "#dcdde0")
                seen = max(y, 0.0)
                self.spots.append(Spot(left + 10, top + seen, w - 24, min(y + 28, h) - seen, "item", name))
            y += 28
        self.side_tall = y + self.side_scrolled + 12
        self._bar(d, w, h, self.side_scrolled, self.side_tall)
        return d.done()


def layers(names: Sequence[str], links: Sequence[tuple[str, str]]) -> dict[str, int]:
    """In which row each thing stands, so that connections lead down. A circle is cut open where it closes."""
    forward: dict[str, list[str]] = {name: [] for name in names}
    state: dict[str, int] = {}
    kept: list[tuple[str, str]] = []
    for a, b in links:
        forward[a].append(b)

    def visit(name: str) -> None:
        state[name] = 1
        for other in forward[name]:
            if state.get(other) == 1:
                continue
            kept.append((name, other))
            if other not in state:
                visit(other)
        state[name] = 2
    for name in names:  # in the order they were told, so a circle begins where the story begins
        if name not in state:
            visit(name)
    level = dict.fromkeys(names, 0)
    for _ in names:
        moved = False
        for a, b in kept:
            if level[b] < level[a] + 1:
                level[b], moved = level[a] + 1, True
        if not moved:
            break
    return level
