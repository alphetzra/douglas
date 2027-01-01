"""Seeing like a person, knowing Windows, and remembering what was just done."""

import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image, ImageDraw

import config
import main
from core import away
from core.away import AwayStudy, next_program
from core.craft import Seen, is_simple_shape
from core.executor import Executor
from core.instant import instant_steps
from core.learner import KnowledgeStore
from core.memory import EpisodicMemory
from core.pointing import to_control
from core.recent import Recent
from core.route import route
from core.safety import INTERRUPT_EVENT, ConfirmationGate, keys_are_risky
from core.screen_som import Control, Frame, ScreenEngine, ScreenGeometry, WindowInfo, build_tags
from core.shapes import PlannedShape, ShapePlan, shape_step
from core.vlm_client import AgentResponse, ClickTag, ClickXY, DrawShape, _answer_schema
from core.windows_pages import CONTENTS, PAGES
from tests.conftest import MONITORS, FakeDesktop, FakeInput, FakeOverlay, make_frame


def point(frame: Frame, x: int, y: int, target: str) -> Any:
    g = frame.geometry
    return to_control(ClickXY(type="click_xy", x=round((x - g.left) * 1000 / g.width),
                              y=round((y - g.top) * 1000 / g.height), target=target), frame)


# --- Seeing and pointing ----------------------------------------------------
def test_pointing_at_a_known_control_becomes_a_click_on_it() -> None:
    frame = make_frame(FakeDesktop())  # Search 100-500, Delete 600-700, Open 100-200 at y 300
    assert point(frame, 660, 130, "Delete button") == ClickTag(type="click_tag", tag=2)
    assert point(frame, 150, 350, "Open").tag == 3  # just missed it
    assert isinstance(point(frame, 660, 130, "red pen icon"), ClickXY)  # the eye is right, not the list
    assert isinstance(point(frame, 1500, 900, "Open"), ClickXY)  # another thing with the same name


def test_the_model_sees_a_plain_picture_and_only_named_controls(monkeypatch: pytest.MonkeyPatch) -> None:
    desktop = FakeDesktop()
    desktop.items = [Control("", "Button", (10, 10, 60, 60)), Control("Save", "Button", (100, 10, 160, 60)),
                     Control("", "Edit", (200, 10, 400, 60))]
    engine = ScreenEngine(desktop)  # type: ignore[arg-type]
    plain = Image.new("RGB", (1920, 1080), "white")
    monkeypatch.setattr(engine, "_grab_redacted", lambda: (
        desktop.window, ScreenGeometry.fit(*MONITORS[0]), plain, []))
    frame = engine.capture()
    assert [(t.label, t.role) for t in frame.tags.values() if t.role != "TaskbarButton"] == [
        ("Save", "Button"), ("", "Edit")]
    assert frame.image.getcolors() == [(1280 * 720, (255, 255, 255))]  # no boxes, no numbers
    assert "at 67,32" in frame.tag_list()


def test_nothing_is_drawn_on_the_users_screen() -> None:
    assert config.SHOW_MARKS is False


def test_many_clicks_are_short_to_write_and_checked_one_by_one() -> None:
    answer = AgentResponse.model_validate({"thought": "", "status": "continue", "actions": [
        {"type": "click_tags", "tags": [1, 3, 1]}]})
    assert [(step.type, step.tag) for step in answer.actions] == [
        ("click_tag", 1), ("click_tag", 3), ("click_tag", 1)]


def test_a_control_that_moved_is_still_hit() -> None:
    desktop, driver = FakeDesktop(), FakeInput()
    frame = make_frame(desktop)
    desktop.items = [Control("Open", "Button", (100, 500, 200, 540))]
    desktop.live_labels = ["something else"]
    executor = Executor(desktop, driver, ConfirmationGate(lambda text: None), MONITORS,  # type: ignore
                        lambda x, y: None, settle_s=0)
    desktop.labels_at = lambda x, y: ["Open"] if 500 <= y < 540 else ["something else"]  # type: ignore
    assert executor.execute([ClickTag(type="click_tag", tag=3)], frame).stopped == "completed"
    assert ("click", 150, 520, 1) in driver.log


# --- Drawing ------------------------------------------------------------------
def test_a_new_drawing_is_no_longer_called_nothing() -> None:
    desktop = FakeDesktop()
    before, after = make_frame(desktop), make_frame(desktop)
    assert after.changes_since(before) == []
    ImageDraw.Draw(after.image).ellipse((640, 360, 900, 620), outline="red", width=3)
    change = after.changes_since(before)
    assert len(change) == 1 and "x 50" in change[0] and "had an effect" in change[0]


