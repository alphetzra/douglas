"""Asking for wishes, telling finds, choosing what next, and keeping watch."""

from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import config
import main
from core import adviser, design
from core.adviser import Choice, Interview, Watches
from core.build import jobs
from core.understand import Tie, Wish as TheirWish
from core.memory import EpisodicMemory
from core.orders import Order, understand
from core.reminders import Reminders
from core.research import Findings, Item, ResearchOrder, Wish
from core.talk import Conversation, Facts
from tests.conftest import MONITORS, FakeDesktop, FakeInput, FakeOverlay, make_frame

NOW = datetime(2027, 3, 5, 14, 30)
ORDER = ResearchOrder(title="Houses near Basel", item="house for sale", fits_if="a house", related=[], place="Basel", currency="CHF",
                      searches=["house Basel", "Haus Basel"], columns=[
                          Wish(name="Title", kind="text", several_values=False), Wish(name="Place", kind="text", several_values=False),
                          Wish(name="Price", kind="number", several_values=False), Wish(name="Rooms", kind="number", several_values=False),
                          Wish(name="Features", kind="text", several_values=True)])


def house(number: int, fit: str = "high") -> Item:
    return Item(f"https://homes.org/house/{1000000 + number}", {}, "", {
        "Title": f"House {number}", "Place": "Riehen", "Price": 900000.0 + number, "Rooms": 5.5, "Features": ["garden"]}, fit, "It has a garden.")


def finds(*items: Item) -> Findings:
    return Findings(ORDER, list(items), [], {"homes.org": 3}, ["closed.org"], 10.0)


def test_finds_are_told_only_with_what_was_on_the_page() -> None:
    text = adviser.spoken_result(finds(house(1), house(2, "medium")))
    assert "I found 2 on 1 site, and 1 fits everything" in text and "House 1, Riehen, 900,001 CHF, rooms 5.5" in text
    assert "House 2" not in text and "not let me read" in text
    bare = Item("https://homes.org/x/2000000", {}, "", {"Title": "Hut"}, "medium", "")
    assert "none fits everything" in adviser.spoken_result(finds(bare)) and adviser.described(bare, ORDER) == "Hut"


@pytest.mark.parametrize("answer, ways", [
    ("The spreadsheet please", ["spreadsheet"]), ("Keep watching", ["watch"]), ("a report and keep watching", ["report", "watch"]),
    ("all three", ["spreadsheet", "report", "watch"]), ("no thanks", ["nothing"]), ("", ["nothing"]), ("the second one", ["report"]),
    ("build a program that constantly updates", ["watch", "program"]), ("both", ["spreadsheet", "report"]), ("Excel", ["spreadsheet"]),
    ("tell me when there are new ones", ["watch"])])
def test_the_choice_is_understood(answer: str, ways: list[str]) -> None:
    assert adviser.chosen(None, answer, lambda: False) == ways  # type: ignore[arg-type]


@pytest.mark.parametrize("text, hours", [("every day", 24), ("constantly", 6), ("every two days", 48), ("once a week", 168),
                                         ("every hour", 6), ("every 8 hours", 8), ("keep watching", 24)])
def test_sites_are_not_asked_too_often(text: str, hours: float) -> None:
    assert adviser.rhythm(text) == hours


def test_only_new_and_fitting_finds_are_news(tmp_path: Path) -> None:
    now = [NOW]
    path = tmp_path / "w.json"
    watches = Watches(path, lambda: now[0])
    watches.add("a house", finds(house(1), house(2, "medium")), 24)
    assert watches.due() is None
    now[0] = NOW + timedelta(hours=25)
    again = Watches(path, lambda: now[0])
    watch = again.due()
    assert watch is not None
    new = again.new_in(watch, finds(house(1), house(2), house(3), house(4, "medium")))
    assert [i.values["Title"] for i in new] == ["House 3"] and again.due() is None
    assert "something new for Houses near Basel" in adviser.news(watch, new)
    now[0] += timedelta(hours=25)
    assert again.new_in(again.due(), finds(house(3), house(4))) == []  # type: ignore[arg-type]


def test_questions_about_watching() -> None:
    assert adviser.about_watches("What are you watching?", []) == "list"
    assert adviser.about_watches("Stop watching the houses", [1]) == "stop"  # type: ignore[list-item]
    assert adviser.about_watches("Check again for new ones now", [1]) == "now"  # type: ignore[list-item]
    assert adviser.about_watches("Check again for new ones now", []) is None
    assert adviser.about_watches("Look at the picture", [1]) is None  # type: ignore[list-item]


def test_the_example_of_the_user_is_a_search() -> None:
    class Model:
        def ask(self, reply: type, system: str, user: str, cancelled: Any = None) -> Any:
            return Order(kind="table of real items from the web", questions=[], assumptions="")
    for said in ("find me the 10 best deals to buy a house", "Find the best house offers in Italy", "find me the best deals on laptops"):
        assert understand(Model(), said, lambda: False) is not None  # type: ignore[arg-type]


