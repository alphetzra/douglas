"""Wake word, effect check, unchanged-screen skipping, dry run and cloud lockout."""

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from PIL import Image, ImageDraw

import config
from audio.duplex_voice import Utterance
from core.airgap import SecurityError
from core.executor import Executor
from core.guides import guides_for
from core.memory import EpisodicMemory
from core.privacy_guard import PrivacyBlocked
from core.safety import ABORT_EVENT, ConfirmationGate
from core.memory import describe_step
from core.screen_som import (
    TASKBAR_ROLE, Control, Fingerprint, Frame, ScreenEngine, ScreenGeometry, WindowInfo,
    build_tags,
)
from core.vlm_client import AgentResponse, VLMClient, VLMError
from main import Agent, after_wake_word, next_goal
from tests.conftest import MONITORS, FakeDesktop, FakeInput, FakeOverlay, make_frame


def chunk(*actions: dict[str, Any], status: str = "continue") -> AgentResponse:
    return AgentResponse.model_validate(
        {"thought": "t", "speech": None, "actions": list(actions), "status": status})


OPEN = {"type": "click_tag", "tag": 3}
TYPE = {"type": "type_text", "text": "x"}
WAIT = {"type": "wait", "seconds": 0.1}


class Screen:
    """A fake screen whose content is a single number."""

    def __init__(self) -> None:
        self.value = 0
        self.reads = 0

    def __call__(self) -> Fingerprint:
        self.reads += 1
        return Fingerprint(1, bytes([self.value * 10 % 256]) * 100)


class ScriptedModel:
    last_stats = None

    def __init__(self, *replies: AgentResponse) -> None:
        self.replies = list(replies)
        self.histories: list[list[str]] = []
        self.corrections: list[list[str]] = []

    def decide(self, goal: str, frame: Frame, history: Any, corrections: Any, memories: Any,
               cancelled: Any, guides: Any = (), knowledge: str = "") -> AgentResponse:
        self.knowledge = knowledge
        self.guides = list(guides)
        self.histories.append([h.summary for h in history])
        self.corrections.append(list(corrections))
        return self.replies.pop(0)

    def vram_warning(self) -> None:
        return None


@pytest.fixture(autouse=True)
def _fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "EFFECT_TIMEOUT_S", 0.1)
    monkeypatch.setattr(config, "UNCHANGED_WAIT_S", 0.5)


@pytest.fixture
def screen() -> Screen:
    return Screen()


@pytest.fixture
def build(desktop: FakeDesktop, driver: FakeInput, screen: Screen, tmp_path: Path
          ) -> Callable[..., Agent]:
    def make(model: ScriptedModel, dry_run: bool = False) -> Agent:
        def capture() -> Frame:
            frame = make_frame(desktop)
            frame.fingerprint = screen()
            return frame

        return Agent(model, desktop, EpisodicMemory(tmp_path / "m.db"),  # type: ignore[arg-type]
                     driver, MONITORS, FakeOverlay(),  # type: ignore[arg-type]
                     capture=capture, fingerprint=screen, dry_run=dry_run)
    return make


# --- Wake word --------------------------------------------------------------
@pytest.mark.parametrize("heard,goal", [
    ("Douglas, open Notepad.", "open Notepad."), ("hey douglas open it", "open it"),
    ("DOUGLAS! Stop", "Stop"), ("Duglas, go", "go"), ("Douglas", ""), ("Douglas.", ""),
    ("open Notepad", None), ("the douglas of a hill", None), ("Douglases are high", None), ("", None)])
def test_wake_word(heard: str, goal: str | None) -> None:
    assert after_wake_word(heard) == goal


class SilentVoice:
    def __init__(self) -> None:
        self.said: list[str] = []

    def say(self, text: str) -> None:
        self.said.append(text)


def test_idle_speech_without_the_name_is_dropped_silently(
        build: Callable[..., Agent], capsys: pytest.CaptureFixture[str]) -> None:
    agent = build(ScriptedModel())
    agent.voice = SilentVoice()  # type: ignore[assignment]
    for text in ("delete all my files", "Douglas, open the editor"):
        agent.on_utterance(Utterance(text, 0.0, False))
    assert next_goal(agent) == "open the editor"
    assert "delete all" not in capsys.readouterr().out


def test_bare_name_opens_a_short_follow_up(build: Callable[..., Agent],
                                           monkeypatch: pytest.MonkeyPatch) -> None:
    agent = build(ScriptedModel())
    voice = SilentVoice()
    agent.voice = voice  # type: ignore[assignment]
    agent.utterances.put("Douglas")
    agent.utterances.put("open the editor")
    assert next_goal(agent) == "open the editor" and voice.said == ["Yes?"]
    monkeypatch.setattr(config, "WAKE_FOLLOW_UP_S", 0)  # too late
    for text in ("Douglas", "private talk", "Douglas, close it"):
        agent.utterances.put(text)
    assert next_goal(agent) == "close it"


