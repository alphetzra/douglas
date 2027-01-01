"""Exact screen states, change reports, fields, options and doubts about "done"."""

from collections.abc import Callable
from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest

import config
from core.done_check import doubt, find_dates
from core.executor import Executor
from core.memory import describe_step
from core.screen_som import (
    Control, Frame, KEYPAD_NOTE, LIST_NOTE, NOTHING_SELECTED, ScreenGeometry,
    WindowInfo, WindowsDesktop, build_tags, plain_texts, without_distractions,
)
from core.vlm_client import SetField, build_user_prompt
from main import Agent
from tests.conftest import MONITORS, FakeDesktop, FakeInput, make_frame
from tests.test_upgrades import (  # noqa: F401  (fixtures)
    Screen, ScriptedModel, _fast, build, chunk, executor, screen,
)

Build = Callable[..., Agent]
BOX = (100, 100, 200, 130)


def fill(text: str, tag: int = 1) -> dict[str, Any]:
    return {"type": "set_field", "tag": tag, "text": text}


# --- What the model is told -------------------------------------------------
def test_states_and_texts_reach_the_model(desktop: FakeDesktop) -> None:
    desktop.items = [Control("City", "Edit", BOX, "contains 'Milan'")]
    frame = make_frame(desktop)
    frame.texts = ["Contact saved"]
    prompt = build_user_prompt("g", frame, [], [], [])
    assert "[1] Edit: City (contains 'Milan')" in prompt and "Contact saved" in prompt


def test_changes_and_old_texts(desktop: FakeDesktop) -> None:
    desktop.items = [Control("Dark", "RadioButton", BOX)]
    before = make_frame(desktop)
    before.texts = ["Error: wrong date"]
    desktop.items = [Control("Dark", "RadioButton", BOX, "selected")]
    after = make_frame(desktop)
    after.texts = ["Error: wrong date", "Saved"]
    assert after.changes_since(before) == ["text 'Saved'", "RadioButton 'Dark' is selected"]
    after.mark_old_texts(before)
    assert after.texts == ["Error: wrong date (old)", "Saved"]
    third = make_frame(desktop)
    third.texts = ["Error: wrong date"]
    assert third.changes_since(after) == []  # the mark itself is not a change
    desktop.window = WindowInfo(5, "Other", "other", (0, 0, 9, 9))
    assert "is now in front" in make_frame(desktop).changes_since(after)[0]


def test_texts_hide_secrets_and_repeat_nothing() -> None:
    controls = [Control("Save", "Button", BOX), Control("Save", "Text", BOX),
                Control("password: hunter2secret", "Text", BOX),
                Control("hidden", "Text", (500, 500, 600, 520))]
    texts = plain_texts(controls, [(490, 490, 700, 600)])
    assert len(texts) == 1 and "hunter2" not in texts[0]


def test_number_pads_and_scroll_parts_are_replaced_by_advice() -> None:
    digits = "Zero One Two Three Four Five Six Seven Eight Nine".split()
    kept, notes = without_distractions(
        [Control(d, "Button", BOX) for d in digits] + [Control("Equals", "Button", BOX)])
    assert [c.label for c in kept] == ["Equals"] and notes == [KEYPAD_NOTE]
    kept, notes = without_distractions([Control("Page down", "Button", BOX),
                                        Control("Rome", "ListItem", BOX)])
    assert [c.label for c in kept] == ["Rome"] and notes == [LIST_NOTE, NOTHING_SELECTED]


def test_only_fields_being_edited_inside_a_list_are_kept() -> None:
    row = Control("report", "ListItem", (0, 0, 900, 40), "selected")
    kept, _ = without_distractions([row, Control("Name", "Edit", (10, 5, 200, 35)),
                                    Control("New", "Edit", (210, 5, 400, 35), "focused")])
    assert [c.label for c in kept] == ["report", "New"]


class Element:
    def __init__(self, **values: Any) -> None:
        self.values = values

    def GetCachedPropertyValue(self, number: int) -> Any:
        names = {30043: "has", 30045: "value", 30019: "password", 30008: "focus",
                 30086: "toggle", 30079: "selected",
                 30070: "expanded"}
        return self.values.get(names[number])