def drawing() -> tuple[FakeDesktop, FakeInput, Executor]:
    desktop, driver = FakeDesktop(), FakeInput()
    desktop.window = WindowInfo(5, "Untitled - Paint", "mspaint", (0, 0, 1920, 1080))
    desktop.items = [Control("Oval", "Button", (100, 100, 140, 140)),
                     Control("Red", "Button", (200, 100, 240, 140))]
    return desktop, driver, Executor(desktop, driver, ConfirmationGate(lambda text: None),  # type: ignore
                                     MONITORS, lambda x, y: None, settle_s=0)


def test_a_circle_is_round_and_the_next_one_does_not_move_it() -> None:
    desktop, driver, executor = drawing()
    circle = DrawShape(type="draw_shape", shape="circle", box=[300, 350, 600, 750])
    assert executor.execute([circle], make_frame(desktop)).stopped == "completed"
    _, (x0, y0), (x1, y1) = next(entry for entry in driver.log if entry[0] == "drag")
    assert abs((x1 - x0) - (y1 - y0)) <= 1
    count = len(driver.log)
    inner = DrawShape(type="draw_shape", shape="circle", box=[400, 450, 500, 650])
    assert executor.execute([inner], make_frame(desktop)).stopped == "completed"
    kind, x, y, _ = driver.log[count]
    assert kind == "click" and not (x0 <= x <= x1 and y0 <= y <= y1)  # lets go of the first one


def test_a_shape_outside_the_drawing_area_is_refused() -> None:
    desktop, driver, executor = drawing()
    far = DrawShape(type="draw_shape", shape="circle", box=[900, 800, 1000, 1000])
    outcome = executor.execute([far], make_frame(desktop))
    assert outcome.stopped == "failed" and "outside the drawing area" in outcome.history[-1].summary
    assert not any(entry[0] == "drag" for entry in driver.log)


@pytest.mark.parametrize("goal,simple", [
    ("Okay, draw now another circle inside this circle.", True), ("Open Paint and draw a red circle", True),
    ("draw the Mona Lisa", False), ("paint a professional portrait of my grandmother in oil", False)])
def test_simple_shapes_need_no_craft(goal: str, simple: bool) -> None:
    assert is_simple_shape(goal) is simple


def test_a_circle_stays_a_circle_although_the_tool_is_called_oval() -> None:
    plan = PlannedShape(shape="oval", colour="", box=[600, 500, 300, 200])
    assert shape_step(plan, "draw a circle").shape == "circle"
    assert shape_step(plan, "draw an oval").shape == "oval"
    assert shape_step(plan, "").box == [300, 200, 600, 500]


class Painter:
    def __init__(self, verdicts: list[bool]) -> None:
        self.verdicts, self.questions = verdicts, []

    def look(self, reply: type, system: str, user: str, image: str, cancelled: Any = None) -> Any:
        self.questions.append(user)
        if reply is ShapePlan:
            return ShapePlan(there="nothing", shapes=[PlannedShape(
                shape="circle", colour="red", box=[400, 400, 600, 700])])
        return Seen(seen="", fits=self.verdicts.pop(0), wrong="it is too small")


@pytest.mark.parametrize("verdicts,result,undone", [
    ([True], "done", 0), ([False, True], "done", 1), ([False, False], "below_standard", 1)])
def test_a_drawing_is_checked_and_done_again(tmp_path: Path, verdicts: list[bool], result: str,
                                             undone: int) -> None:
    desktop, driver, _ = drawing()

    def capture() -> Frame:
        frame = make_frame(desktop)
        frame.picture = frame.image
        return frame

    painter = Painter(verdicts)
    agent = main.Agent(painter, desktop, EpisodicMemory(tmp_path / "m.db"), driver, MONITORS,  # type: ignore
                       FakeOverlay(), capture=capture)
    agent.executor._settle_s = 0
    assert agent.run_task("draw a red circle") == result
    assert sum(entry[0] == "hotkey" for entry in driver.log) == undone
    if undone:
        assert "it is too small" in painter.questions[2]
    assert '"draw a red circle"' in agent.recent.for_prompt()


def test_drawing_tools_cannot_be_chosen_where_they_make_no_sense() -> None:
    kinds = str(_answer_schema(("draw_shape",))["properties"]["actions"])
    assert "/Drag" in kinds and "DrawShape" not in kinds


# --- Knowing Windows ------------------------------------------------------------
@pytest.mark.parametrize("said,keys", [
    ("scroll down please", 1), ("turn the volume up", 5), ("undo that", 1), ("show me the desktop", 1),
    ("close this window", 0), ("delete it", 0), ("scroll down and open the second result", 0)])
