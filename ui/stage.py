"""What the island looks like at any moment. Pure drawing, so it can be tested off screen."""

import math
from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np
from PIL import Image

from ui import paint
from ui.being import PREVIEW, Being, Mood, mood_for
from ui.motion import Spring, ease
from ui.paint import Colour, Pixels, rgb

PAD = 30  # room for the shadow around the island, before scaling
BARS = 7
_WHITE: Colour = (1.0, 1.0, 1.0)
_MIC, _KEYBOARD, _PLUS, _CROSS = "\ue720", "\ue765", "\ue710", "\ue711"
_PAPER, _FOLDER, _LINK = "\ue8a5", "\ue8b7", "\ue71b"
CHIPS = 34  # height of the row that shows what the user gave

Given = Sequence[tuple[str, str, "Image.Image | None"]]  # name, kind (file, folder, link), little picture

PALETTES: dict[str, tuple[Colour, Colour, Colour]] = {
    "calm": (rgb(94, 92, 230), rgb(100, 210, 255), rgb(191, 90, 242)),
    "listen": (rgb(10, 132, 255), rgb(120, 220, 255), rgb(94, 92, 230)),
    "think": (rgb(191, 90, 242), rgb(255, 100, 150), rgb(94, 92, 230)),
    "work": (rgb(0, 122, 255), rgb(90, 230, 200), rgb(100, 210, 255)),
    "ask": (rgb(255, 159, 10), rgb(255, 214, 90), rgb(255, 95, 70)),
    "good": (rgb(40, 200, 80), rgb(110, 230, 150), rgb(48, 209, 120)),
    "bad": (rgb(255, 69, 58), rgb(255, 140, 80), rgb(255, 55, 95)),
}


@dataclass(frozen=True)
class Button:
    name: str
    x: float
    y: float
    w: float
    h: float


@dataclass
class Scene:
    """One look of the island. Sizes are before scaling."""

    key: tuple[object, ...]
    w: float
    h: float
    sheet: Pixels
    orb: tuple[float, float, float]  # centre x, centre y, size
    palette: str = "calm"
    energy: float = 0.0
    wave: tuple[float, float] | None = None  # right end, middle
    mood: Mood = ("calm", "still")  # how the one in the island looks; the model may choose another
    body: bool = False  # whether there is room for more than the face
    speaks: bool = False  # the mouth moves while the voice is heard
    floor: float | None = None  # where the figure has to end, otherwise at the lower edge
    buttons: list[Button] = field(default_factory=list)
    caret: tuple[float, float] | None = None
    alive: bool = True  # keeps moving even when nothing changes


def _names(given: Given) -> tuple[str, ...]:
    return tuple(name for name, _, _ in given)


def _even(width: float) -> float:
    return 2 * math.ceil(width / 2)  # so that the centre falls between two pixels