@pytest.mark.parametrize("role,values,state", [
    ("Edit", {"has": True, "value": "abc"}, "contains 'abc'"),
    ("Edit", {"has": True, "value": "", "focus": True}, "empty, focused"),
    ("Edit", {"has": True, "value": "hunter2", "password": True}, "password, content hidden"),
    ("CheckBox", {"toggle": 1}, "on"), ("CheckBox", {"toggle": 0}, "off"),
    ("TreeItem", {"expanded": 0}, "collapsed, has more inside"),
    ("ListItem", {"selected": True}, "selected"), ("Button", {"toggle": 2}, "")])
def test_state_words(role: str, values: dict[str, Any], state: str) -> None:
    desktop = WindowsDesktop.__new__(WindowsDesktop)
    assert desktop._state(Element(**values), role) == state


# --- Acting -----------------------------------------------------------------
def test_set_field_replaces_and_reads_back(
        executor: Executor, driver: FakeInput, desktop: FakeDesktop) -> None:
    outcome = executor.execute(chunk(fill("new")).actions, make_frame(desktop))
    assert [e[0] for e in driver.log] == ["click", "hotkey", "type"]
    assert outcome.stopped == "completed"
    desktop.field = "oldnew"
    outcome = executor.execute(chunk(fill("new")).actions, make_frame(desktop))
    assert outcome.stopped == "no_effect" and "'oldnew'" in outcome.history[-1].summary


def test_set_field_skips_what_is_already_right_and_refuses_buttons(
        executor: Executor, driver: FakeInput, desktop: FakeDesktop) -> None:
    desktop.field = "new"
    outcome = executor.execute(chunk(fill("new")).actions, make_frame(desktop))
    assert driver.log == [] and "already contains" in outcome.history[0].summary
    outcome = executor.execute(chunk(fill("x", tag=2)).actions, make_frame(desktop))
    assert outcome.stopped == "failed" and driver.log == []


def test_set_checkbox_never_toggles_blindly(
        executor: Executor, driver: FakeInput, desktop: FakeDesktop) -> None:
    desktop.items = [Control("News", "CheckBox", BOX, "on"), Control("Go", "Button", (1, 1, 50, 30))]
    frame = make_frame(desktop)
    tags = {tag.label: number for number, tag in frame.tags.items()}

    def switch(label: str, on: bool) -> Any:
        return executor.execute(chunk(
            {"type": "set_checkbox", "tag": tags[label], "on": on}).actions, frame)

    assert "already on" in switch("News", True).history[0].summary and driver.log == []
    switch("News", False)
    assert len(driver.log) == 1
    assert switch("Go", True).stopped == "failed"


@pytest.mark.parametrize("text,allowed", [("Photos", False), ("example.org", False),
                                          (r"\\\\server\\share", False), (r"C:\Users", True)])
def test_explorer_address_bar_takes_only_paths(
        text: str, allowed: bool, executor: Executor, driver: FakeInput,
        desktop: FakeDesktop) -> None:
    desktop.window = WindowInfo(3, "work", "explorer", (0, 0, 1920, 1080))
    desktop.items = [Control("Address Bar", "Edit", BOX)]
    desktop.focused = ["Address Bar"]
    for step in (fill(text), {"type": "type_text", "text": text}):
        driver.log.clear()
        outcome = executor.execute(chunk(step).actions, make_frame(desktop))
        assert (outcome.stopped != "failed") is allowed and bool(driver.log) is allowed


@pytest.mark.parametrize("label,text,allowed", [
    ("report", "summary.txt", False), ("report", "summary", True),
    ("report.txt", "summary.txt", True), ("New folder", "site.old", True),
    ("Search work", "summary.txt", True), ("report", "version 1.2", True)])
