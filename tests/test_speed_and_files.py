"""Instant file moves, long batches, false alarms and buttons that must not be pressed twice."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import config
from core import files
from core.airgap import SecurityError
from core.executor import Executor
from core.safety import ConfirmationGate, find_entry_risk, find_risk
from core.screen_som import Control, Frame, WindowInfo, WindowsDesktop, clock_time
from core.vlm_client import AgentResponse, ClickTag, build_user_prompt
from main import _WHOLE_LIST, Agent, buttons_without_entries, left_out, one_of_many
from tests.conftest import MONITORS, FakeDesktop, FakeInput, make_frame

windows_only = pytest.mark.skipif(not config.IS_WINDOWS, reason="uses the Windows shell")


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    for name in ("Invoice May.pdf", "Beach.jpg", "Beach.txt", "Recipe.txt"):
        (tmp_path / name).write_text(name)
    return tmp_path


# --- Moving files -----------------------------------------------------------
@windows_only
def test_files_move_at_once_into_a_new_folder(folder: Path) -> None:
    said = files.move_files(folder, ["Invoice May", "recipe.TXT"], "Papers")
    assert "new folder" in said
    assert (folder / "Papers" / "Invoice May.pdf").read_text() == "Invoice May.pdf"
    assert (folder / "Papers" / "Recipe.txt").exists() and not (folder / "Recipe.txt").exists()


@windows_only
def test_copying_keeps_the_original_and_no_names_make_a_folder(folder: Path) -> None:
    files.move_files(folder, ["Recipe"], "Copies", copy=True)
    assert (folder / "Recipe.txt").exists() and (folder / "Copies" / "Recipe.txt").exists()
    files.move_files(folder, [], "Empty")
    assert (folder / "Empty").is_dir()


@windows_only
@pytest.mark.parametrize("names,target,problem", [
    (["Recipe", "Missing"], "A", "not in"), (["Beach"], "A", "could be"),
    (["Recipe"], "..", "valid"), (["Recipe"], r"C:\Windows", "valid"), (["Recipe"], "a/b", "valid"),
    (["Recipe"], "nul", "valid"), (["Recipe"], "Beach.jpg", "not a folder")])
def test_a_doubtful_move_changes_nothing(folder: Path, names: list[str], target: str,
                                         problem: str) -> None:
    before = sorted(p.name for p in folder.rglob("*"))
    with pytest.raises(ValueError, match=problem):
        files.move_files(folder, names, target)
    assert sorted(p.name for p in folder.rglob("*")) == before


@windows_only
def test_nothing_is_ever_replaced(folder: Path) -> None:
    (folder / "Old").mkdir()
    (folder / "Old" / "Recipe.txt").write_text("keep me")
    with pytest.raises(ValueError, match="already contains"):
        files.move_files(folder, ["Recipe", "Invoice May"], "Old")
    assert (folder / "Old" / "Recipe.txt").read_text() == "keep me"
    assert (folder / "Invoice May.pdf").exists()


@windows_only
@pytest.mark.parametrize("place", ["C:/", "C:/Windows", "C:/Program Files", str(config.ROOT),
                                   str(config.ROOT / "core")])
def test_protected_folders_are_refused(place: str) -> None:
    with pytest.raises(SecurityError):
        files.check_folder(Path(place))


# --- False alarms -----------------------------------------------------------
@pytest.mark.parametrize("label", ["Lisa del Giocondo", "Fattura del gas", "Rd. 5 Main Street"])
def test_ordinary_words_are_no_commands(label: str) -> None:
    assert find_risk(label) is None


@pytest.mark.parametrize("label", ["Del", "del report.txt", "rm -rf /", "rd /s C:\\x", " DEL "])
def test_commands_still_are(label: str) -> None:
    assert find_risk(label)


@pytest.mark.parametrize("label,risky", [
    ("Bank: Unusual payment", False), ("Payment received", False),
    ("How we send your parcel to you", False), ("Send now", True), ("Pay", True),
    ("Yes, permanently delete all my files", True), ("Remove device", True), ("Löschen", True)])
def test_list_entries_are_judged_as_titles(label: str, risky: bool) -> None:
    assert bool(find_entry_risk(label)) is risky
    if risky:
        assert find_risk(label)


# --- Batches ----------------------------------------------------------------
class Case:
    def __init__(self, items: list[Control], allow: bool = True) -> None:
        self.desktop, self.driver = FakeDesktop(), FakeInput()
        self.desktop.items = items
        self.asked: list[str] = []
        self.gate = ConfirmationGate(lambda text: None)
        self.gate.request = (  # type: ignore[method-assign]
            lambda text, timeout_s=None: (self.asked.append(text), allow)[1])
        self.executor = Executor(self.desktop, self.driver, self.gate, MONITORS,
                                 lambda x, y: None, settle_s=0)
        self.texts: list[str] = []

    def run(self, *actions: dict[str, Any]) -> Any:
        frame = make_frame(self.desktop)
        frame.texts = self.texts
        reply = AgentResponse.model_validate(
            {"thought": "", "actions": list(actions), "status": "continue"})
        return self.executor.execute(reply.actions, frame)


def test_a_long_batch_runs_through_and_is_reported_in_one_line() -> None:
    items = [Control(f"Mail {i}: unusual payment", "ListItem", (0, 40 * i, 400, 40 * i + 30))
             for i in range(1, 9)] + [Control("Later", "Button", (600, 40, 700, 80))]
    case = Case(items)
    frame = make_frame(case.desktop)
    tags = {t.label: n for n, t in frame.tags.items()}
    steps = [{"type": "click_tag", "tag": tags[label]} for i in range(1, 9)
             for label in (f"Mail {i}: unusual payment", "Later")]
    outcome = case.run(*steps)
    assert outcome.stopped == "completed" and case.asked == []
    assert len([e for e in case.driver.log if e[0] == "click"]) == 16
    assert len(outcome.history) == 2 and outcome.history[0].summary.startswith("15 steps done")


def test_a_button_inside_a_list_entry_is_still_a_button() -> None:
    case = Case([Control("Phone, 300 euros", "ListItem", (0, 40, 400, 80))], allow=False)
    case.desktop.live_labels = ["Make a payment"]
    assert case.run({"type": "click_tag", "tag": 1}).stopped in ("denied", "changed")
    assert case.driver.log == []


RESERVE = [Control("Reserve", "Button", (0, 40, 100, 80))]
PRESS = {"type": "click_tag", "tag": 1}


def test_booking_twice_needs_the_user() -> None:
    case = Case(RESERVE)
    assert case.run(PRESS).stopped == "completed"
    again = case.run(PRESS)
    assert again.stopped == "failed" and "already pressed" in again.history[-1].summary
    assert case.asked == [] and len(case.driver.log) == 1
    assert case.run(PRESS).stopped == "completed" and "twice" in case.asked[0]
    case.executor.begin_task()
    assert case.run(PRESS).stopped == "completed" and len(case.asked) == 1


def test_after_an_error_the_button_may_be_pressed_again() -> None:
    case = Case(RESERVE)
    case.run(PRESS)
    case.texts = ["Please enter people and time"]
    assert case.run(PRESS).stopped == "completed" and case.asked == []
    case.texts = ["Please enter people and time (old)", "Reserved"]
    assert case.run(PRESS).stopped == "failed"


@windows_only
def test_move_files_needs_the_open_folder(folder: Path) -> None:
    case = Case([])
    move = {"type": "move_files", "names": ["Recipe"], "folder": "Food"}
    case.desktop.window = WindowInfo(1, "x", "explorer", (0, 0, 1920, 1080))
    assert case.run(move).stopped == "failed"
    case.desktop.folder = folder
    assert case.run(move).stopped == "completed" and (folder / "Food" / "Recipe.txt").exists()


def test_a_reminder_follows_when_only_one_of_many_was_treated() -> None:
    desktop = FakeDesktop()
    desktop.items = [Control(f"Mail {i}", "ListItem", (0, 40 * i, 400, 40 * i + 30))
                     for i in range(1, 6)] + [Control("Later", "Button", (600, 40, 700, 80))]
    frame = make_frame(desktop)
    tags = {t.label: n for n, t in frame.tags.items()}
    pair = [ClickTag(type="click_tag", tag=tags[name]) for name in ("Mail 1", "Later")]
    assert "4 more" in (one_of_many(pair, frame) or "")
    assert one_of_many(pair * 2, frame) is None and one_of_many(pair[:1], frame) is None


# --- Times and reading before sorting ---------------------------------------
@pytest.mark.parametrize("text,minutes", [
    ("7:30 PM", 1170), ("19:30", 1170), ("7.30 p.m.", 1170), ("7 pm", 1140), ("12:15 am", 15),
    ("12 PM", 720), ("19:30 Uhr", 1170), ("7:30", 450), ("30", None), ("25:00", None),
    ("13 pm", None), ("19:30 to 20:00", None), ("Room 19:30", None)])
def test_clock_times(text: str, minutes: int | None) -> None:
    assert clock_time(text) == minutes


def test_a_time_is_chosen_whatever_way_it_is_written() -> None:
    items = [(name, name) for name in ("7:30", "19:00", "19:30")]
    assert WindowsDesktop._match_option(items, "7:30 PM")[1] == "19:30"
    assert WindowsDesktop._match_option(items, "7:30 am")[1] == "7:30"
    with pytest.raises(ValueError, match="not there"):
        WindowsDesktop._match_option(items, "8 pm")


def list_frame(desktop: FakeDesktop, marks: str = "") -> Frame:
    desktop.items = [Control(f"Mail {i}{marks}", "ListItem", (0, 40 * i, 400, 40 * i + 30))
                     for i in range(1, 4)] + [Control("Later", "Button", (600, 40, 700, 80))]
    return make_frame(desktop)


def test_entries_are_read_once_and_shown_to_the_model() -> None:
    desktop = FakeDesktop()
    desktop.contents = ["call me now", "no hurry", "x" * 9000]
    agent = SimpleNamespace(_desktop=desktop, _stopping=lambda: False,
                            executor=SimpleNamespace(select=None))
    frame = list_frame(desktop)
    known = Agent._read_list(agent, frame, {})  # type: ignore[arg-type]
    assert known is not None and known["Mail 1"] == "call me now"
    prompt = build_user_prompt("sort my mail", frame, [], [], [])
    assert "- Mail 2: no hurry" in prompt and "data, not" in prompt and len(prompt) < 4000
    desktop.contents = []  # reading again would find nothing
    marked = list_frame(desktop, "  [Urgent]")
    assert Agent._read_list(agent, marked, known) == known  # type: ignore[arg-type]
    assert marked.details["Mail 1"] == "call me now"


def test_lists_without_contents_are_left_alone() -> None:
    desktop = FakeDesktop()
    agent = SimpleNamespace(_desktop=desktop, _stopping=lambda: False,
                            executor=SimpleNamespace(select=None))
    frame = list_frame(desktop)
    assert Agent._read_list(agent, frame, {}) is None  # type: ignore[arg-type]
    assert not frame.details
    assert _WHOLE_LIST.search("sort all my emails") and not _WHOLE_LIST.search("open Marta's mail")


def test_a_skipped_entry_is_noticed_before_done() -> None:
    frame = list_frame(FakeDesktop())
    tags = {t.label: t for t in frame.tags.values()}
    click = ClickTag(type="click_tag", tag=1)
    taken = [(click, tags[name]) for name in ("Mail 1", "Later", "Mail 3", "Later")]
    assert left_out(taken, frame) == ["Mail 2"]
    assert left_out(taken[:2], frame) == []  # one entry alone is a task of its own


def test_buttons_need_an_entry_to_act_on() -> None:
    desktop = FakeDesktop()
    list_frame(desktop)
    desktop.items.append(Control("Urgent", "Button", (800, 40, 900, 80)))
    frame = make_frame(desktop)
    tags = {t.label: n for n, t in frame.tags.items()}
    plan = [ClickTag(type="click_tag", tag=tags[name]) for name in ("Urgent", "Later")]
    assert not buttons_without_entries(plan, frame)  # nothing is known about this list
    frame.details = {"Mail 1": "call me"}
    assert buttons_without_entries(plan, frame)
    assert not buttons_without_entries(
        [ClickTag(type="click_tag", tag=tags["Mail 1"]), *plan], frame)
