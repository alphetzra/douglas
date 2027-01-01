"""Douglas teaches itself: trying, checking, looking it up online, remembering only what works."""

from collections.abc import Mapping
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import config
import main
from core.browser import Page
from core.learner import Fact, KnowledgeStore, Learner, Lookup, PageNotes
from core.memory import EpisodicMemory
from core.practice import (
    NotRepeatable, Procedure, ProcedureStore, fill_in, generalise,
)
from core.reference import mixed_strokes
from core.safety import ConfirmationGate
from core.screen_som import Control, WindowInfo
from core.vlm_client import AgentResponse, ClickTag, SetField, UseCommand, Wait
from tests.conftest import MONITORS, FakeDesktop, FakeInput, FakeOverlay, make_frame
from tests.test_craft import sunset

NAME = "how to set the code"
VALUES = {"code": "3A7BD5"}


def screen(desktop: FakeDesktop, *controls: tuple[str, str]) -> Any:
    desktop.items = [Control(label, role, (10, 40 * i, 200, 40 * i + 30))
                     for i, (label, role) in enumerate(controls, start=1)]
    return make_frame(desktop)


# --- Procedures -------------------------------------------------------------
def test_steps_become_a_procedure_that_fits_another_screen() -> None:
    desktop = FakeDesktop()
    first = screen(desktop, ("Palette", "Button"), ("Code", "Edit"))
    click = ClickTag(type="click_tag", tag=1)
    write = SetField(type="set_field", tag=2, text="#3a7bd5")
    found = generalise(NAME, [(click, first.tags[1], first), (Wait(type="wait", seconds=1), None, first),
                              (write, first.tags[2], first)], VALUES)
    assert found is not None and len(found.steps) == 2
    assert found.steps[1]["text"] == "#{code}" and "'Palette'" in found.in_words()
    later = screen(desktop, ("New", "Button"), ("Code", "Edit"), ("Palette", "Button"))
    assert fill_in(found.steps[0], later, VALUES) == ClickTag(type="click_tag", tag=3)
    assert fill_in(found.steps[1], later, {"code": "FFFFFF"}).text == "#FFFFFF"  # type: ignore
    with pytest.raises(NotRepeatable):
        fill_in(found.steps[0], screen(desktop, ("Other", "Button")), VALUES)


def test_places_on_the_screen_are_no_procedure() -> None:
    frame = make_frame(FakeDesktop())
    step = SimpleNamespace(type="click_xy")
    assert generalise(NAME, [(step, None, frame)], {}) is None  # type: ignore[list-item]


def test_procedures_are_kept_per_program(tmp_path: Path) -> None:
    store = ProcedureStore(tmp_path / "m.db")
    store.save("studio", Procedure(NAME, ({"type": "press_key", "key": "f4"},)))
    assert store.get("studio", NAME) and store.get("other", NAME) is None
    assert store.forget("studio") == 1 and store.all("studio") == []


def test_nothing_risky_is_allowed_while_practising() -> None:
    asked: list[Any] = []
    gate = ConfirmationGate(asked.append)
    gate.practising = True
    assert gate.request("Delete everything?") is False and asked == []


# --- Teaching itself --------------------------------------------------------
class Pupil:
    """Tries the wrong button first, and the right one once a guide mentions it."""

    last_stats = None

    def __init__(self) -> None:
        self.goals: list[str] = []

    def decide(self, goal: str, frame: Any, history: Any, *_: Any, **__: Any) -> AgentResponse:
        if history:
            return AgentResponse(thought="", actions=[], status="done")
        self.goals.append(goal)
        wanted = "Palette" if "Palette" in goal else "Red"
        tag = next(n for n, t in frame.tags.items() if t.label == wanted)
        return AgentResponse(thought="", status="continue",
                             actions=[ClickTag(type="click_tag", tag=tag)])

    def ask(self, *_: Any) -> None: ...
    def vram_warning(self) -> None: ...


@pytest.fixture
def douglas(tmp_path: Path) -> main.Agent:
    desktop = FakeDesktop()
    screen(desktop, ("Red", "Button"), ("Palette", "Button"))
    agent = main.Agent(Pupil(), desktop, EpisodicMemory(tmp_path / "m.db"),  # type: ignore[arg-type]
                       FakeInput(), MONITORS, FakeOverlay(),  # type: ignore[arg-type]
                       capture=lambda: make_frame(desktop))
    agent.executor._settle_s = 0
    desktop.activate = lambda handle: True  # type: ignore[attr-defined]
    desktop.app_windows = lambda: [("editor", 1)]  # type: ignore[attr-defined]
    agent.knowledge = KnowledgeStore(tmp_path / "m.db")
    agent.procedures = ProcedureStore(tmp_path / "m.db")
    return agent