def test_hidden_file_endings_are_not_typed(
        label: str, text: str, allowed: bool, executor: Executor, driver: FakeInput,
        desktop: FakeDesktop) -> None:
    desktop.window = WindowInfo(3, "work", "explorer", (0, 0, 1920, 1080))
    desktop.items = [Control(label, "Edit", BOX)]
    desktop.focused = [label]
    for step in (fill(text), {"type": "type_text", "text": text}):
        driver.log.clear()
        outcome = executor.execute(chunk(step).actions, make_frame(desktop))
        assert (outcome.stopped != "failed") is allowed and bool(driver.log) is allowed


def test_a_finished_file_name_only_needs_enter(
        executor: Executor, desktop: FakeDesktop) -> None:
    desktop.window = WindowInfo(3, "work", "explorer", (0, 0, 1920, 1080))
    desktop.items = [Control("summary", "Edit", BOX)]
    outcome = executor.execute(chunk(fill("summary.txt")).actions, make_frame(desktop))
    assert "press_key enter now" in outcome.history[-1].summary


def test_the_address_bar_is_focused_by_shortcut(
        executor: Executor, driver: FakeInput, desktop: FakeDesktop) -> None:
    desktop.window = WindowInfo(3, "work", "explorer", (0, 0, 1920, 1080))
    desktop.items = [Control("Address Bar", "Edit", BOX)]
    executor.execute(chunk({"type": "click_tag", "tag": 1}).actions, make_frame(desktop))
    assert driver.log == [("hotkey", "ctrl", "l")]


def test_a_folded_tree_entry_is_opened(
        executor: Executor, driver: FakeInput, desktop: FakeDesktop) -> None:
    desktop.items = [Control("Privacy", "TreeItem", BOX, "collapsed, has more inside")]
    executor.execute(chunk({"type": "click_tag", "tag": 1}).actions, make_frame(desktop))
    assert driver.log[0][-1] == 2


def test_pasting_waits_until_the_folder_is_really_open(
        executor: Executor, driver: FakeInput, desktop: FakeDesktop,
        screen: Screen) -> None:  # noqa: F811
    from dataclasses import replace

    desktop.window = WindowInfo(3, "work", "explorer", (0, 0, 1920, 1080))
    desktop.items = [Control("Photos", "ListItem", BOX)]
    paste = {"type": "hotkey", "keys": ["ctrl", "v"]}
    monkey = driver.is_key
    driver.is_key = lambda key: key == "v" or monkey(key)  # type: ignore[method-assign]
    click = driver.click

    def selecting(x: int, y: int, count: int) -> None:
        click(x, y, count)
        screen.value += 1

    driver.click = selecting  # type: ignore[method-assign]
    outcome = executor.execute(chunk({"type": "click_tag", "tag": 1}, paste).actions,
                               make_frame(desktop))
    assert outcome.stopped == "failed" and "only selected" in outcome.history[-1].summary

    def opening(x: int, y: int, count: int) -> None:
        selecting(x, y, count)
        desktop.window = replace(desktop.window, title="Photos")

    driver.click = opening  # type: ignore[method-assign]
    outcome = executor.execute(chunk({"type": "double_click_tag", "tag": 1}, paste).actions,
                               make_frame(desktop))
    assert outcome.stopped == "changed" and "NOT done" in outcome.history[-1].summary
    assert not any(entry[0] == "hotkey" for entry in driver.log)


def test_the_paste_button_is_questioned_once(
        executor: Executor, driver: FakeInput, desktop: FakeDesktop) -> None:
    desktop.window = WindowInfo(3, "work", "explorer", (0, 0, 1920, 1080))
    desktop.items = [Control("Photos", "ListItem", BOX, "selected"),
                     Control("Paste", "Button", (300, 10, 360, 40))]
    frame = make_frame(desktop)
    button = next(n for n, tag in frame.tags.items() if tag.label == "Paste")
    paste = chunk({"type": "click_tag", "tag": button}).actions
    assert executor.execute(paste, frame).stopped == "failed" and driver.log == []
    executor.execute(paste, frame)  # a copy in the same folder stays possible
    assert len(driver.log) == 1