class Mind:
    def __init__(self) -> None:
        self.asked: list[str] = []
        self.last_stats = None

    def compose(self, *rest: Any, **more: Any) -> str:
        return ""  # without a design the files are plain

    def ask(self, reply: type, system: str, user: str, cancelled: Any = None) -> Any:
        self.asked.append(user)
        if reply is design.SheetPlan:
            return None
        if reply is Order:
            return Order(kind="table of real items from the web", questions=["What is your budget?"], assumptions="")
        if reply is Interview:
            return Interview(questions=["What is your budget?", "Where do you work?", "Do taxes matter to you?"])
        if reply is ResearchOrder:
            return ORDER
        if reply is Choice:
            return Choice(ways=[])
        if reply is Tie:
            return Tie(leans_on="", goes_on=False)
        if reply is TheirWish:
            return TheirWish(request=user.split("THEY SAY: ")[1], perfect="", files=[], first="offers", target="", does_everything=True)
        raise AssertionError(reply)

    def converse(self, messages: Any, cancelled: Any, on_text: Any) -> str:
        self.system = messages[0]["content"]
        on_text("The first has a garden. ")
        return "x"

    def warm_up(self) -> None: ...


@pytest.fixture
def douglas(tmp_path: Path, desktop: FakeDesktop, driver: FakeInput, monkeypatch: pytest.MonkeyPatch) -> Any:
    mind = Mind()
    agent = main.Agent(mind, desktop, EpisodicMemory(tmp_path / "m.db"), driver, MONITORS,  # type: ignore[arg-type]
                       FakeOverlay(), lambda: make_frame(desktop), lambda: ())  # type: ignore[arg-type]
    reminders, now = Reminders(tmp_path / "r.json", lambda: NOW), [NOW]
    monkeypatch.setattr(reminders, "watch", lambda *a: None)
    agent.enable_talk(Conversation(Facts(tmp_path / "me.txt"), lambda: NOW), reminders, Watches(tmp_path / "w.json", lambda: now[0]))
    agent.learner = SimpleNamespace(prepare=lambda goal: False)  # type: ignore[assignment]
    spoken: list[str] = []
    agent.speaker = spoken.append
    answers: list[str] = []
    shown: list[Path] = []
    result = [finds(house(1), house(2))]
    monkeypatch.setattr(agent, "_ask_user", lambda question: answers.pop(0) if answers else "")
    monkeypatch.setattr(agent, "_search_web", lambda plan: result[0])
    planned: list[str] = []
    monkeypatch.setattr(agent, "_gather", lambda goal, known="": (planned.append(goal), (ORDER, result[0]))[1])
    monkeypatch.setitem(config.__dict__, "WORKSPACE_DIR", tmp_path / "ws")
    monkeypatch.setattr(agent, "_show_file", shown.append)
    monkeypatch.setattr(main, "documents_folder", lambda: tmp_path / "Douglas")
    return SimpleNamespace(agent=agent, mind=mind, spoken=spoken, answers=answers, shown=shown, result=result, now=now, planned=planned)


def test_from_wishes_over_finds_to_the_chosen_solutions(douglas: Any) -> None:
    douglas.answers += ["900 thousand francs", "In Basel", "Yes, very much", "Which one has a garden?", "A spreadsheet, and keep watching every day", "nothing"]
    assert douglas.agent.run_task("Find me the 10 best deals for a house") == "done"
    plan = douglas.planned[0]
    assert "900 thousand" in plan and "In Basel" in plan and "very much" in plan
    said = " ".join(douglas.spoken)
    assert "What is your budget?" in said and "The best one: House 1" in said and "Shall I put it all into a spreadsheet" in said
    assert "The first has a garden." in said and "House 1, Riehen" in douglas.mind.system  # it knows its finds
    assert [p.suffix for p in douglas.shown] == [".xlsx"] and "I will look again once a day" in said
    assert len(douglas.agent.watches.all()) == 1


def test_go_skips_the_questions_and_stop_ends_it(douglas: Any) -> None:
    douglas.answers += ["go", "a report"]
    douglas.agent.run_task("Find me the 10 best deals for a house")
    assert sum("Where do you work" in s for s in douglas.spoken) == 0 and douglas.shown[0].suffix == ".docx"
    douglas.answers += ["stop"]
    assert douglas.agent.run_task("Find me the 10 best deals for a house") == "cancelled"


def test_news_wait_until_the_user_is_back(douglas: Any) -> None:
    douglas.agent.watches.add("a house", finds(house(1)), 24)
    douglas.now[0] = NOW + timedelta(hours=30)
    douglas.agent.watch_when_away(lambda: 5.0)
    assert not douglas.agent._news  # the user is working, so nothing happens
    douglas.agent.watch_when_away(lambda: 600.0)
    assert douglas.agent._news and not douglas.spoken
    douglas.agent.watch_when_away(lambda: 3.0)
    assert "something new for Houses near Basel. House 2" in douglas.spoken[-1] and not douglas.agent._news


def test_without_connection_it_tries_again_later(douglas: Any) -> None:
    douglas.agent.watches.add("a house", finds(house(1)), 24)
    douglas.now[0] = NOW + timedelta(hours=30)
    douglas.result[0] = None
    douglas.agent.watch_when_away(lambda: 600.0)
    assert not douglas.agent._news and douglas.agent.watches.due() is None
    douglas.now[0] += timedelta(hours=3)
    assert douglas.agent.watches.due() is not None


def test_watching_can_be_ended_by_voice(douglas: Any) -> None:
    douglas.agent.watches.add("a house", finds(house(1)), 24)
    douglas.agent.run_task("What are you watching?")
    assert "Houses near Basel, once a day" in douglas.spoken[-1]
    douglas.agent.run_task("Stop watching the houses")
    assert not douglas.agent.watches.all() and "no longer watch" in douglas.spoken[-1]
