"""Opening apps by name, drawing by dragging, and stopping instead of looping."""

from collections.abc import Callable
from typing import Any

import pytest

import config
from core.apps import InstalledApp, app_in_goal, find_app
from core.executor import Executor
from core.safety import ABORT_EVENT
from main import Agent
from tests.conftest import FakeDesktop, FakeInput, make_frame
from tests.test_upgrades import (  # noqa: F401  (build, screen and _fast are fixtures)
    TYPE, Screen, ScriptedModel, _fast, build, chunk, executor, screen,
)

INSTALLED = [InstalledApp(name, f"{index}!App") for index, name in enumerate([
    "Paint", "Paint 3D", "Google Chrome", "File Explorer", "Word", "Excel", "Calculator",
    "Adobe Photoshop 2025", "Visual Studio Code", "Map Editor", "Registry Editor",
    "Uninstall Paint Studio"])] + [InstalledApp("Photo Tips", "https://example.org/tips"),
                                   InstalledApp("Krita Manual", r"C:\k\manual.html")]


def open_app(name: str) -> dict[str, Any]:
    return {"type": "open_app", "app": name}


# --- Finding ----------------------------------------------------------------
@pytest.mark.parametrize("wanted,found", [
    ("Paint", "Paint"), ("paint", "Paint"), ("Microsoft Paint", "Paint"), ("mspaint", "Paint"),
    ("mspaint.exe", "Paint"), ("the paint app", "Paint"), ("chrome", "Google Chrome"),
    ("Adobe Photoshop", "Adobe Photoshop 2025"), ("photoshop", "Adobe Photoshop 2025"),
    ("explorer", "File Explorer"), ("Microsoft Word", "Word"), ("calc", "Calculator")])
def test_find_app(wanted: str, found: str) -> None:
    assert find_app(wanted, INSTALLED).name == found


@pytest.mark.parametrize("wanted,message", [
    ("Blender", "not installed"), ("editor", "several.*Map Editor, Registry Editor"),
    ("Photo Tips", "not installed"), ("Krita Manual", "not installed"),
    ("Paint Studio", "Paint"), ("", "not installed")])
def test_unclear_or_missing_apps_are_not_guessed(wanted: str, message: str) -> None:
    if wanted == "Paint Studio":  # must never pick the uninstaller
        assert "Uninstall" not in find_app(wanted, INSTALLED).name
        return
    with pytest.raises(ValueError, match=message):
        find_app(wanted, INSTALLED)


@pytest.mark.parametrize("goal,found", [
    ("open paint and draw a christmas tree", "Paint"), ("draw a tree in Paint", "Paint"),
    ("open paint 3d", "Paint 3D"), ("open Google Chrome and find Taormina", "Google Chrome"),
    ("use chrome to find it, then write it in word", "Google Chrome"),
    ("crop it in adobe photoshop", "Adobe Photoshop 2025"), ("open microsoft word", "Word"),
    ("write a word about excel", None), ("paint the wall", None), ("open photo tips", None),
    ("open blender", None), ("tidy up", None),
    ("copy it to the paint folder", None)])
def test_app_in_goal(goal: str, found: str | None) -> None:
    assert app_in_goal(goal, INSTALLED) == found


# --- Opening ----------------------------------------------------------------
def test_opens_a_closed_app_and_looks_before_typing(
        executor: Executor, driver: FakeInput, desktop: FakeDesktop) -> None:
    outcome = executor.execute(chunk(open_app("mspaint"), TYPE).actions, make_frame(desktop))
    assert desktop.launched == ["Paint"]
    assert "opened Paint" in outcome.history[0].summary
    assert outcome.stopped == "changed" and driver.log == []


def test_switches_instead_of_starting_twice(executor: Executor, desktop: FakeDesktop) -> None:
    outcome = executor.execute(chunk(open_app("obsidian")).actions, make_frame(desktop))
    assert outcome.stopped == "completed" and desktop.launched == []
    assert desktop.window.process == "obsidian"


def test_slow_start_tells_the_model_to_wait(
        executor: Executor, desktop: FakeDesktop, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "APP_START_TIMEOUT_S", 0.5)
    desktop.starts = False
    outcome = executor.execute(chunk(open_app("paint")).actions, make_frame(desktop))
    assert "wait instead" in outcome.history[-1].summary


def test_missing_and_private_apps_are_refused(executor: Executor, desktop: FakeDesktop) -> None:
    for name, reason in [("Blender", "not installed"), ("Bitwarden", "private list")]:
        outcome = executor.execute(chunk(open_app(name)).actions, make_frame(desktop))
        assert outcome.stopped == "failed" and reason in outcome.history[-1].summary
    assert desktop.launched == []