def test_choose_lists_the_options_and_asks_for_risky_ones(
        executor: Executor, desktop: FakeDesktop, monkeypatch: pytest.MonkeyPatch) -> None:
    def choose(option: str) -> Any:
        return executor.execute(chunk({"type": "choose", "option": option}).actions,
                                make_frame(desktop))

    assert choose("Italy").stopped == "completed" and desktop.chosen == [("Italy", None)]
    assert "options: Italy" in choose("Spain").history[-1].summary
    monkeypatch.setattr(executor._gate, "request", lambda text, timeout_s=None: False)
    assert choose("Send now").stopped == "denied" and len(desktop.chosen) == 1


@pytest.mark.parametrize("option,found", [
    ("italy", "Italy"), ("Ital", "Italy"), ("Por", None), ("Mars", None)])
def test_match_option(option: str, found: str | None) -> None:
    items = [(1, "Italy"), (2, "Portugal"), (3, "Porto")]
    if found:
        assert WindowsDesktop._match_option(items, option)[1] == found
    else:
        with pytest.raises(ValueError, match="options: "):
            WindowsDesktop._match_option(items, option)


def test_typed_content_is_not_remembered(desktop: FakeDesktop) -> None:
    step = SetField(type="set_field", tag=1, text="private words")
    assert "private" not in str(describe_step(step, make_frame(desktop)))


# --- Doubts about "done" ----------------------------------------------------
def test_find_dates_reads_only_clear_dates() -> None:
    day = {date(2027, 2, 5)}
    for text in ("5 February 2027", "Feb 5, 2027", "the 5th of February 2027", "2027-02-05"):
        assert find_dates(text) == day
    assert find_dates("5/2/2027") == set() and find_dates("31 February 2027") == set()


@pytest.mark.parametrize("texts,wrong", [
    (["2027-05-02"], True), (["2027-02-05"], False), (["2027-05-02", "2027-02-05"], False),
    (["3"], False)])
def test_wrong_date_is_noticed(texts: list[str], wrong: bool, desktop: FakeDesktop) -> None:
    frame = make_frame(desktop)
    steps = [(SetField(type="set_field", tag=1, text=t), frame.tags[1]) for t in texts]
    steps.append((chunk({"type": "press_key", "key": "enter"}).actions[0], None))
    assert (doubt("book for 5 February 2027", steps, frame) is not None) is wrong


def test_an_unconfirmed_file_name_is_noticed(desktop: FakeDesktop) -> None:
    desktop.window = WindowInfo(3, "work", "explorer", (0, 0, 1920, 1080))
    frame = make_frame(desktop)
    typed = (SetField(type="set_field", tag=1, text="summary"), frame.tags[1])
    enter = (chunk({"type": "press_key", "key": "enter"}).actions[0], None)
    assert "press_key enter" in (doubt("rename it", [typed], frame) or "")
    assert doubt("rename it", [typed, enter], frame) is None


def test_done_after_only_filling_a_field_is_questioned_once(
        build: Build, desktop: FakeDesktop) -> None:  # noqa: F811
    done = chunk(status="done")
    model = ScriptedModel(chunk(fill("x")), done, done)
    assert build(model).run_task("fill it") == "done"
    assert "CHECK: the last step only filled in" in model.histories[2][-1]
    model = ScriptedModel(chunk({"type": "press_key", "key": "f4"}), done)
    assert build(model).run_task("go") == "done"  # nothing to doubt, no extra call


def test_giving_up_gets_one_second_look(build: Build) -> None:  # noqa: F811
    press, error = chunk({"type": "press_key", "key": "f4"}), chunk(status="error")
    model = ScriptedModel(press, error, press, chunk(status="done"))
    assert build(model).run_task("go") == "done"
    assert any("Look once more" in line for line in model.histories[2])
    assert build(ScriptedModel(press, error, press, error)).run_task("go") == "error"
    assert build(ScriptedModel(error)).run_task("go") == "error"