# --- Scenes -----------------------------------------------------------------
class SceneMaker:
    """Lays out each look. All numbers sit on a 2-pixel grid, like the shapes around them."""

    def __init__(self, scale: float) -> None:
        self.scale = scale

    def _sheet(self, w: float, h: float) -> paint.Sheet:
        return paint.Sheet(math.ceil(w * self.scale), math.ceil(h * self.scale))

    def _font(self, size: float, weight: int = 400) -> object:
        return paint.font(size * self.scale, weight)

    def idle(self, hovered: bool) -> Scene:
        s = self.scale
        if not hovered:
            return Scene(("idle",), 76, 32, self._idle_icon(), (20, 16, 23), alive=False)
        w, h = 206, 40
        sheet = self._sheet(w, h)
        sheet.text(42 * s, 20 * s, "Talk to Douglas", self._font(13.5, 600))
        sheet.icon(184 * s, 20 * s, _KEYBOARD, 14 * s, 0.62)
        return Scene(("idle", "hover"), w, h, sheet.pixels, (22, 20, 28), energy=0.35,
                     buttons=[Button("type", 168, 5, 32, 30)])

    def _idle_icon(self) -> Pixels:
        sheet = self._sheet(76, 32)
        sheet.icon(55 * self.scale, 16 * self.scale, _MIC, 12.5 * self.scale, 0.6)
        return sheet.pixels

    def loading(self, text: str) -> Scene:
        s, face = self.scale, self._font(13.5, 600)
        w = _even(42 + paint.text_width(text, face) / s + 20)
        sheet = self._sheet(w, 40)
        sheet.text(42 * s, 20 * s, text, face, opacity=0.92)
        return Scene(("loading", text), w, 40, sheet.pixels, (22, 20, 28), "calm", 0.8, mood=("calm", "work"))

    def listening(self, heard: str, can_type: bool = True) -> Scene:
        s = self.scale
        w, h = (420, 60) if heard else (264, 44)
        sheet = self._sheet(w, h)
        if heard:
            sheet.text(56 * s, 20.5 * s, "Heard", self._font(11.5, 500), opacity=0.55)
            sheet.text(56 * s, 39.5 * s, paint.shorten(heard, self._font(14, 600), 268 * s),
                       self._font(14, 600))
            return Scene(("listen", heard), w, h, sheet.pixels, (29, 23, 31), "listen", 0.6,
                         wave=(w - 22, h / 2), mood=("attentive", "listen"), body=True)
        sheet.text(46 * s, 22 * s, "Listening", self._font(14, 600))
        if can_type:
            sheet.icon(w * s - 24 * s, 22 * s, _KEYBOARD, 14 * s, 0.62)
        return Scene(("listen", ""), w, h, sheet.pixels, (24, 22, 31), "listen", 0.7,
                     wave=(w - 50, h / 2), mood=("attentive", "listen"),
                     buttons=[Button("type", w - 41, 6, 34, 32)] if can_type else [])

    def working(self, title: str, text: str, thinking: bool) -> Scene:
        s, w = self.scale, 440
        face = self._font(13.5, 500)
        lines = paint.wrap(text, face, (w - 56 - 60) * s, 2)
        h = 60 if len(lines) < 2 else 76
        sheet = self._sheet(w, h)
        sheet.text(56 * s, 20 * s, title, self._font(11.5, 500), opacity=0.55)
        for i, line in enumerate(lines):
            sheet.text(56 * s, (39 + 17.5 * i) * s, line, face)
        stop = Button("stop", w - 46, h / 2 - 16, 32, 32)
        paint.fill(sheet.pixels, stop.x * s, stop.y * s, 32 * s, 32 * s, 16 * s, _WHITE, 0.14)
        paint.fill(sheet.pixels, (stop.x + 11) * s, (stop.y + 11) * s, 10 * s, 10 * s, 2.6 * s,
                   _WHITE, 0.95)
        return Scene(("work", title, text), w, h, sheet.pixels, (29, 23, 31),
                     "think" if thinking else "work", 0.9 if thinking else 0.5, buttons=[stop],
                     mood=("thinking", "think") if thinking else mood_for(text), body=True)

    def paused(self, text: str) -> Scene:
        """Everything stands still, and it is clear how it goes on."""
        s, w, h = self.scale, 360, 60
        face = self._font(13.5, 500)
        sheet = self._sheet(w, h)
        sheet.text(56 * s, 20 * s, "Paused", self._font(11.5, 500), opacity=0.55)
        sheet.text(56 * s, 39 * s, paint.shorten(text, face, (w - 56 - 60) * s), face)
        stop = Button("stop", w - 46, h / 2 - 16, 32, 32)
        paint.fill(sheet.pixels, stop.x * s, stop.y * s, 32 * s, 32 * s, 16 * s, _WHITE, 0.14)
        paint.fill(sheet.pixels, (stop.x + 11) * s, (stop.y + 11) * s, 10 * s, 10 * s, 2.6 * s,
                   _WHITE, 0.95)
        return Scene(("paused", text), w, h, sheet.pixels, (29, 23, 31), "ask", 0.05,
                     buttons=[stop], mood=("resting", "still"), body=True)

    def _field(self, sheet: paint.Sheet, w: float, top: float, typed: str | None, hint: str, ready: bool = False
               ) -> tuple[list[Button], tuple[float, float] | None]:
        """Where the user writes, always in sight. Not typing yet: a click anywhere on it starts it."""
        s, face, middle = self.scale, self._font(13.5, 500), top + 17
        box = Button("type", 48, top, w - 62, 34)
        paint.fill(sheet.pixels, box.x * s, box.y * s, box.w * s, box.h * s, 17 * s, _WHITE, 0.10 if typed is None else 0.17)
        more = Button("add", 51, top + 3, 28, 28)
        sheet.icon((more.x + 14) * s, middle * s, _PLUS, 12.5 * s, 0.75)
        shown = paint.shorten(typed or "", face, (box.w - 86) * s, from_end=True)
        sheet.text(84 * s, middle * s, shown or paint.shorten(hint, face, (box.w - 76) * s), face, opacity=1.0 if shown else 0.5)
        if typed is None:
            sheet.icon((w - 34) * s, middle * s, _KEYBOARD, 14 * s, 0.62)
            return [more, box], None
        go = Button("submit", w - 44, top + 4, 26, 26)
        self._arrow(sheet, go, bool(typed) or ready)
        return [go, more, box], (84 + (paint.text_width(shown, face) / s if shown else 0) + 1.5, middle)

    def _chips(self, sheet: paint.Sheet, w: float, top: float, given: Given) -> list[Button]:
        """What the user gave, each with its little picture and a cross to put it away again."""
        s, face, small = self.scale, self._font(12, 500), 3
        rest = len(given) - small
        room = (w - 62 - (40 if rest > 0 else 0) - 6 * (min(len(given), small) - 1)) / min(max(len(given), 1), small)
        x, middle, crosses = 48.0, top + 13, []
        for number, (name, kind, picture) in enumerate(given[:small]):
            text = paint.shorten(name, face, (room - 58) * s)
            wide = 2 * math.ceil((58 + paint.text_width(text, face) / s) / 2)
            paint.fill(sheet.pixels, x * s, top * s, wide * s, 26 * s, 8 * s, _WHITE, 0.13)
            if picture is not None:
                side = max(round(20 * s), 1)
                tile = np.asarray(picture.convert("RGBA").resize((side, side), Image.Resampling.LANCZOS), np.float32) / 255
                paint.blit(sheet.pixels, tile * np.array((1, 1, 1, 1), np.float32), round((x + 4) * s), round((top + 3) * s))
            else:
                sheet.icon((x + 14) * s, middle * s, {"folder": _FOLDER, "link": _LINK}.get(kind, _PAPER), 13 * s, 0.8)
            sheet.text((x + 29) * s, middle * s, text, face)
            crosses.append(Button(f"remove:{number}", x + wide - 25, top + 2, 22, 22))
            sheet.icon((x + wide - 14) * s, middle * s, _CROSS, 8.5 * s, 0.6)
            x += wide + 6
        if rest > 0:
            sheet.text((x + 4) * s, middle * s, f"+{rest}", face, opacity=0.7)
        return crosses

    def sharing(self, given: Given, typed: str | None, listening: bool, heard: str = "") -> Scene:
        """Something was given, and now it is time to say what to do with it."""
        s, w, h = self.scale, 460, 38 + CHIPS + 46
        sheet = self._sheet(w, h)
        sheet.text(56 * s, 21 * s, "Got it. What shall I do with it?" if len(given) == 1 else "Got them. What shall I do with them?", self._font(13.5, 600))
        crosses = self._chips(sheet, w, 38, given)
        buttons, caret = self._field(sheet, w, 38 + CHIPS, typed, heard or ("Say it or write it, such as: make one like this" if listening else
                                     "Such as: make one like this"), ready=True)
        return Scene(("share", _names(given), typed, listening, heard), w, h, sheet.pixels, (29, 30, 35), "listen" if listening else "calm", 0.5,
                     wave=(w - 26, 21) if listening else None, buttons=crosses + buttons, caret=caret, mood=("curious", "receive"), body=True)

    def dropping(self, over: bool) -> Scene:
        """Small and clear while something is dragged, so that the icons below stay free."""
        s, w, h = self.scale, 236, 52
        sheet = self._sheet(w, h)
        paint.fill(sheet.pixels, 54 * s, 8 * s, (w - 64) * s, (h - 16) * s, 18 * s, _WHITE, 0.24 if over else 0.10)
        sheet.text((54 + w - 10) / 2 * s, h / 2 * s, "Let go here" if over else "Drop it here", self._font(13.5, 600), anchor="m")
        return Scene(("drop", over), w, h, sheet.pixels, (29, h / 2, 38 if over else 34), "good" if over else "calm", 0.9 if over else 0.4, mood=("warm" if over else "attentive", "receive"))

    def _arrow(self, sheet: paint.Sheet, go: Button, ready: bool) -> None:
        s = self.scale
        paint.fill(sheet.pixels, go.x * s, go.y * s, go.w * s, go.h * s, go.w / 2 * s,
                   rgb(10, 132, 255) if ready else _WHITE, 1.0 if ready else 0.12)
        cx, cy = (go.x + go.w / 2) * s, (go.y + go.h / 2) * s
        for points in ([(cx, cy + 6 * s), (cx, cy - 5.5 * s)],
                       [(cx - 5 * s, cy - 1 * s), (cx, cy - 6 * s), (cx + 5 * s, cy - 1 * s)]):
            paint.stroke(sheet.pixels, points, 2 * s, _WHITE, opacity=1.0 if ready else 0.45)

    def asking(self, question: str, spoken: bool, typed: str | None = None, listening: bool = False, given: Given = ()) -> Scene:
        """The whole question and, below it, a field for the answer. It stays while the user writes."""
        s, w = self.scale, 460
        face = self._font(14, 600)
        lines = paint.wrap(question, face, (w - 56 - 26) * s, 14)
        body = 2 * math.ceil((36 + 18.5 * len(lines)) / 2)
        row, body = body, body + (CHIPS if given and spoken else 0)
        h = body + (46 if spoken else 8)
        sheet = self._sheet(w, h)
        sheet.text(56 * s, 20 * s, "Douglas asks", self._font(11.5, 500), opacity=0.55)
        for i, line in enumerate(lines):
            sheet.text(56 * s, (39 + 18.5 * i) * s, line, face)
        crosses = self._chips(sheet, w, row, given) if given and spoken else []
        buttons, caret = self._field(sheet, w, body, typed, "Write your answer, or just say it" if listening
                                     else "Write your answer", ready=bool(given)) if spoken else ([], None)
        return Scene(("ask", question, typed, _names(given), listening), w, h, sheet.pixels, (29, 30, 35), "ask", 0.6,
                     wave=(w - 26, 20) if listening else None, buttons=crosses + buttons, caret=caret, mood=("curious", "still"), body=True)

    def saying(self, text: str, listening: bool, typed: str | None = None, given: Given = ()) -> Scene:
        """An answer, as tall as it needs to be. Lines with a bullet are results: name, tab, facts."""
        s, w = self.scale, 480
        face, bold, small = self._font(13.5, 500), self._font(13.5, 650), self._font(12, 450)
        width = (w - 56 - 26) * s
        spoken = "\n".join(line for line in text.split("\n") if not line.startswith("•"))
        finds = [line[1:].strip().partition("\t") for line in text.split("\n") if line.startswith("•")][:5 if given else 7]
        lines = paint.wrap(spoken, face, width, 4 if finds else 16 if given else 18)
        rows = [(paint.shorten(name, bold, width - 18 * s), paint.wrap(facts, small, width - 18 * s, 2) if facts else [])
                for name, _, facts in finds]
        body = 38 + 18.5 * len(lines) + (8 if rows else 0) + sum(22 + 16 * len(facts) for _, facts in rows)
        row = 2 * math.ceil((body + 2) / 2)
        body = row + (CHIPS if given else 0)
        h = body + 46
        sheet = self._sheet(w, h)
        sheet.text(56 * s, 21 * s, "Douglas", self._font(11.5, 500), opacity=0.55)
        y = 42.0
        for line in lines:
            sheet.text(56 * s, y * s, line, face)
            y += 18.5
        y += 8 if rows else 0
        for number, (name, facts) in enumerate(rows, 1):
            sheet.text(56 * s, y * s, str(number), small, opacity=0.5)
            sheet.text(74 * s, y * s, name, bold)
            for line in facts:
                y += 16
                sheet.text(74 * s, y * s, line, small, opacity=0.7)
            y += 22
        if not listening:
            sheet.text((w - 20) * s, 21 * s, "Click to talk", self._font(11.5, 500), opacity=0.5, anchor="r")
        crosses = self._chips(sheet, w, row, given) if given else []
        buttons, caret = self._field(sheet, w, body, typed, "Write here, or just answer. I am listening" if listening
                                     else "Write your answer", ready=bool(given))
        return Scene(("say", text, typed, _names(given), listening), w, h, sheet.pixels, (29, 30, 35), "listen" if listening else "calm",
                     0.5, wave=(w - 26, 21) if listening else None, buttons=crosses + buttons, caret=caret, mood=("warm", "speak"), body=True, speaks=True)

    def typing(self, text: str, hint: str) -> Scene:
        s, w = self.scale, 460
        face = self._font(14, 500)
        question = paint.wrap(hint, self._font(12.5, 500), (w - 84) * s, 2) if len(hint) > 40 else []
        top = 18 * len(question) + (8 if question else 0)
        h = 52 + top
        sheet = self._sheet(w, h)
        for i, line in enumerate(question):
            sheet.text(56 * s, (20 + 17 * i) * s, line, self._font(12.5, 500), opacity=0.62)
        middle = top + 26
        shown = paint.shorten(text, face, (w - 56 - 94) * s, from_end=True)
        if text:
            sheet.text(56 * s, middle * s, shown, face)
        else:
            sheet.text(58 * s, middle * s, "Type your answer" if question else hint, face,
                       opacity=0.4)
        go = Button("submit", w - 42, middle - 15, 30, 30)
        self._arrow(sheet, go, bool(text))
        more = Button("add", w - 74, middle - 15, 30, 30)
        sheet.icon((more.x + 15) * s, middle * s, _PLUS, 13 * s, 0.75)
        end = 56 + paint.text_width(shown, face) / s if text else 55
        return Scene(("type", text, hint), w, h, sheet.pixels, (30, h / 2, 33), "calm", 0.3,
                     buttons=[go, more], caret=(end + 1.5, middle), mood=("attentive", "still"))

    def confirming(self, text: str, voice_phrase: str | None) -> Scene:
        s, w = self.scale, 440
        face = self._font(13, 400)
        lines = paint.wrap(text, face, (w - 56 - 26) * s, 13)
        body = 48 + 18 * len(lines)
        h = body + 62
        sheet = self._sheet(w, h)
        sheet.text(56 * s, 28 * s, "Allow this?", self._font(15.5, 650))
        for i, line in enumerate(lines):
            sheet.text(56 * s, (51 + 18 * i) * s, line, face, opacity=0.78)
        half = (w - 28 - 10) / 2
        no, yes = Button("no", 14, body + 6, half, 38), Button("yes", 24 + half, body + 6, half, 38)
        for button, colour, opacity in ((no, _WHITE, 0.14), (yes, rgb(10, 132, 255), 1.0)):
            paint.fill(sheet.pixels, button.x * s, button.y * s, button.w * s, button.h * s,
                       19 * s, colour, opacity)
        for button, label, key in ((no, "Don't allow", "N"), (yes, "Allow", "Y")):
            face_b, face_k = self._font(13.5, 600), self._font(11.5, 500)
            wide = paint.text_width(label, face_b)
            x = (button.x + button.w / 2) * s - wide / 2 - 8 * s
            sheet.text(x, (button.y + 19) * s, label, face_b)
            sheet.text(x + wide + 9 * s, (button.y + 19) * s, key, face_k, opacity=0.5)
        if voice_phrase:
            h += 20
            taller = self._sheet(w, h)
            paint.blit(taller.pixels, sheet.pixels, 0, 0)
            taller.text(w / 2 * s, (h - 15) * s, f"or say “{voice_phrase}”",
                        self._font(11.5, 400), opacity=0.45, anchor="m")
            sheet = taller
        return Scene(("confirm", text), w, h, sheet.pixels, (30, 31, 35), "ask", 0.4,
                     buttons=[no, yes], mood=("serious", "steady"), body=True, floor=body + 3)

    def result(self, text: str, look: str) -> Scene:
        s, face = self.scale, self._font(13.5, 600)
        lines = paint.wrap(text, face, 330 * s, 3)
        wide = max((paint.text_width(line, face) for line in lines), default=0) / s
        w, h = _even(46 + wide + 22), max(44, 26 + 18 * len(lines))
        sheet = self._sheet(w, h)
        for i, line in enumerate(lines):
            sheet.text(46 * s, (h / 2 + 18 * (i - (len(lines) - 1) / 2)) * s, line, face)
        return Scene(("result", text), w, h, sheet.pixels, (24, h / 2, 31),
                     {"done": "good", "failed": "bad"}.get(look, "calm"), 0.35,
                     mood={"done": ("proud", "nod"), "failed": ("sorry", "still")}.get(look, ("calm", "still")))


