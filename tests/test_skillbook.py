"""The book of Windows skills: every change is checked, can be taken back, and nothing is done that was not said."""

import json
import re
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from core import skillask, skillbook
from core.apps import InstalledApp
from core.skillbook import BOOK, Ask, Hand, Trouble, grid
from core.winparts import Win

LEFT, MAIN = (-1920, 0, 0, 1032), (0, 0, 1920, 1032)


class FakeParts:
    """A little Windows that does what it is told, or not."""

    def __init__(self) -> None:
        self.wins = {1: Win(1, "chrome", "News - Google Chrome", (100, 100, 900, 700)), 2: Win(2, "winword", "Letter - Word", (200, 200, 1000, 800)),
                     3: Win(3, "excel", "Costs - Excel", (0, 0, 1920, 1032), maximized=True)}
        self.order, self.stubborn, self.smallest = [1, 2, 3], set(), {}  # type: ignore[var-annotated]
        self.state = {"volume": 40, "muted": False, "dark": False, "bright": [50, 60], "bin": (3, 5 * 1024**3), "desk": (1, 1)}
        self.done: list[Any] = []
        self.tops: set[int] = set()

    def windows(self) -> list[Win]:
        return [self.wins[h] for h in self.order if h in self.wins]

    def screens(self) -> list[Any]:
        return [MAIN, LEFT]

    def box(self, handle: int) -> Any:
        return self.wins[handle].box

    def _set(self, handle: int, **change: Any) -> None:
        self.wins[handle] = Win(**{**self.wins[handle].__dict__, **change})

    def show(self, handle: int, how: str) -> None:
        if handle not in self.stubborn:
            self._set(handle, minimized=how == "minimize", maximized=how == "maximize")

    def glide(self, moves: Any, seconds: float = 0.2) -> None:
        for handle, box in moves:
            if handle not in self.stubborn:
                wide = max(box[2] - box[0], self.smallest.get(handle, 0))
                self._set(handle, box=(box[0], box[1], box[0] + wide, box[3]), minimized=False, maximized=False)

    def activate(self, handle: int) -> bool:
        self.order.remove(handle)
        self.order.insert(0, handle)
        return True

    def close(self, handle: int) -> None:
        if handle not in self.stubborn:
            del self.wins[handle]

    def exists(self, handle: int) -> bool:
        return handle in self.wins

    def hangs(self, handle: int) -> bool:
        return False

    def on_top(self, handle: int, on: bool | None = None) -> bool:
        if on is not None:
            (self.tops.add if on else self.tops.discard)(handle)
        return handle in self.tops

    def _state(self, name: str, value: Any = None) -> Any:
        if value is not None:
            self.state[name] = value
        return self.state[name]

    def volume(self, percent: int | None = None) -> int:
        return self._state("volume", percent)

    def muted(self, on: bool | None = None) -> bool:
        return self._state("muted", on)

    def dark(self, on: bool | None = None) -> bool:
        return self._state("dark", on)

    def brightness(self, percent: int | None = None) -> list[int]:
        return self._state("bright", None if percent is None else [percent] * len(self.state["bright"]))

    def bin(self) -> tuple[int, int]:
        return self.state["bin"]

    def empty_bin(self) -> None:
        self.state["bin"] = (0, 0)

    def desktops(self) -> tuple[int, int]:
        return self.state["desk"]

    def keys(self, *names: str) -> None:
        self.done.append(names)
        if names == ("ctrl", "win", "d"):
            self.state["desk"] = (self.state["desk"][0] + 1, self.state["desk"][0] + 1)

    def end(self, how: str) -> None:
        self.done.append(how)

    def memory(self) -> tuple[int, int]:
        return 20 * 1024**3, 32 * 1024**3


class FakeDesk:
    def __init__(self, parts: FakeParts) -> None:
        self.parts, self.started = parts, []

    def installed_apps(self) -> list[InstalledApp]:
        return [InstalledApp("Paint", "p"), InstalledApp("Excel", "x"), InstalledApp("Word", "w"), InstalledApp("Google Chrome", "c")]

    def launch(self, app: InstalledApp) -> None:
        self.started.append(app.name)
        handle = 10 + len(self.started)
        process = {"Paint": "mspaint", "Excel": "excel", "Word": "winword", "Google Chrome": "chrome"}[app.name]
        self.parts.wins[handle] = Win(handle, process, app.name, (50, 50, 650, 450))
        self.parts.order.insert(0, handle)

    def sensitive_rects(self) -> list[Any]:
        return []


