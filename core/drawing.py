"""Turns "draw a tree" into exact strokes: the model places shapes, code draws them.

A small model is poor at tracing outlines with the mouse but fair at saying which
simple shapes make up a picture and where they go.
"""

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from core.privacy_guard import Rect
from core.screen_som import Control

Coordinate = Annotated[int, Field(ge=0, le=1000)]
Point = tuple[int, int]


class Shape(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=40)
    colour: Literal["black", "grey", "red", "orange", "yellow", "green", "blue", "purple",
                    "brown", "pink"]
    shape: Literal["triangle", "rectangle", "ellipse", "star", "line", "curve"]
    left: Coordinate
    top: Coordinate
    right: Coordinate
    bottom: Coordinate
    points: list[Annotated[list[Coordinate], Field(min_length=2, max_length=2)]] = Field(
        default_factory=list, max_length=12)


class Drawing(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shapes: list[Shape] = Field(min_length=1, max_length=40)


DRAWING_PROMPT = """Plan a simple, recognisable picture built from basic shapes.
The canvas goes from 0 to 1000. left < right. top < bottom: small top values are HIGH in the
picture, large ones are LOW. Each shape fills its box from left, top to right, bottom.
A triangle points up. A line runs from the left, top corner to the right, bottom corner.

First think about what the thing looks like from the side and which parts are above, below, inside
or beside each other. Parts that belong together must touch or overlap. Centre the picture on 500
and let it fill the height from about 80 to 920. Order: big parts first, details last.

Example, a house with a sun:
wall rectangle 250,450,750,900; roof triangle 200,150,800,450; door rectangle 440,650,560,900;
left window rectangle 310,530,400,620; right window rectangle 600,530,690,620;
sun ellipse 820,60,940,180.
Example, a snowman:
lower ball ellipse 320,560,680,920; middle ball ellipse 370,300,630,560; head ellipse
410,120,590,300; hat rectangle 430,40,570,130; left eye ellipse 455,180,475,200; right eye ellipse
525,180,545,200; nose triangle 485,215,515,245; left arm line 220,330,375,430;
right arm line 625,430,780,480.
Example, a flower:
stem line 500,450,500,920; left leaf ellipse 380,680,500,740; upper petal ellipse 440,100,560,260;
lower petal ellipse 440,340,560,500; left petal ellipse 320,240,480,360; right petal ellipse
520,240,680,360; centre ellipse 440,240,560,360.
For everything that is not geometric, such as faces, hair, hands, clothes, animals or hills, use curve
with 4 to 12 points [x, y] in order; a smooth line runs through them. Its box is then ignored.
Use as many parts as the subject needs to be recognised at once, up to 40, with its typical details.
A pine tree is a trunk under three triangles, one above the other, each lower one wider."""

_DRAW = re.compile(r"(?i)\b(?:draw|sketch|doodle)\b\s*(?:me\s+|us\s+)?(?P<what>(?:an?|the|some|my|two|three|four|five|\d+)\s[^.;]{2,120})")


def wanted_picture(goal: str) -> str | None:
    """What to draw, or None if the goal is not about drawing a picture."""
    match = _DRAW.search(goal)
    if match is None:
        return None
    what = re.split(r"(?i)\s+(?:in|with|using|on)\s+(?:ms\s+|microsoft\s+)?paint\b",
                    match["what"])[0]
    what = re.split(r"(?i)[,\s]+(?:and\s+)?(?:then\s+)?(?:save|send|print|close|export)\b", what)[0]
    return what.strip() or None


def smooth(points: Sequence[Point], parts: int = 6) -> list[Point]:
    """A curve through all points (Catmull-Rom), as short straight pieces."""
    path = [points[0], *points, points[-1]]
    result: list[Point] = [points[0]]
    for a, b, c, d in zip(path, path[1:], path[2:], path[3:]):
        for part in range(1, parts + 1):
            t = part / parts
            result.append((min(max(round(_between(a[0], b[0], c[0], d[0], t)), 0), 1000),
                           min(max(round(_between(a[1], b[1], c[1], d[1], t)), 0), 1000)))
    return result


def _between(a: float, b: float, c: float, d: float, t: float) -> float:
    return 0.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - d) * t ** 2
                  + (3 * b - a - 3 * c + d) * t ** 3)


def outline(shape: Shape) -> list[Point]:
    """The points of one continuous stroke in canvas units."""
    left, right = sorted((shape.left, shape.right))
    top, bottom = sorted((shape.top, shape.bottom))
    x, y = (left + right) / 2, (top + bottom) / 2
    if shape.shape == "curve" and len(shape.points) >= 2:
        return smooth([(x, y) for x, y in shape.points])
    if shape.shape in ("line", "curve"):
        return [(shape.left, shape.top), (shape.right, shape.bottom)]
    if shape.shape == "triangle":
        return [(round(x), top), (right, bottom), (left, bottom), (round(x), top)]
    if shape.shape == "rectangle":
        return [(left, top), (right, top), (right, bottom), (left, bottom), (left, top)]
    count = 10 if shape.shape == "star" else 28
    points: list[Point] = []
    for index in range(count + 1):
        angle = 2 * math.pi * (index % count) / count - math.pi / 2
        reach = 0.45 if shape.shape == "star" and index % 2 else 1.0
        points.append((round(x + (right - left) / 2 * reach * math.cos(angle)),
                       round(y + (bottom - top) / 2 * reach * math.sin(angle))))
    return points


# Paint names its colours differently from people; the first one on screen is used.
_SWATCHES: dict[str, tuple[str, ...]] = {
    "grey": ("grey", "gray", "grey 50%"), "blue": ("blue", "indigo", "turquoise"),
    "pink": ("pink", "rose"), "brown": ("brown", "dark red"),
}


@dataclass(frozen=True)
class Stroke:
    name: str
    swatch: Point | None  # where to click for the colour, or None to keep the current one
    points: list[Point]  # native pixels


def plan_strokes(drawing: Drawing, canvas: Rect, controls: Sequence[Control]) -> list[Stroke]:
    """Fit the picture into the visible canvas and find its colours on screen."""
    swatches = {c.label.lower(): ((c.rect[0] + c.rect[2]) // 2, (c.rect[1] + c.rect[3]) // 2)
                for c in reversed(controls) if c.role == "ListItem"}
    left, top, right, bottom = canvas
    size = min(right - left, bottom - top) * 0.94
    x0, y0 = (left + right - size) / 2, (top + bottom - size) / 2
    return [Stroke(
        shape.name,
        next((swatches[name] for name in _SWATCHES.get(shape.colour, (shape.colour,))
              if name in swatches), None),
        [(round(x0 + x * size / 1000), round(y0 + y * size / 1000)) for x, y in outline(shape)],
    ) for shape in drawing.shapes]


def more_than_drawing(goal: str) -> bool:
    """Whether something is left to do after the picture, such as saving it."""
    return re.search(r"(?i)\b(?:save|send|print|export|copy|share|write|type|name|fill|then)\b",
                     goal) is not None