@pytest.mark.parametrize("name", ["PowerShell", "Uninstall Nox"])
def test_risky_programs_ask_first(name: str, executor: Executor, desktop: FakeDesktop,
                                  monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []
    monkeypatch.setattr(executor._gate, "request",
                        lambda text, timeout_s=None: asked.append(text) or False)
    outcome = executor.execute(chunk(open_app(name)).actions, make_frame(desktop))
    assert outcome.stopped == "denied" and len(asked) == 1 and desktop.launched == []
    assert "would ask first" in executor.preview(
        chunk(open_app(name)).actions, make_frame(desktop))[0]


def test_named_app_is_open_before_the_model_is_asked(
        build: Callable[..., Agent], desktop: FakeDesktop) -> None:  # noqa: F811
    model = ScriptedModel(chunk(status="done"))
    assert build(model).run_task("open paint and look") == "done"
    assert desktop.launched == ["Paint"] and "opened Paint" in model.histories[0][0]


def test_dry_run_opens_nothing(
        build: Callable[..., Agent], desktop: FakeDesktop,  # noqa: F811
        capsys: pytest.CaptureFixture[str]) -> None:
    assert build(ScriptedModel(), dry_run=True).run_task("open paint") == "previewed"
    assert desktop.launched == [] and "open Paint" in capsys.readouterr().out


def test_start_menu_detour_is_refused_unless_asked_for(
        build: Callable[..., Agent], driver: FakeInput) -> None:  # noqa: F811
    win = chunk({"type": "press_key", "key": "win"})
    model = ScriptedModel(win, chunk(status="done"))
    build(model).run_task("write a letter")
    assert driver.log == [] and "use open_app" in model.histories[1][0]
    build(ScriptedModel(win, chunk(status="done"))).run_task("open the start menu")
    assert driver.log == [("press", "win")]


# --- Dragging ---------------------------------------------------------------
LINE = {"type": "drag", "path": [[500, 200], [400, 500], [600, 500], [500, 200]]}


def test_drag_follows_every_point(
        executor: Executor, driver: FakeInput, desktop: FakeDesktop) -> None:
    executor.execute(chunk(LINE).actions, make_frame(desktop))
    assert driver.log[0][0] == "drag" and len(driver.log[0]) == 5


def test_drag_is_confined_and_asks_where_it_could_move_files(
        executor: Executor, driver: FakeInput, desktop: FakeDesktop,
        monkeypatch: pytest.MonkeyPatch) -> None:
    from dataclasses import replace

    monkeypatch.setattr(executor._gate, "request", lambda text, timeout_s=None: False)
    full = desktop.window
    desktop.window = replace(full, rect=(0, 0, 900, 1080))
    assert executor.execute(chunk(LINE).actions, make_frame(desktop)).stopped == "failed"
    desktop.window = replace(full, process="explorer")
    assert executor.execute(chunk(LINE).actions, make_frame(desktop)).stopped == "denied"
    desktop.window = full
    desktop.live_labels = ["Deleted items", "Delete"]
    assert executor.execute(chunk(LINE).actions, make_frame(desktop)).stopped == "denied"
    assert driver.log == []


def test_drag_releases_the_button_when_stopped() -> None:
    from core.executor import SystemInput

    class Gui:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def moveTo(self, x: int, y: int) -> None:
            self.calls.append("move")

        def mouseDown(self) -> None:
            self.calls.append("down")

        def mouseUp(self) -> None:
            self.calls.append("up")

    driver = SystemInput.__new__(SystemInput)
    driver._gui = Gui()
    driver._glide = driver._gui.moveTo  # type: ignore[method-assign]

    def stop() -> None:
        raise RuntimeError("stop")

    with pytest.raises(RuntimeError):
        driver.drag([(0, 0), (100, 100)], stop)
    assert driver._gui.calls == ["move", "down", "up"]


# --- Loops ------------------------------------------------------------------
Build = Callable[..., Agent]


def click(x: int) -> dict[str, Any]:
    return {"type": "click_xy", "x": x, "y": 500, "target": "Paint"}


def test_same_try_is_warned_then_stopped(build: Build) -> None:  # noqa: F811
    model = ScriptedModel(*[chunk(click(500)) for _ in range(10)])
    assert build(model).run_task("open paint") == "stuck"
    assert len(model.histories) == 3
    assert any("WARNING" in line for line in model.histories[2])


def test_varied_clicks_that_achieve_nothing_are_stopped(
        build: Build, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(config, "LOOP_FAILURES", 99)  # test this rule on its own
    model = ScriptedModel(*[chunk(click(300 + i * 20)) for i in range(20)])
    assert build(model).run_task("open paint") == "stuck"
    assert len(model.histories) == config.LOOP_SEEN_SCREENS + 1


def test_opening_and_closing_a_menu_forever_is_stopped(
        build: Build, screen: Screen, driver: FakeInput) -> None:  # noqa: F811
    press = driver.press

    def toggle(key: str) -> None:
        press(key)
        screen.value = 1 - screen.value

    driver.press = toggle  # type: ignore[method-assign]
    model = ScriptedModel(*[chunk({"type": "press_key", "key": "f4"}) for _ in range(20)])
    assert build(model).run_task("open paint") == "stuck"
    assert len(model.histories) <= 6


def test_failures_with_small_changes_in_between_are_stopped(
        build: Build, screen: Screen, driver: FakeInput) -> None:  # noqa: F811
    def scroll(clicks: int) -> None:
        screen.value += 1

    driver.scroll = scroll  # type: ignore[method-assign]
    down = {"type": "scroll", "direction": "down", "amount": 1}
    replies = [chunk(click(300 + i * 20)) if i % 2 else chunk(down) for i in range(24)]
    model = ScriptedModel(*replies)
    assert build(model).run_task("read it") == "stuck"
    assert len(model.histories) == 8


def test_progress_and_waiting_are_not_loops(
        build: Build, screen: Screen, driver: FakeInput) -> None:  # noqa: F811
    scroll = driver.scroll

    def move(clicks: int) -> None:
        scroll(clicks)
        screen.value += 1

    driver.scroll = move  # type: ignore[method-assign]
    down = {"type": "scroll", "direction": "down", "amount": 3}
    wait = {"type": "wait", "seconds": 0.1}
    model = ScriptedModel(*[chunk(down) for _ in range(9)], *[chunk(wait) for _ in range(3)],
                          chunk(status="done"))
    assert build(model).run_task("read it all") == "done"
    assert not ABORT_EVENT.is_set()