@pytest.fixture
def hand(tmp_path: Path) -> Hand:
    parts = FakeParts()
    made = Hand(parts, FakeDesk(parts), lambda question: asked.append(question) or answers.pop(0), lambda: {"home": tmp_path, "downloads": tmp_path}, scenes=tmp_path / "scenes.json")
    asked: list[str] = []
    answers: list[bool] = []
    made.asked, made.answers = asked, answers  # type: ignore[attr-defined]
    return made


def do(hand: Hand, name: str, **ask: Any) -> str:
    return BOOK[name].do(hand, Ask(**ask)).text


# --- Windows ---------------------------------------------------------------------------
def test_windows_go_where_they_are_told_and_back_again(hand: Hand) -> None:
    before = dict(hand.parts.wins)
    assert do(hand, "side_by_side", programs=["Chrome", "Excel"]) == "Chrome and Excel are side by side"
    assert hand.parts.box(1) == (0, 0, 960, 1032) and hand.parts.box(3) == (960, 0, 1920, 1032)
    do(hand, "put", programs=["Word"], where="top right", screen="left screen")
    assert hand.parts.box(2) == (-960, 0, 0, 516)
    do(hand, "put_it_back")
    do(hand, "put_it_back")
    assert hand.parts.wins == before
    with pytest.raises(Trouble, match="nothing to take back"):
        do(hand, "put_it_back")


def test_a_window_that_does_not_move_is_never_called_moved(hand: Hand) -> None:
    hand.parts.stubborn = {1}
    with pytest.raises(Trouble, match="Chrome did not let itself be moved"):
        do(hand, "put", programs=["Chrome"], where="left")
    with pytest.raises(Trouble, match="did not react"):
        do(hand, "maximize", programs=["Chrome"])
    hand.parts.stubborn, hand.parts.smallest = set(), {1: 1200}
    with pytest.raises(Trouble, match="cannot be made that small"):
        do(hand, "put", programs=["Chrome"], where="left")


def test_a_program_that_is_not_open_is_started_first(hand: Hand) -> None:
    assert do(hand, "put", programs=["Paint"], where="right") == "Paint is on the right"
    assert hand.desktop.started == ["Paint"] and hand.parts.box(11) == (960, 0, 1920, 1032)
    with pytest.raises(Trouble, match="Photoshop' is not installed"):
        do(hand, "put", programs=["Photoshop"], where="left")
    with pytest.raises(Trouble, match="not open"):
        do(hand, "minimize", programs=["Notepad"])


@pytest.mark.parametrize("count", range(1, 13))
def test_any_number_of_windows_fills_the_screen_without_overlap(count: int) -> None:
    shares = grid(count)
    assert len(shares) == count and sum((c - a) * (d - b) for a, b, c, d in shares) == pytest.approx(1)


def test_a_scene_is_remembered_without_titles_and_built_up_again(hand: Hand) -> None:
    do(hand, "side_by_side", programs=["Chrome", "Word"])
    assert "Remembered as work" in do(hand, "save_scene", text="my work setup")
    assert "News" not in hand.scenes_file.read_text("utf-8") and "Letter" not in hand.scenes_file.read_text("utf-8")
    place = hand.parts.box(1)
    del hand.parts.wins[1]
    hand.parts._set(2, box=(5, 5, 400, 400))
    assert do(hand, "start_scene", text="work") == "Your work scene is ready"
    assert hand.desktop.started == ["Google Chrome"] and hand.parts.box(11) == place
    with pytest.raises(Trouble, match="no scene called music. There are: work"):
        do(hand, "start_scene", text="music")


# --- Sound, light, looks ------------------------------------------------------------------
def test_sound_and_light_are_read_back(hand: Hand) -> None:
    assert do(hand, "volume", number=30) == "Volume 30" and do(hand, "louder") == "Volume 40" and do(hand, "quieter", number=5) == "Volume 35"
    hand.parts.state["muted"] = True
    assert "the sound is muted" in do(hand, "louder")
    assert do(hand, "brightness", number=70) == "Brightness 70 on 2 screens"
    hand.parts.brightness = lambda percent=None: [50]
    with pytest.raises(Trouble, match="did not change its brightness"):
        do(hand, "brighter")
    hand.parts.brightness = lambda percent=None: []
    with pytest.raises(Trouble, match="buttons on the screen"):
        do(hand, "brighter")
    hand.parts.dark = lambda on=None: False
    with pytest.raises(Trouble, match="did not keep"):
        do(hand, "dark_mode")