def clicked(agent: main.Agent) -> tuple[Any, ...]:
    return agent.executor._driver.log[-1]  # type: ignore[attr-defined]


def test_after_its_own_idea_failed_it_looks_it_up_and_keeps_what_works(douglas: main.Agent) -> None:
    looked: list[tuple[str, ...]] = []

    class Library:
        def look_up(self, *what: str) -> list[str]:
            looked.append(what)
            return ["- set a code: open the Palette"]

    douglas.learner = Library()  # type: ignore[assignment]

    def worked(values: Mapping[str, str]) -> bool:
        return clicked(douglas)[1:3] == (105, 95)  # the Palette button

    found = douglas._teach_itself(NAME, lambda v: "set the code", [VALUES, {"code": "1"}], worked)
    assert found is not None and "Palette" in found.in_words()
    assert len(looked) == 1 and looked[0][1] == NAME and "Red" in looked[0][2]
    assert "Guides say" not in douglas._vlm.goals[0] and "Palette" in douglas._vlm.goals[1]
    assert douglas.procedures.get("editor", NAME) == found
    assert not douglas.gate.practising and not douglas._practising


def test_what_does_not_work_is_never_remembered(douglas: main.Agent) -> None:
    assert douglas._teach_itself(NAME, lambda v: "try", [VALUES], lambda v: False) is None
    assert douglas.procedures.all("editor") == [] and len(douglas._vlm.goals) == config.PRACTICE_TRIES


def test_an_exercise_never_closes_the_program_or_enters_another(douglas: main.Agent) -> None:
    desktop = douglas._desktop
    screen(desktop, ("Close", "Button"), ("Palette", "Button"))  # type: ignore[arg-type]
    douglas._vlm.decide = lambda *a, **k: AgentResponse(  # type: ignore[method-assign]
        thought="", status="continue", actions=[ClickTag(type="click_tag", tag=1)])
    assert douglas._teach_itself(NAME, lambda v: "try", [VALUES], lambda v: True) is None
    assert douglas.executor._driver.log == []  # type: ignore[attr-defined]
    douglas._practice_window = WindowInfo(1, "Studio", "studio", (0, 0, 9, 9))
    douglas._practising = True
    assert douglas._run("try") == "stuck" and douglas.executor._driver.log == []  # type: ignore
    assert main.closes_program([UseCommand(type="use_command", command="File > Exit")],
                               make_frame(desktop))  # type: ignore[arg-type]
    assert not main.closes_program([ClickTag(type="click_tag", tag=2)],
                                   make_frame(desktop))  # type: ignore[arg-type]


# --- Looking it up online ---------------------------------------------------
class Searcher:
    def ask(self, reply: type, system: str, user: str, cancelled: Any = None) -> Any:
        if reply is Lookup:
            return Lookup(searches=["studio custom colour code", "studio custom colour code"])
        return PageNotes(facts=[Fact(task="set a colour code", how="open the palette dialog")])


class Web:
    def __init__(self) -> None:
        self.searched: list[str] = []

    def search(self, words: str) -> Page:
        self.searched.append(words)
        return Page("", "", [("Guide", "https://guide.org/a")])

    def read(self, url: str) -> Page:
        return Page(url, "To set a colour code open the palette dialog. " * 10)


@pytest.mark.parametrize("ask_first,answer,searches", [
    (True, True, 1), (True, False, 0), (False, False, 1)])
def test_searching_follows_the_users_choice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                            ask_first: bool, answer: bool, searches: int) -> None:
    monkeypatch.setattr(config, "ASK_BEFORE_SEARCH", ask_first)
    web, asked, said = Web(), [], []
    learner = Learner(Searcher(), KnowledgeStore(tmp_path / "m.db"),  # type: ignore[arg-type]
                      lambda: nullcontext(web), lambda text, s: (asked.append(text), answer)[1],
                      said.append, lambda: False, True)
    hints = learner.look_up("Studio", "how to set a colour by its code", "clicked Red")
    assert len(web.searched) == searches and bool(hints) == bool(searches)
    # Either way the user sees the exact words.
    assert any("studio custom colour code" in text for text in (asked if ask_first else said))
    assert bool(asked) == ask_first


# --- Painting with colours it mixed -----------------------------------------
def test_a_painting_in_its_own_colours_covers_every_cell_once() -> None:
    painting = mixed_strokes(sunset(), (0, 0, 600, 400), brush=4, colours=8)
    assert 3 <= len(painting) <= 8
    cells = [(x, points[0][1]) for _, strokes in painting for stroke in strokes
             for points in [stroke.points] for x in range(points[0][0], points[1][0] + 1, 4)]
    assert len(cells) == len(set(cells)) > 5000