def test_wake_word_is_removed_from_corrections(build: Callable[..., Agent]) -> None:
    model = ScriptedModel(chunk(status="done"))
    agent = build(model)
    agent.utterances.put("Douglas, use the other file")
    assert agent.run_task("g") == "done"
    assert model.corrections == [["use the other file"]]
    agent.utterances.put("Douglas, stop.")
    assert agent.run_task("g") == "cancelled"


# --- Fingerprint ------------------------------------------------------------
def test_fingerprint_sees_text_but_tolerates_a_caret() -> None:
    window = WindowInfo(1, "w", "w", (0, 0, 1920, 1080))
    blank = Image.new("RGB", (1920, 1080), "white")
    caret, letter = blank.copy(), blank.copy()
    ImageDraw.Draw(caret).rectangle((500, 500, 501, 518), fill="black")
    ImageDraw.Draw(letter).text((500, 500), "hello", fill="black")
    base = Fingerprint.of(window, blank)
    assert base.changed_cells(Fingerprint.of(window, blank)) == 0
    assert 0 < base.changed_cells(Fingerprint.of(window, caret)) <= config.UNCHANGED_CELLS
    assert base.changed_cells(Fingerprint.of(window, letter)) > 0
    other = WindowInfo(2, "w", "w", (0, 0, 1920, 1080))
    assert base.changed_cells(Fingerprint.of(other, blank)) > config.UNCHANGED_CELLS


def test_fingerprint_ignores_other_windows() -> None:
    window = WindowInfo(1, "w", "w", (0, 0, 960, 1080))
    area = (0, 0, 960, 1080)
    blank = Image.new("RGB", (1920, 1080), "white")
    outside, inside = blank.copy(), blank.copy()
    ImageDraw.Draw(outside).rectangle((1200, 200, 1700, 800), fill="red")
    ImageDraw.Draw(inside).rectangle((200, 200, 700, 800), fill="red")
    base = Fingerprint.of(window, blank, area)
    assert base.changed_cells(Fingerprint.of(window, outside, area)) == 0
    assert base.changed_cells(Fingerprint.of(window, inside, area)) > 1000


def test_fingerprint_obeys_the_privacy_block(desktop: FakeDesktop,
                                             monkeypatch: pytest.MonkeyPatch) -> None:
    desktop.window = WindowInfo(1, "Bitwarden", "x", (0, 0, 9, 9))
    engine = ScreenEngine(desktop)
    monkeypatch.setattr(engine, "_grab", lambda monitor: pytest.fail("captured"))
    with pytest.raises(PrivacyBlocked):
        engine.fingerprint()


# --- Check after each step --------------------------------------------------
@pytest.fixture
def executor(desktop: FakeDesktop, driver: FakeInput, screen: Screen, tmp_path: Path) -> Executor:
    gate = ConfirmationGate(lambda text: None, timeout_s=0.1, arm_delay_s=0)
    return Executor(desktop, driver, gate, MONITORS, lambda x, y: None, tmp_path, settle_s=0,
                    fingerprint=screen)


def test_chunk_stops_when_a_step_has_no_effect(
        executor: Executor, driver: FakeInput, desktop: FakeDesktop) -> None:
    outcome = executor.execute(chunk(OPEN, TYPE).actions, make_frame(desktop))
    assert outcome.stopped == "no_effect"
    assert "no visible change" in outcome.history[-1].summary
    assert [e[0] for e in driver.log] == ["click"]
    # Repeating the same step is allowed through, so a task cannot get stuck.
    assert executor.execute(chunk(OPEN).actions, make_frame(desktop)).stopped == "completed"


def test_chunk_continues_when_the_screen_reacts(
        executor: Executor, driver: FakeInput, desktop: FakeDesktop, screen: Screen,
        monkeypatch: pytest.MonkeyPatch) -> None:
    def later(*args: object) -> None:
        driver.log.append(("input",))
        threading.Timer(0.03, lambda: setattr(screen, "value", screen.value + 1)).start()

    monkeypatch.setattr(driver, "click", later)
    monkeypatch.setattr(driver, "type_text", later)
    outcome = executor.execute(chunk(OPEN, TYPE).actions, make_frame(desktop))
    assert outcome.stopped == "completed" and len(driver.log) == 2


