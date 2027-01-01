"""Drawing pictures in Paint from shapes the model places."""

from collections.abc import Callable
from typing import Any

import pytest

from core.drawing import (
    Drawing, Shape, more_than_drawing, outline, plan_strokes, wanted_picture,
)
from core.safety import ABORT_EVENT
from core.screen_som import Control, WindowInfo
from main import Agent
from tests.conftest import FakeDesktop, FakeInput
from tests.test_upgrades import (  # noqa: F401  (build, screen and _fast are fixtures)
    Screen, ScriptedModel, _fast, build, chunk, screen,
)

Build = Callable[..., Agent]


def shape(kind: str, colour: str = "green", box: tuple[int, ...] = (200, 100, 800, 500)) -> Shape:
    return Shape(name=kind, colour=colour, shape=kind, left=box[0], top=box[1],  # type: ignore
                 right=box[2], bottom=box[3])


@pytest.mark.parametrize("goal,picture", [
    ("open paint and draw a christmas tree", "a christmas tree"),
    ("draw a cat in Microsoft Paint", "a cat"), ("Draw me a red car, then save it", "a red car"),
    ("draw two mountains and a sun", "two mountains and a sun"),
    ("withdraw a claim", None), ("draw conclusions from this", None), ("open paint", None)])
def test_wanted_picture(goal: str, picture: str | None) -> None:
    assert wanted_picture(goal) == picture


def test_more_than_drawing() -> None:
    assert more_than_drawing("draw a cat and save it") and not more_than_drawing("draw a cat")


@pytest.mark.parametrize("kind", ["triangle", "rectangle", "ellipse", "star"])
def test_outlines_are_closed_and_stay_in_their_box(kind: str) -> None:
    points = outline(shape(kind))
    assert points[0] == points[-1] and len(points) >= 4
    assert all(200 <= x <= 800 and 100 <= y <= 500 for x, y in points)


def test_strokes_fit_the_canvas_and_find_their_colours() -> None:
    controls = [Control("Red", "ListItem", (10, 10, 20, 20)),
                Control("Indigo", "ListItem", (30, 10, 40, 20)),
                Control("Green", "Button", (50, 10, 60, 20))]
    drawing = Drawing(shapes=[shape("ellipse", c, (0, 0, 1000, 1000))
                              for c in ("red", "blue", "green")])
    strokes = plan_strokes(drawing, (-1500, 300, -500, 900), controls)
    assert [s.swatch for s in strokes] == [(15, 15), (35, 15), None]
    assert all(-1500 < x < -500 and 300 < y < 900 for s in strokes for x, y in s.points)


class Artist(ScriptedModel):
    asked = 0

    def ask(self, reply: Any, system: str, user: str, cancelled: Any = None) -> Drawing:
        self.asked += 1
        return Drawing(shapes=[shape("triangle"), shape("rectangle")])


@pytest.fixture
def reacting(driver: FakeInput, screen: Screen) -> FakeInput:  # noqa: F811
    drag = driver.drag

    def paint(points: Any, check: Any) -> None:
        drag(points, check)
        screen.value += 1

    driver.drag = paint  # type: ignore[method-assign]
    return driver


def drags(driver: FakeInput) -> int:
    return sum(entry[0] == "drag" for entry in driver.log)


@pytest.mark.parametrize("goal", ["open paint and draw a tree", "draw a tree"])
def test_opens_paint_draws_once_and_is_done(
        goal: str, build: Build, reacting: FakeInput, desktop: FakeDesktop) -> None:  # noqa: F811
    model = Artist()
    assert build(model).run_task(goal) == "done"
    assert desktop.launched == ["Paint"] and drags(reacting) == 2 and model.histories == []


def test_the_rest_of_the_goal_goes_to_the_model(
        build: Build, reacting: FakeInput) -> None:  # noqa: F811
    model = Artist(chunk(status="done"))
    assert build(model).run_task("draw a tree in paint and save it") == "done"
    assert "Do not draw any more" in model.histories[0][-1] and drags(reacting) == 2


def test_an_open_picture_is_only_changed_after_a_yes(
        build: Build, reacting: FakeInput, desktop: FakeDesktop) -> None:  # noqa: F811
    desktop.launched.append("Paint")  # already running
    desktop.window = WindowInfo(9, "holiday.png - Paint", "mspaint", (0, 0, 1920, 1032))
    agent = build(Artist())
    asked: list[str] = []
    agent.gate.request = lambda text, timeout_s=None: asked.append(text) or False  # type: ignore
    assert agent.run_task("draw a tree in paint") == "cancelled"
    assert "already open" in asked[0] and drags(reacting) == 0


def test_a_drawing_that_does_not_show_is_reported(
        build: Build, driver: FakeInput) -> None:  # noqa: F811
    assert build(Artist()).run_task("draw a tree in paint") == "error"
    assert drags(driver) == 2


def test_stopping_and_switching_windows_end_the_drawing(
        build: Build, driver: FakeInput, desktop: FakeDesktop) -> None:  # noqa: F811
    def switch(points: Any, check: Any) -> None:
        driver.log.append(("drag",))
        desktop.window = WindowInfo(55, "Mail", "mail", (0, 0, 1920, 1080))

    driver.drag = switch  # type: ignore[method-assign]
    assert build(Artist()).run_task("draw a tree in paint") == "cancelled"
    assert drags(driver) == 1

    def abort(points: Any, check: Any) -> None:
        ABORT_EVENT.set()
        check()

    desktop.launched.clear()
    driver.drag = abort  # type: ignore[method-assign]
    assert build(Artist()).run_task("draw a tree in paint") == "aborted"