# --- Animation --------------------------------------------------------------
@dataclass
class _Layer:
    scene: Scene
    born: float
    dying: float | None = None
    blurs: dict[int, Pixels] = field(default_factory=dict)

    def pixels(self, radius: float) -> Pixels:
        step = round(radius)
        if step not in self.blurs:
            self.blurs[step] = paint.blurred(self.scene.sheet, step)
        return self.blurs[step]


class Stage:
    """Moves from scene to scene and draws the current picture."""

    FADE_IN_S, FADE_OUT_S, DELAY_S = 0.26, 0.14, 0.07

    def __init__(self, scale: float, scene: Scene, calm: bool = False) -> None:
        self.scale = scale
        self.calm = calm  # the user asked Windows for fewer animations
        self.time = 0.0
        self.w, self.h = Spring.at(scene.w, 0.44, 0.78), Spring.at(scene.h, 0.44, 0.82)
        self.orb = [Spring.at(v, 0.40, 0.82) for v in scene.orb]
        self.energy = Spring.at(scene.energy, 0.5, 1.0)
        self.wave = Spring.at(1.0 if scene.wave else 0.0, 0.3, 1.0)
        self.bars = [Spring.at(0.0, 0.16, 0.75) for _ in range(BARS)]
        self.being = Being(scene.mood)
        self.chosen: Mood | None = None  # by the model, for as long as this scene is shown
        self.speaking = False
        self.body = Spring.at(1.0 if scene.body else 0.0, 0.4, 0.9)
        self.pointer: tuple[float, float] | None = None  # the mouse on the island, from its top left, before scaling
        self.press = Spring.at(0.0, 0.22, 0.7)  # the island gives way a little when pressed
        self.hover: dict[str, Spring] = {}
        self.palette = np.array(PALETTES[scene.palette], np.float32)
        self.level = 0.0
        self.hovered: str | None = None
        self._wave_at = scene.wave or (0.0, 0.0)
        self._layers = [_Layer(scene, -1.0)]
        self._flow = 0.0

    @property
    def scene(self) -> Scene:
        return self._layers[-1].scene

    def feel(self, mood: Mood | None) -> None:
        """What the model chose for the present scene."""
        self.chosen = mood

    def show(self, scene: Scene) -> None:
        current = self._layers[-1]
        if scene.key == current.scene.key:
            return
        for layer in self._layers:
            if layer.dying is None:
                layer.dying = self.time
        kinds = scene.key[0], current.scene.key[0]
        if kinds == ("type", "type") or (kinds in (("ask", "ask"), ("say", "say"), ("share", "share")) and scene.key[1] == current.scene.key[1]) or (
                kinds == ("work", "work") and scene.key[2] == current.scene.key[2]):
            self._layers.clear()  # letters appear at once; equal text must not blink
            self._layers.append(_Layer(scene, self.time - 1))
        else:
            self._layers.append(_Layer(scene, self.time + self.DELAY_S))
        del self._layers[:-3]
        self.w.target, self.h.target = scene.w, scene.h
        self.chosen, self.body.target = None, 1.0 if scene.body else 0.0
        for spring, value in zip(self.orb, scene.orb):
            spring.target = value
        self.energy.target = scene.energy
        self.wave.target = 1.0 if scene.wave else 0.0
        if scene.wave:
            self._wave_at = scene.wave
        self.hover = {}

    def step(self, dt: float) -> None:
        dt = min(dt, 0.1)
        self.time += dt
        springs = [self.w, self.h, *self.orb, self.energy, self.wave, self.press, self.body]
        for i, bar in enumerate(self.bars):
            # The middle bars move most, each at its own pace, like a voice print.
            shape = math.cos((i - (BARS - 1) / 2) / BARS * 2.3)
            wobble = 0.62 + 0.38 * math.sin(self.time * (7.3 + 1.9 * i) + i * 1.7)
            bar.target = self.level * shape * wobble
            springs.append(bar)
        for button in self.scene.buttons:
            spring = self.hover.setdefault(button.name, Spring.at(0.0, 0.2, 1.0))
            spring.target = 1.0 if self.hovered == button.name else 0.0
            springs.append(spring)
        for spring in springs:
            spring.step(dt)
            if self.calm:
                spring.snap()
        self.being.show(PREVIEW.get(self.hovered or "", self.chosen or self.scene.mood))
        size = max(self.orb[2].value, 1) / 2
        self.being.step(dt, self.level, None if self.pointer is None else ((self.pointer[0] - self.orb[0].value) / size, (self.pointer[1] - self.orb[1].value) / size), self.calm, self.speaking and self.scene.speaks)
        goal = np.array(PALETTES[self.scene.palette], np.float32)
        self.palette += (goal - self.palette) * (1 - math.exp(-dt * 7))
        self._flow += dt * (0.7 + 2.2 * self.energy.value + 2.0 * self.level)
        self._layers = [layer for layer in self._layers
                        if layer.dying is None or self.time - layer.dying < self.FADE_OUT_S]

    def resting(self) -> bool:
        """True if the next picture would look the same as this one."""
        return (not self.scene.alive and len(self._layers) == 1
                and self.time - self._layers[0].born > self.FADE_IN_S and self.level < 0.02
                and all(s.settled(0.01) for s in self.hover.values())
                and all(s.settled() for s in (self.w, self.h, *self.orb))
                and all(s.settled(0.004) for s in (self.energy, self.wave, self.press))
                and self.being.resting() and float(np.abs(self.palette - PALETTES[self.scene.palette]).max()) < 0.01)

    def moving(self) -> bool:
        """True while something needs the full frame rate."""
        return (len(self._layers) > 1 or self.time - self._layers[0].born < self.FADE_IN_S
                or self.level > 0.02 or not self.being.resting()
                or not all(s.settled() for s in (self.w, self.h, *self.orb))
                or not all(s.settled(0.01) for s in (self.press, *self.hover.values())))

    def size(self) -> tuple[float, float]:
        shrink = 1 - 0.035 * self.press.value
        return max(self.w.value, 20) * shrink, max(self.h.value, 20) * shrink

    def draw(self, shift: float = 0.0) -> tuple[Pixels, Pixels, int, int]:
        """Body, shadow strength, and where the island's top centre lies in them.

        ``shift`` moves it by a part of a pixel, so that slow motion does not judder.
        """
        s = self.scale
        w, h = (v * s for v in self.size())
        pad = PAD * s
        half = math.ceil(w / 2 + pad) + 1
        width, height = 2 * half, math.ceil(h + 2 * pad)
        left, top = half - w / 2 + shift, int(pad)
        radius = min(h / 2, 30 * s)
        distance = paint.box_distance(width, height, left, top, w, h, radius)
        inside = paint.coverage(distance)

        view = np.empty((height, width, 4), np.float32)
        view[...] = (0.022, 0.022, 0.028, 1)
        # A breath of the orb's colour inside the black glass.
        ox, oy = left + self.orb[0].value * s, top + self.orb[1].value * s
        gx = np.arange(width, dtype=np.float32) + 0.5 - ox
        gy = np.arange(height, dtype=np.float32) + 0.5 - oy
        reach = 95 * s
        tint = np.exp(-(gx / reach) ** 2)[None, :] * np.exp(-(gy / reach) ** 2)[:, None]
        view[..., :3] += (tint * (0.05 + 0.10 * self.energy.value))[..., None] * (
            self.palette.mean(axis=0))

        for layer in self._layers:
            self._draw_layer(view, layer, half, top)
        size = self.orb[2].value * s * (1 + 0.10 * self.level)
        self.being.draw(view, ox, oy, size, self.palette, self.energy.value, self.body.value, (h - 7 * s if self.scene.floor is None else self.scene.floor * s) - self.orb[1].value * s)
        self._draw_wave(view, left, top, w)
        self._draw_buttons(view, left, top)

        # A hairline of light along the edge, brighter at the top.
        line = np.exp(-((distance + 0.8 * s) / (0.7 * s)) ** 2)
        height_share = np.clip((np.arange(height, dtype=np.float32) - top) / max(h, 1), 0, 1)
        view[..., :3] += (line * (0.20 - 0.13 * height_share)[:, None])[..., None]
        np.clip(view, 0, 1, out=view)

        view *= inside[..., None]
        drop = max(int(5 * s), 1)
        below = np.empty_like(distance)
        below[drop:] = distance[:-drop]
        below[:drop] = distance[:1] + drop
        shadow = 0.36 * np.exp(-(np.maximum(below, 0) / (12 * s)) ** 2)
        # Fade the last pixels, so that the shadow never ends in a visible edge.
        edge = np.minimum(np.arange(height), np.arange(height)[::-1]) / (6 * s)
        return view, shadow * np.clip(edge, 0, 1)[:, None], half, int(top)

    def _draw_layer(self, view: Pixels, layer: _Layer, centre: int, top: float) -> None:
        if layer.dying is not None:
            visible = 1 - ease((self.time - layer.dying) / self.FADE_OUT_S)
            blur, rise = (1 - visible) * 5, -3 * (1 - visible)
        else:
            visible = ease((self.time - layer.born) / self.FADE_IN_S)
            blur, rise = (1 - visible) * 7, 5 * (1 - visible)
        if self.calm:
            blur = rise = 0
        x = centre - round(layer.scene.w * self.scale / 2)
        paint.blit(view, layer.pixels(blur * self.scale), x,
                   round(top + rise * self.scale), visible)

    def _draw_wave(self, view: Pixels, left: float, top: float, w: float) -> None:
        opacity = min(max(self.wave.value, 0), 1)
        if opacity < 0.02:
            return
        s = self.scale
        target_w = self.scene.w * s
        for i, bar in enumerate(self.bars):
            tall = (3.4 + 21 * min(max(bar.value, 0), 1)) * s
            x = left + (w - target_w) / 2 + (self._wave_at[0] - (BARS - i) * 6.4) * s
            y = top + self._wave_at[1] * s - tall / 2
            share = i / (BARS - 1)
            colour = self.palette[1] * (1 - share) + self.palette[0] * share
            colour = colour * 0.8 + 0.2
            paint.fill(view, x, y, 3.4 * s, tall, 1.7 * s,
                       (float(colour[0]), float(colour[1]), float(colour[2])), opacity)

    def _draw_buttons(self, view: Pixels, left: float, top: float) -> None:
        s = self.scale
        offset = (self.w.value - self.scene.w) / 2
        for button in self.scene.buttons:
            shine = self.hover.get(button.name)
            if shine is not None and shine.value > 0.01:
                paint.fill(view, left + (button.x + offset) * s, top + button.y * s, button.w * s,
                           button.h * s, min(button.w, button.h) / 2 * s, _WHITE,
                           0.13 * min(shine.value, 1))
        caret = self.scene.caret
        if caret is not None:
            blink = 0.5 + 0.5 * math.cos((self.time - self._layers[-1].born) * 5.2)
            paint.fill(view, left + (caret[0] + offset) * s, top + (caret[1] - 9) * s, 1.8 * s,
                       18 * s, 0.9 * s, rgb(100, 180, 255), ease(blink * 1.6))

    def button_at(self, x: float, y: float) -> str | None:
        """The button under a point measured from the island's top left, before scaling."""
        for button in self.scene.buttons:
            if button.x <= x <= button.x + button.w and button.y <= y <= button.y + button.h:
                return button.name
        return None