def test_simple_commands_need_no_thinking(said: str, keys: int) -> None:
    steps = instant_steps(said)
    assert len(steps) == keys
    assert not any(keys_are_risky(step.keys) for step in steps if step.type == "hotkey")


def test_every_settings_page_is_explained_and_harmless() -> None:
    explained = {line.split(":")[0] for line in CONTENTS.splitlines()}
    assert explained == set(PAGES)
    assert not any(word in uri for uri in PAGES.values()
                   for word in ("defender", "signin", "recovery", "account", "privacy", "developers"))


def test_routing_asks_without_the_screen() -> None:
    asked: list[str] = []
    model = SimpleNamespace(ask=lambda reply, system, user, stop: (asked.append(user), reply(
        why="", where="windows settings", page="sound", program=""))[1])
    place = route(model, "wrong speakers", "chrome, 'Bank'", "", FakeDesktop().installed, lambda: False)  # type: ignore
    assert place is not None and place.page == "sound"
    assert "Paint" in asked[0] and "Uninstall Nox" not in asked[0]


# --- Remembering ------------------------------------------------------------------
def test_requests_refer_to_the_one_before() -> None:
    recent = Recent()
    assert recent.explained("make it bigger") == "make it bigger" and recent.for_prompt() == ""
    recent.add("draw a circle", "mspaint", "done", ["drew a circle in the box [1, 2, 3, 4]"])
    assert "draw a circle" in recent.explained("another one inside it")
    assert "[1, 2, 3, 4]" in recent.for_prompt()
    assert recent.is_complaint("no, that's wrong") and not recent.is_complaint("now open Excel")
    assert not recent.reworks_text("make it shorter")
    recent.text = "Dear Sir"
    assert recent.reworks_text("make it shorter") and not recent.reworks_text("make a spreadsheet")


def test_what_the_user_rejects_is_no_example(tmp_path: Path) -> None:
    memory = EpisodicMemory(tmp_path / "m.db")
    memory.store("editor", "sort my mails", [{"type": "click_tag"}])
    memory.store("editor", "open the notes", [{"type": "click_tag"}])
    memory.forget("sort my mails")
    assert memory.retrieve("editor", "sort my mails") == []
    assert memory.retrieve("editor", "open the notes")


# --- Studying while nobody is there -------------------------------------------------
def test_study_happens_only_while_the_user_is_away(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(away, "covers_monitor", lambda window: False)
    idle, studied = [10.0], []
    begun: list[str] = []
    study = AwayStudy(FakeDesktop(), studied.append, lambda: idle[0], lambda: "Paint", begun.append)  # type: ignore
    assert not study.maybe() and studied == []
    idle[0] = config.AWAY_S + 1
    assert study.maybe() and studied == ["Paint"]
    assert not study.maybe()  # one program per absence
    monkeypatch.setattr(away, "covers_monitor", lambda window: True)
    idle[0] = 0.0
    study.maybe()
    idle[0] = config.AWAY_S + 1
    assert not study.maybe()  # a film is running


def test_study_ends_as_soon_as_the_user_is_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(away, "covers_monitor", lambda window: False)
    idle = [config.AWAY_S + 1]
    stopped: list[bool] = []

    def study(program: str) -> None:
        idle[0] = 0.0
        deadline = time.monotonic() + 2
        while not INTERRUPT_EVENT.is_set() and time.monotonic() < deadline:
            time.sleep(0.01)
        stopped.append(INTERRUPT_EVENT.is_set())

    AwayStudy(FakeDesktop(), study, lambda: idle[0], lambda: "Paint", lambda app: None).maybe()  # type: ignore[arg-type]
    assert stopped == [True] and not INTERRUPT_EVENT.is_set()


def test_the_most_used_program_is_studied_once(tmp_path: Path) -> None:
    path = tmp_path / "m.db"
    memory, store = EpisodicMemory(path), KnowledgeStore(path)
    for number in range(3):
        memory.store("mspaint", f"goal {number}", [{"type": "drag"}])
    memory.store("chrome", "search", [{"type": "press_key"}])
    memory.store("explorer", "files", [{"type": "press_key"}])
    assert next_program(path) == "Paint"
    store.save("Paint", away.STUDIED, [])
    assert next_program(path) == "Google Chrome"
    store.save("Google Chrome", away.STUDIED, [])
    assert next_program(path) is None


def test_build_tags_is_unchanged_for_named_controls() -> None:
    tags, _ = build_tags(FakeDesktop().items, ScreenGeometry.fit(*MONITORS[0]))
    assert len(tags) == 3