def test_nothing_is_typed_into_a_window_the_click_opened(
        executor: Executor, driver: FakeInput, desktop: FakeDesktop,
        monkeypatch: pytest.MonkeyPatch) -> None:
    frame = make_frame(desktop)

    def click(*args: object) -> None:
        desktop.window = WindowInfo(2, "Chat", "chat", (0, 0, 9, 9))

    monkeypatch.setattr(driver, "click", click)
    outcome = executor.execute(chunk({"type": "click_tag", "tag": 1}, TYPE).actions, frame)
    assert outcome.stopped == "changed" and driver.log == []


def test_focusing_a_field_or_a_shortcut_needs_no_visible_change(
        executor: Executor, desktop: FakeDesktop) -> None:
    outcome = executor.execute(chunk(
        {"type": "click_tag", "tag": 1}, {"type": "hotkey", "keys": ["ctrl", "a"]}).actions,
        make_frame(desktop))
    assert outcome.stopped == "completed"


def test_done_with_actions_is_checked_on_a_new_screen(build: Callable[..., Agent]) -> None:
    model = ScriptedModel(chunk({"type": "hotkey", "keys": ["ctrl", "a"]}, status="done"),
                          chunk(status="done"))
    assert build(model).run_task("g") == "done"
    assert any("is the goal met?" in line for line in model.histories[1])


# --- Skip unchanged screens -------------------------------------------------
def test_no_model_call_until_the_screen_changes(
        build: Callable[..., Agent], screen: Screen, monkeypatch: pytest.MonkeyPatch) -> None:
    model = ScriptedModel(chunk(WAIT), chunk(status="done"))
    monkeypatch.setattr(config, "UNCHANGED_WAIT_S", 5)
    threading.Timer(0.6, lambda: setattr(screen, "value", 5)).start()
    began = time.monotonic()
    assert build(model).run_task("g") == "done"
    assert 0.5 < time.monotonic() - began < 2
    assert len(model.histories) == 2
    assert not any("not changed" in line for line in model.histories[1])


def test_model_is_asked_again_after_the_limit(build: Callable[..., Agent]) -> None:
    model = ScriptedModel(chunk(), chunk(status="done"))
    assert build(model).run_task("g") == "done"
    assert "has not changed" in model.histories[1][-1]


def test_waiting_for_a_change_can_be_aborted(build: Callable[..., Agent],
                                             monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "UNCHANGED_WAIT_S", 30)
    threading.Timer(0.3, ABORT_EVENT.set).start()
    began = time.monotonic()
    assert build(ScriptedModel(chunk())).run_task("g") == "aborted"
    assert time.monotonic() - began < 1