def test_a_batch_that_was_cut_off_is_mentioned(
        build: Build, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    press = {"type": "press_key", "key": "f4"}
    model = ScriptedModel(chunk(*[press] * config.MAX_ACTIONS_PER_CHUNK), chunk(status="done"))
    build(model).run_task("go")
    assert any("cut off" in line for line in model.histories[1])


def test_every_step_reports_its_result(build: Build, desktop: FakeDesktop) -> None:  # noqa: F811
    model = ScriptedModel(chunk({"type": "press_key", "key": "f4"}), chunk(status="done"))
    build(model).run_task("go")
    assert model.histories[1][-1] == "RESULT: nothing visible changed"


def test_hidden_endings_are_mentioned_only_in_explorer(
        desktop: FakeDesktop, monkeypatch: pytest.MonkeyPatch) -> None:
    from core import screen_som

    monkeypatch.setattr(screen_som, "endings_hidden", lambda: True)
    for process, expected in (("explorer", True), ("notepad", False)):
        desktop.window = WindowInfo(3, "work", process, (0, 0, 1920, 1080))
        frame = screen_som.ScreenEngine(desktop).capture()
        assert (screen_som.ENDINGS_NOTE in frame.texts) is expected


# --- Asking the user --------------------------------------------------------
def question(text: str) -> Any:
    return chunk(status="ask").model_copy(update={"speech": text})


def test_a_typed_answer_reaches_the_model(build: Build) -> None:  # noqa: F811
    press = chunk({"type": "press_key", "key": "f4"})
    model = ScriptedModel(question("For how many people?"), press, chunk(status="done"))
    agent = build(model)
    agent.ask_in_terminal = lambda: "four"
    assert agent.run_task("reserve a table") == "done"
    assert model.corrections[0] == []
    assert model.corrections[1] == ["You asked: For how many people? The user answered: four"]


def test_a_spoken_answer_is_heard_and_stop_still_stops(
        build: Build, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    import threading

    from tests.test_upgrades import SilentVoice

    for said, result in (("Douglas, four", "done"), ("never mind", "cancelled")):
        model = ScriptedModel(question("How many?"), chunk(status="done"))
        agent = build(model)
        agent.voice = SilentVoice()  # type: ignore[assignment]
        threading.Timer(0.3, agent.utterances.put, [said]).start()
        assert agent.run_task("reserve") == result
        if result == "done":
            assert model.corrections[1][0].endswith("answered: four")


def test_no_answer_is_never_replaced_by_a_guess_and_questions_are_limited(
        build: Build) -> None:  # noqa: F811
    model = ScriptedModel(question("How many?"), chunk(status="error"))
    assert build(model).run_task("reserve") == "error"
    assert "did not answer" in model.histories[1][-1]
    model = ScriptedModel(*[question("And?")] * (config.MAX_QUESTIONS + 1))
    agent = build(model)
    agent.ask_in_terminal = lambda: "yes"
    assert agent.run_task("reserve") == "error" and model.replies == []


def test_an_answered_date_counts_as_wanted(desktop: FakeDesktop) -> None:
    desktop.items = [Control("Date", "Edit", BOX)]
    frame = make_frame(desktop)
    steps = [(SetField(type="set_field", tag=1, text="2027-02-06"), frame.tags[1]),
             (chunk({"type": "press_key", "key": "enter"}).actions[0], None)]
    goal = "move it from 5 February 2027"
    assert doubt(goal, steps, frame) and not doubt(goal + " to 6 February 2027", steps, frame)


@pytest.mark.parametrize("value,told,invented", [
    ("2", "reserve a table for tonight", True), ("19:00", "reserve a table for tonight", True),
    ("2", "reserve a table for two at 20:00", False), ("20:00", "a table at 8 pm", False),
    ("4", "The user answered: four of us, at half past seven", False),
    ("19:30", "The user answered: four of us, at half past seven", False),
    ("19:45", "a table at a quarter to eight", False), ("06", "wake me at 6:45", False),
    ("2027-02-05", "3 tickets for 5 February 2027", False), ("05.02.2027", "5 Feb 2027", False),
    ("2023-12-25", "send Marco the invitation", True),
    ("15 January 2027", "transfer my appointment to another day", True),
    ("2027-01-01", "book it for next Friday", False), ("7", "how many? you decide", False),
    ("+49 171 999-888", "call 49171999888", False), ("Anna Rossi", "add Anna Rossi", False),
    ("Room 5 was cold, so in 2025 we moved to the 3rd floor.", "write a short story", False)])
def test_made_up_numbers_are_noticed(value: str, told: str, invented: bool) -> None:
    from core.grounding import is_invented

    assert is_invented(value, told) is invented


def test_douglas_asks_instead_of_making_up_a_detail(
        build: Build, driver: FakeInput, desktop: FakeDesktop) -> None:  # noqa: F811
    desktop.items = [Control("People", "Edit", BOX, "empty")]
    guess, right = chunk(fill("2")), chunk(fill("4"), {"type": "press_key", "key": "enter"})
    model = ScriptedModel(guess, right, chunk(status="done"))
    agent = build(model)
    said: list[str] = []
    agent.report = lambda text, aloud=False, **look: said.append(text)  # type: ignore[method-assign]
    agent.ask_in_terminal = lambda: "four of us"
    agent.run_task("reserve a table")
    assert "I am missing a detail. What should I enter for People?" in said
    assert ("type", "2") not in driver.log and ("type", "4") in driver.log
    driver.log.clear()
    agent = build(ScriptedModel(guess))
    assert agent.run_task("reserve a table") == "cancelled" and driver.log == []


# --- Crowded windows and lists without end ----------------------------------
def test_buttons_keep_their_number_in_a_crowded_window() -> None:
    dots = [Control("Empty" if i % 2 else f"Tone {i}", "ListItem",
                    (20 * (i % 30), 20 * (i // 30), 20 * (i % 30) + 16, 20 * (i // 30) + 16))
            for i in range(150)]
    last = [Control("OK", "Button", (20, 500, 120, 530)), Control("Code", "Edit", (200, 500, 400, 530))]
    tags, _ = build_tags(dots + last, ScreenGeometry.fit(*MONITORS[0]))
    labels = [tag.label for tag in tags.values()]
    assert len(tags) == config.MAX_TAGS and {"OK", "Code"} <= set(labels)
    assert labels.count("Empty") < 10 and labels.index("Tone 0") < labels.index("OK")


class EndlessElement:
    """A window with a list that always has one more empty box, as in the colours of Paint."""

    CurrentProcessId = 7

    def __init__(self, kind: int, name: str, children: tuple[Any, ...] = (), endless: bool = False
                 ) -> None:
        self.CachedControlType, self.CachedName = kind, name
        self.children, self.endless = children, endless


class EndlessWalker:
    def __init__(self) -> None:
        self.steps = 0

    def GetFirstChildElementBuildCache(self, element: EndlessElement, cache: Any) -> Any:
        self.following = {id(a): b for a, b in zip(element.children, element.children[1:])}
        return EndlessElement(50007, "Empty", (), True) if element.endless and element.children == (
        ) and element.CachedName == "grid" else next(iter(element.children), None)

    def GetNextSiblingElementBuildCache(self, element: EndlessElement, cache: Any) -> Any:
        self.steps += 1
        assert self.steps < 500, "it never stops reading"
        return element if element.endless else self.following.get(id(element))


def test_a_list_without_end_is_left_and_the_rest_still_found() -> None:
    desktop = object.__new__(WindowsDesktop)
    ok = EndlessElement(50000, "OK")
    window = EndlessElement(50033, "", (EndlessElement(50008, "grid", (), True), ok))
    window.children[0].endless = True
    walker = EndlessWalker()
    # The grid itself is not repeated, only its boxes are.
    walker.GetNextSiblingElementBuildCache = lambda e, c: (  # type: ignore[method-assign]
        ok if e is window.children[0] else None if e is ok else e)
    desktop._uia, desktop._cache = SimpleNamespace(ControlViewWalker=walker), None
    desktop._xaml = {7: True}
    assert desktop.find_all(window, (50000,)) == [ok]
    assert len(desktop.find_all(window, (50007,))) <= desktop._MOST_REPEATS + 1


def test_a_field_may_write_a_value_its_own_way() -> None:
    same = Executor._same
    assert same("#3A7BD5", "3a7bd5") and same("1,200", "1200") and same("a  b", "a b")
    assert not same("#000000", "3A7BD5") and not same("Naples", "Napels") and not same("", "5")
