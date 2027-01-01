"""Skilled work: knowing when it is needed, studying first, honest reviews, no invented facts."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageDraw

import config
import main
from core.craft import Craft, Review, Stage, WorkPlan, assess
from core.executor import Executor
from core.grounding import made_up_details
from core.learner import KnowledgeStore
from core.memory import EpisodicMemory
from core.reference import (
    PAINT_COLOURS, Reference, fit, likeness, paint_strokes, pictures_in,
)
from core.safety import ConfirmationGate
from core.screen_som import Control, WindowInfo
from core.vlm_client import AgentResponse, TypeText
from tests.conftest import MONITORS, FakeDesktop, FakeInput, FakeOverlay, make_frame

PALETTE = [Control(name.capitalize(), "ListItem", (20 * i, 0, 20 * i + 10, 10))
           for i, name in enumerate(PAINT_COLOURS)]


def sunset() -> Image.Image:
    image = Image.new("RGB", (300, 200), (40, 60, 160))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 130, 300, 200), fill=(30, 40, 30))
    draw.ellipse((110, 70, 190, 150), fill=(255, 190, 40))
    return image


# --- Assessment -------------------------------------------------------------
def test_simple_tasks_cost_no_model_call() -> None:
    class Silent:
        def ask(self, *_: Any) -> Any:
            raise AssertionError("not needed")

    assert assess(Silent(), "open the calculator", lambda: False) is None  # type: ignore[arg-type]


# --- No invented facts ------------------------------------------------------
def test_invented_contact_details_are_found() -> None:
    frame = make_frame(FakeDesktop())
    letter = ("Dear Mr Neri, I am Elena. Call +39 123 456 7890 or write to elena@mail.com. My reports "
              "cut waiting times by 18 percent and costs by 30%. 30 December 2026")
    step = TypeText(type="type_text", text=letter)
    told = "I am Elena, my reports cut waiting times by 18 percent"
    assert made_up_details([step], frame, told) == ["elena@mail.com", "+39 123 456 7890", "30%"]
    told += ", costs by 30 percent, elena@mail.com, 0039 1234567890"
    assert made_up_details([step], frame, told.replace("0039 ", "39")) == []


# --- The loop ---------------------------------------------------------------
class Model:
    """Replies "done" each time and hands out the given reviews."""

    last_stats = None

    def __init__(self, *scores: int, visible: bool = True) -> None:
        self.scores, self.visible = list(scores), visible
        self.histories: list[list[str]] = []
        self.ways: list[str] = []

    def ask(self, reply: type, system: str, user: str, cancelled: Any = None) -> Any:
        if reply is Craft:
            return Craft(needs_skill=True, skill="slide design", searches=["slide design steps"])
        if reply is WorkPlan:
            self.plan_input = user
            return WorkPlan(stages=[Stage(do="Write the title", good_if="It is short")] * 2,
                            standard=["one message per slide", "large text"])
        return None

    def look(self, reply: type, system: str, user: str, image: str, cancelled: Any = None) -> Any:
        assert "one message per slide" in user
        score = self.scores.pop(0)
        return Review(seen="a slide", visible=self.visible, recognisable=True, score=score,
                      missing=["larger text"])

    def decide(self, goal: str, frame: Any, history: Any, *_: Any, **__: Any) -> AgentResponse:
        self.histories.append([entry.summary for entry in history])
        self.ways.append(frame.expert_way)
        return AgentResponse(thought="", actions=[], status="done")

    def vram_warning(self) -> None: ...


class Teacher:
    def __init__(self) -> None:
        self.asked: list[Any] = []

    def learn_skill(self, *what: Any) -> list[str]:
        self.asked.append(what)
        return ["- Slides: one message each"]

    def prepare(self, goal: str) -> None:
        raise AssertionError("the skill was studied already")


@pytest.fixture
def agent(tmp_path: Path) -> Callable[[Model], main.Agent]:
    def make(model: Model) -> main.Agent:
        desktop = FakeDesktop()

        def capture() -> Any:
            frame = make_frame(desktop)
            frame.picture = Image.new("RGB", (64, 64))
            return frame

        result = main.Agent(model, desktop, EpisodicMemory(tmp_path / "m.db"),  # type: ignore
                            FakeInput(), MONITORS, FakeOverlay(), capture=capture)  # type: ignore
        result.knowledge = KnowledgeStore(tmp_path / "m.db")
        result.learner = Teacher()  # type: ignore[assignment]
        return result
    return make


def test_it_studies_plans_and_improves_before_it_is_done(agent: Any) -> None:
    model = Model(2, 4, 7)
    douglas = agent(model)
    assert douglas.run_task("make a slide about our plans") == "done"
    assert douglas.learner.asked == [("slide design", None, ["slide design steps"])]
    assert "one message each" in model.plan_input and "Write the title" in model.ways[0]
    assert "REVIEW: 2 of 10" in model.histories[1][-1] and "larger text" in model.histories[1][-1]
    assert douglas._overlay.looks[-1] == ("done", "Done. I would give it 7 out of 10.")


@pytest.mark.parametrize("scores", [(2, 2), (3, 1), (1, 2, 3)])
def test_poor_work_is_never_called_done(agent: Any, scores: tuple[int, ...]) -> None:
    model = Model(*scores)
    douglas = agent(model)
    assert douglas.run_task("make a slide about our plans") == "below_standard"
    assert model.scores == []
    look, text = douglas._overlay.looks[-1]
    assert look == "stopped" and "not good enough" in text and "larger text" in text


def test_a_result_nobody_can_see_is_not_praised(agent: Any) -> None:
    assert agent(Model(1, 1, visible=False)).run_task("make a slide") == "unchecked"


# --- Drawing from a reference -----------------------------------------------
def test_strokes_repaint_the_reference() -> None:
    canvas = (100, 300, 1000, 900)
    reference = sunset()
    strokes = paint_strokes(reference, canvas, PALETTE)
    place = fit(reference, canvas)
    page = Image.new("RGB", (1100, 1000), "white")
    draw = ImageDraw.Draw(page)
    order: list[str] = []
    for stroke in strokes:
        (x0, y), (x1, _) = stroke.points
        assert canvas[0] <= x0 <= x1 < canvas[2] and canvas[1] <= y < canvas[3]
        draw.rectangle((x0 - 2, y - 2, x1 + 1, y + 1), fill=PAINT_COLOURS[stroke.name])
        order += [stroke.name] if stroke.name not in order[-1:] else []
    assert len(order) == len(set(order))  # every colour is picked up only once
    assert likeness(page.crop(place), reference) > 0.5
    assert likeness(Image.new("RGB", (50, 50), "white"), reference) < 0.2
    assert likeness(reference, reference) == 1
    assert paint_strokes(reference, canvas, PALETTE[:3]) == []


def test_only_pictures_of_the_encyclopedia_are_used() -> None:
    html = ('<meta property="og:image" content="https://thumb.wikimedia.org/a/960px-Cat.jpg?x=1&amp;y">'
            '<img src="//upload.wikimedia.org/b/250px-Two.jpg" width="250"><img src="/i.png" width="20">'
            '<img src="https://evil.org/c.jpg" width="400">')
    assert pictures_in(html) == ["https://thumb.wikimedia.org/a/960px-Cat.jpg?x=1&y",
                                 "https://upload.wikimedia.org/b/960px-Two.jpg"]


def test_painting_stops_when_another_window_comes_up() -> None:
    desktop, driver = FakeDesktop(), FakeInput()
    window = desktop.window
    executor = Executor(desktop, driver, ConfirmationGate(lambda text: None), MONITORS,
                        lambda x, y: None, settle_s=0)
    strokes = paint_strokes(sunset(), (100, 300, 1000, 900), PALETTE)
    assert executor.paint(strokes, window, None).stopped == "completed"
    assert len([e for e in driver.log if e[0] == "stroke"]) == len(strokes)
    desktop.window = WindowInfo(5, "Mail", "mail", (0, 0, 10, 10))
    driver.log.clear()
    assert executor.paint(strokes, window, None).stopped == "changed" and driver.log == []


def test_the_painting_is_compared_with_its_reference(agent: Any, monkeypatch: Any) -> None:
    douglas = agent(Model())
    window = WindowInfo(1, "Untitled - Paint", "mspaint", (0, 0, 1100, 1000))
    douglas._desktop.items = PALETTE
    canvas = (100, 300, 1000, 900)
    reference = Reference(sunset(), "x")
    page = Image.new("RGB", (1100, 1000), "white")
    left, top, right, bottom = fit(reference.image, canvas)
    page.paste(reference.image.resize((right - left, bottom - top)), (left, top))
    monkeypatch.setattr(douglas.executor, "_check_canvas", lambda window: None)
    for picture, expected in ((page, "done"), (Image.new("RGB", page.size), "below_standard")):
        frame = make_frame(douglas._desktop)
        frame.picture = picture
        monkeypatch.setattr(douglas, "_observe", lambda frame=frame: frame)
        assert douglas._paint_from(reference, window, canvas, []) == expected
    assert config.GOOD_LIKENESS <= 0.9