def test_desktops_are_counted(hand: Hand) -> None:
    assert "number 2" in do(hand, "new_desktop")
    with pytest.raises(Trouble, match="last desktop"):
        do(hand, "next_desktop")


# --- What cannot be undone -------------------------------------------------------------------
@pytest.mark.parametrize("name", ["empty_bin", "shut_down", "restart", "sign_out", "sleep", "restart_taskbar", "force_close"])
def test_dangerous_skills_ask_and_take_no_for_an_answer(hand: Hand, name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(skillbook.facts, "tool", lambda *a, **k: pytest.fail("done without a yes"))
    hand.answers.append(False)  # type: ignore[attr-defined]
    do(hand, name, programs=["Word"])
    assert len(hand.asked) == 1 and hand.parts.done == [] and hand.parts.bin()[0] == 3  # type: ignore[attr-defined]


def test_with_a_yes_the_bin_is_emptied_and_checked(hand: Hand) -> None:
    hand.answers += [True, True]  # type: ignore[attr-defined]
    hand.parts.empty_bin = lambda: None
    with pytest.raises(Trouble, match="could not be deleted"):
        do(hand, "empty_bin")
    del hand.parts.empty_bin
    assert "5 GB are free again" in do(hand, "empty_bin") and "cannot be undone" in hand.asked[0]  # type: ignore[attr-defined]


def test_downloaded_programs_are_not_started(hand: Hand, tmp_path: Path) -> None:
    (tmp_path / "setup.exe").write_bytes(b"x")
    with pytest.raises(Trouble, match="is a program"):
        do(hand, "open_newest")


# --- Understanding -------------------------------------------------------------------------------
class Chooses:
    def __init__(self, *steps: dict[str, Any], whole: bool = True) -> None:
        self.steps, self.whole, self.asked = steps, whole, 0

    def ask(self, reply: type, system: str, user: str, stop: Any) -> skillask.Plan:
        self.asked += 1
        base = {"programs": [], "where": "", "screen": "", "number": -1, "text": "", "folder": "", "place": "", "to": ""}
        return skillask.Plan(steps=[skillask.Step(**(base | step)) for step in self.steps], whole_request=self.whole)


def understood(goal: str, *steps: dict[str, Any], whole: bool = True) -> Any:
    return skillask.steps_for(Chooses(*steps, whole=whole), goal, lambda: False)  # type: ignore[arg-type]


def test_nothing_is_done_that_was_not_said() -> None:
    assert understood("Put Chrome on the left", {"skill": "put", "programs": ["Chrome"], "where": "left"}) is not None
    assert understood("Put it on the left", {"skill": "put", "programs": ["Excel"], "where": "left"}) is None  # Excel was not named
    assert understood("Make it louder", {"skill": "volume", "number": 80}) is None  # 80 was not said
    assert understood("Volume to half", {"skill": "volume", "number": 50}) is not None
    assert understood("The screen may sleep after two hours", {"skill": "sleep_after", "number": 120}) is not None
    assert understood("Turn off the screen", {"skill": "shut_down"}) is None  # no clear word for that
    assert understood("Close the bin folder", {"skill": "empty_bin"}) is None
    assert understood("Open Excel and type my costs", {"skill": "open_program", "programs": ["Excel"]}, whole=False) is None


def test_the_left_screen_is_not_the_left_half() -> None:
    steps = understood("Chrome on the left screen, Excel on the right screen", {"skill": "put", "programs": ["Chrome"], "where": "left"}, {"skill": "put", "programs": ["Excel"], "where": "right"})
    assert [(a.where, a.screen) for _, a in steps] == [("whole screen", "left screen"), ("whole screen", "right screen")]
    halves = understood("Chrome on the left and Excel on the right", {"skill": "put", "programs": ["Chrome"], "where": "left"})
    assert halves[0][1].where == "left" and halves[0][1].screen == ""


def test_other_requests_do_not_even_reach_the_model() -> None:
    model = Chooses()
    assert skillask.steps_for(model, "Tell me a joke about cats", lambda: False) is None and model.asked == 0  # type: ignore[arg-type]


def test_several_steps_go_on_after_a_problem(hand: Hand) -> None:
    hand.parts.brightness = lambda percent=None: []
    told, problem = skillask.do_all(hand, [("volume", Ask(number=20)), ("brighter", Ask()), ("dark_mode", Ask())])
    assert told.text == "Volume 20. Dark mode is on" and "buttons on the screen" in problem


# --- The book itself --------------------------------------------------------------------------------
def test_every_skill_is_complete_and_in_the_book() -> None:
    book = skillbook.as_book()
    assert len(BOOK) >= 95 and all(entry.say in book and entry.what and entry.chapter in skillbook.CHAPTERS for entry in BOOK.values())
    assert "(text" not in book and len(skillbook.KEYS) > 70 and all(len(pair) == 2 for pair in skillbook.KEYS)


def test_names_of_pages_and_tools_must_be_clear() -> None:
    tools = list(skillbook._TOOLS)
    assert skillbook._named("open the device manager please", tools) == "device manager" and skillbook._named("manager", tools) == ""
    assert skillbook._named("bluetooth settings", list(skillbook.PAGES)) == "bluetooth"


def test_every_shortcut_question_finds_its_keys(hand: Hand) -> None:
    for wish, keys in (("new desktop", "Win plus Ctrl plus D"), ("lock the pc", "Win plus L"), ("undo", "Ctrl plus Z"), ("open the closed tab again", "Ctrl plus Shift plus T"), ("rename a file", "F2")):
        assert do(hand, "shortcut", text=wish).startswith(keys), wish


def test_files_are_found_by_name_kind_and_age(tmp_path: Path) -> None:
    import os
    for name, days in (("Insurance 2026.pdf", 3), ("insurance old.pdf", 400), ("photo.jpg", 1)):
        (tmp_path / name).write_bytes(b"x" * 10)
        os.utime(tmp_path / name, (time.time() - days * 86400,) * 2)
    find = lambda *a: [f.path.name for f in skillbook.facts.search([tmp_path], *a, lambda: False)]  # noqa: E731
    assert find("insurance", "", 0) == ["Insurance 2026.pdf", "insurance old.pdf"] and find("insurance", "documents", 30) == ["Insurance 2026.pdf"]
    assert find("", "pictures", 0) == ["photo.jpg"]


def test_twins_are_the_same_byte_for_byte(tmp_path: Path) -> None:
    (tmp_path / "a.bin").write_bytes(b"a" * 200_000)
    (tmp_path / "b.bin").write_bytes(b"a" * 200_000)
    (tmp_path / "c.bin").write_bytes(b"a" * 199_999 + b"b")
    groups = skillbook.facts.twins([tmp_path], lambda: False)
    assert [sorted(f.path.name for f in g) for g in groups] == [["a.bin", "b.bin"]]


def test_the_agent_does_it_and_says_what_went_wrong(hand: Hand, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import main
    from core.memory import EpisodicMemory
    from tests.conftest import MONITORS, FakeDesktop, FakeInput, FakeOverlay, make_frame
    desktop, overlay = FakeDesktop(), FakeOverlay()
    model = Chooses({"skill": "volume", "number": 20}, {"skill": "minimize", "programs": ["Notepad"]})
    agent = main.Agent(model, desktop, EpisodicMemory(tmp_path / "m.db"), FakeInput(), MONITORS, overlay, lambda: make_frame(desktop), lambda: ())  # type: ignore[arg-type]
    agent.enable_windows(hand)
    said: list[str] = []
    agent.speaker = said.append
    assert agent._windows_skill("Volume to 20 and minimize Notepad") == "done"
    assert overlay.looks[-1] == ("say", "Volume 20. Notepad is not open.") and said == ["Volume 20. Notepad is not open."] and not agent._reading
    assert agent._windows_skill("Tell me a joke") is None


def test_every_skill_with_a_text_tells_the_model_where_the_name_belongs() -> None:
    for entry in BOOK.values():
        if entry.needs == "text":
            assert "(text" in entry.what, entry.name  # or the name gets lost