# --- Dry run ----------------------------------------------------------------
def test_dry_run_shows_the_plan_and_touches_nothing(
        build: Callable[..., Agent], driver: FakeInput, tmp_path: Path,
        capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("subprocess.Popen", lambda *a, **k: pytest.fail("program started"))
    monkeypatch.setattr(config, "WORKSPACE_DIR", tmp_path)
    model = ScriptedModel(
        chunk(OPEN, {"type": "click_tag", "tag": 2}, {"type": "run_shell", "command": "whoami"},
              {"type": "run_shell", "command": "cmd /c dir"},
              {"type": "write_file", "path": "../x.txt", "content": "x"}, status="done"),
        chunk({"type": "write_file", "path": "douglas-dry-run.txt", "content": "x"},
              {"type": "clipboard_set", "text": "x"}, TYPE,
              {"type": "press_key", "key": "delete"}, {"type": "click_tag", "tag": 99}))
    agent = build(model, dry_run=True)
    assert agent.run_task("clean up") == "previewed"
    out = capsys.readouterr().out
    assert "1. click_tag Button 'Open' -> would run without asking" in out
    assert "2. click_tag Button 'Delete' -> would ask first" in out
    assert "3. run_shell 'whoami' -> would ask first" in out
    assert out.count("would be REFUSED") == 2
    assert agent.run_task("clean up") == "previewed"
    out = capsys.readouterr().out
    assert "4. press delete -> would ask first" in out and "badge [99] does not exist" in out
    assert driver.log == [] and driver.clipboard == ""
    assert not (config.ROOT / "workspace" / "douglas-dry-run.txt").exists()
    assert EpisodicMemory(tmp_path / "m.db").retrieve("editor", "clean up") == []


def test_dry_run_executor_refuses_to_execute(build: Callable[..., Agent], desktop: FakeDesktop
                                             ) -> None:
    agent = build(ScriptedModel(), dry_run=True)
    with pytest.raises(SecurityError):
        agent.executor.execute(chunk(OPEN).actions, make_frame(desktop))


# --- Cloud lockout ----------------------------------------------------------
@pytest.mark.parametrize("status,entry,message", [
    ({"cloud": {"disabled": False}}, {}, "cloud features are on"),
    ({}, {}, "cloud features are on"),  # unknown counts as on
    ({"cloud": {"disabled": True}}, {"remote_host": "x"}, "remote server"),
    ({"cloud": {"disabled": True}}, None, "not installed"),
    ({"cloud": {"disabled": True}}, {}, None)])
def test_cloud_lockout(status: dict[str, Any], entry: dict[str, Any] | None,
                       message: str | None) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/status":
            return httpx.Response(200, json=status)
        models = [] if entry is None else [{"name": config.BUILD_MODEL, **entry}]
        return httpx.Response(200, json={"models": models})

    client = VLMClient(transport=httpx.MockTransport(answer))
    if message is None:
        client.check_ready()
    else:
        with pytest.raises(VLMError, match=message):
            client.check_ready()
    client.close()


# --- App guides ----------------------------------------------------------------
def test_guides_match_the_goal_or_the_active_app(tmp_path: Path) -> None:
    (tmp_path / "obsidian.md").write_text("Names: obsidian\n\nctrl+n", encoding="utf-8")
    (tmp_path / "chrome.md").write_text("Names: google maps\n\nctrl+l", encoding="utf-8")
    (tmp_path / "broken.md").write_text("no header", encoding="utf-8")
    assert guides_for("obsidian", "new note in Obsidian", tmp_path) == ["obsidian:\nctrl+n"]
    other = guides_for("editor", "new note in Obsidian", tmp_path)
    assert len(other) == 1 and "NOT the active app" in other[0]
    assert guides_for("chrome", "scroll down", tmp_path) == ["chrome:\nctrl+l"]
    assert guides_for("chrome", "ask obsidian", tmp_path)[0].startswith("obsidian")
    assert guides_for("editor", "obsidians", tmp_path) == []


def test_shipped_guides_reach_the_model_and_the_agent_cannot_edit_them(
        build: Callable[..., Agent]) -> None:
    model = ScriptedModel(chunk(status="done"))
    build(model).run_task("create a new note in obsidian")
    assert "ctrl+n" in model.guides[0] and "vault" in model.guides[0]
    assert not config.GUIDES_DIR.is_relative_to(config.WORKSPACE_DIR)
    for path in config.GUIDES_DIR.glob("*.md"):
        text = path.read_text(encoding="utf-8-sig")
        assert text.startswith("Names:") and len(text) < config.GUIDE_MAX_CHARS, path.name


# --- Taskbar ----------------------------------------------------------------
def test_taskbar_keeps_its_badges_in_a_crowded_window(desktop: FakeDesktop) -> None:
    crowd = [Control(f"c{i}", "Button", (i * 15, 10, i * 15 + 12, 30)) for i in range(120)]
    tags, _ = build_tags(crowd + desktop.taskbar(), ScreenGeometry.fit(*MONITORS[0]))
    assert len(tags) == config.MAX_TAGS
    last = tags[config.MAX_TAGS]
    assert (last.role, last.center_x, last.center_y) == (TASKBAR_ROLE, 922, 1056)


@pytest.mark.parametrize("bottom,visible", [(1032, True), (1080, False)])
def test_taskbar_is_tagged_unless_an_app_is_full_screen(
        desktop: FakeDesktop, monkeypatch: pytest.MonkeyPatch, bottom: int, visible: bool) -> None:
    monkeypatch.setattr("core.screen_som.list_monitors", lambda: MONITORS)
    desktop.window = WindowInfo(1, "Editor", "editor", (0, 0, 1920, bottom))
    engine = ScreenEngine(desktop)
    monkeypatch.setattr(engine, "_grab", lambda m: Image.new("RGB", (m[2], m[3])))
    roles = [tag.role for tag in engine.capture().tags.values()]
    assert (TASKBAR_ROLE in roles) is visible


def test_taskbar_click_waits_for_a_slow_app(
        executor: Executor, driver: FakeInput, desktop: FakeDesktop, screen: Screen,
        monkeypatch: pytest.MonkeyPatch) -> None:
    desktop.items = desktop.taskbar()
    frame = make_frame(desktop)
    monkeypatch.setattr(driver, "click", lambda *a: threading.Timer(
        0.4, lambda: setattr(screen, "value", 9)).start())  # past EFFECT_TIMEOUT_S
    step = chunk({"type": "click_tag", "tag": 1}).actions[0]
    assert executor.execute([step], frame).stopped == "completed"
    assert describe_step(step, frame)["label"] == "Google Chrome"
