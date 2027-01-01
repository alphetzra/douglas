"""When Douglas asks, the user can always answer: by voice and in writing, whatever the mouse does."""

import ctypes
import queue
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import config
import main
from audio.voice_mode import VoiceMode
from core.control import CONTROL, Control, HandsOn
from core.memory import EpisodicMemory
from tests.conftest import MONITORS, FakeDesktop, FakeInput, FakeOverlay, make_frame
from tests.test_island import Mic, silent_engines, wait_for
from ui.overlay import Overlay
from ui.stage import PAD


def agent_with(overlay: Any, tmp_path: Path) -> main.Agent:
    desktop = FakeDesktop()
    agent = main.Agent(None, desktop, EpisodicMemory(tmp_path / "m.db"), FakeInput(), MONITORS, overlay,  # type: ignore[arg-type]
                       lambda: make_frame(desktop), lambda: ())
    agent.can_type, agent._busy = True, True
    return agent


def asked(agent: main.Agent) -> tuple[threading.Thread, list[str]]:
    answers: list[str] = []
    thread = threading.Thread(target=lambda: answers.append(agent._ask_first("A list or a reminder?", 6.0)), daemon=True)
    thread.start()
    assert wait_for(lambda: agent._asking)
    return thread, answers


def test_the_mouse_does_not_cover_the_question(tmp_path: Path) -> None:
    overlay = FakeOverlay()
    agent = agent_with(overlay, tmp_path)
    CONTROL.hold("hands", 2.5)  # the mouse was moved just before
    assert overlay.looks[-1][0] == "paused"
    thread, answers = asked(agent)
    hands = HandsOn(lambda: agent.uses_screen)
    hands.pressed()
    for x in range(0, 900, 90):
        hands.moved(x, 40, 0.001 * x)
    agent.on_hands()
    time.sleep(0.3)
    assert overlay.looks[-1] == ("ask", "A list or a reminder?") and not CONTROL.held
    agent.on_utterance(SimpleNamespace(text="The list", sure=0.0, started_at=0.0, during_playback=False))  # type: ignore[arg-type]
    thread.join(2)
    assert answers == ["The list"]


def test_a_pause_ends_even_if_nobody_looks_at_it() -> None:
    changes: list[set[str]] = []
    control = Control()
    control.on_change = changes.append
    control.hold("hands", 0.2)
    assert wait_for(lambda: changes == [{"hands"}, set()], 1.5)


def test_a_click_on_the_island_is_no_hand_on_the_work() -> None:
    control = Control()
    hands = HandsOn(lambda: True, control, on_island=lambda x, y: y < 100)
    for x in range(0, 900, 90):
        hands.moved(x, 40, 0.001 * x)
    assert not control.held
    for x in range(0, 900, 90):
        hands.moved(x, 400, 0.001 * x)
    assert control.held
    control.release()


def test_reading_the_web_needs_no_hands_and_loses_nothing_that_is_said(tmp_path: Path) -> None:
    agent = agent_with(FakeOverlay(), tmp_path)
    assert agent.uses_screen
    agent._reading = True
    assert not agent.uses_screen
    said: list[str] = []
    agent._speak = said.append  # type: ignore[method-assign]
    agent.steer("Only with armrests please")
    assert agent._backlog == ["Only with armrests please"] and said == ["Okay, I take that next."] and agent.utterances.empty()


def test_the_microphone_opens_for_a_question_only_for_those_who_talk() -> None:
    mic, states = Mic(), []
    mode = VoiceMode(lambda: None, lambda heard: None, lambda state, voice, problem: states.append(state), silent_engines, mic)
    mode.start()
    mode.listen_for_answer()
    time.sleep(0.15)
    assert not mic.on  # nobody has ever opened it
    mode.toggle()
    assert wait_for(lambda: mic.on)
    mode.close()
    assert wait_for(lambda: not mic.on)
    mode.listen_for_answer()
    assert wait_for(lambda: mic.on)
    mode.listen_for_answer()  # asking twice must not close it
    time.sleep(0.1)
    assert mic.on
    mode.stop()


def test_yes_to_a_dangerous_step_is_explained_and_not_taken(tmp_path: Path) -> None:
    agent = agent_with(FakeOverlay(), tmp_path)
    said: list[str] = []
    agent._speak = said.append  # type: ignore[method-assign]
    results: list[bool] = []
    thread = threading.Thread(target=lambda: results.append(agent.gate.request("Delete it?")), daemon=True)
    thread.start()
    assert wait_for(lambda: agent.gate.pending)
    agent.on_utterance(SimpleNamespace(text="Yes, do it", sure=0.0, started_at=time.monotonic(), during_playback=False))  # type: ignore[arg-type]
    assert "confirm action" in said[-1] and agent.gate.pending
    agent.on_utterance(SimpleNamespace(text="No", sure=0.0, started_at=time.monotonic(), during_playback=False))  # type: ignore[arg-type]
    thread.join(2)
    assert results == [False]


@pytest.mark.skipif(not config.IS_WINDOWS, reason="Win32 window")
def test_writing_an_answer_into_the_real_window(tmp_path: Path) -> None:
    from core.screen_som import enable_dpi_awareness, list_monitors

    enable_dpi_awareness()
    overlay = Overlay(list_monitors(), talks=True)
    island = overlay._island
    assert island is not None
    island._dock = -1  # the user's own Douglas may be running in the middle
    overlay.start()
    user32 = ctypes.WinDLL("user32")
    try:
        real = island._user32
        # Everything is real except taking the keyboard away from the person at this PC.
        quiet = {"SetForegroundWindow": lambda window: 1, "SetFocus": lambda window: 0}

        class Windows:
            def __getattr__(self, name: str) -> Any:
                return quiet.get(name) or getattr(real, name)
        island._user32 = Windows()
        agent = agent_with(overlay, tmp_path)
        overlay.connect(agent.on_display_event, lambda: 0.0)
        CONTROL.hold("hands", 2.5)
        time.sleep(0.3)
        thread, answers = asked(agent)
        assert wait_for(lambda: any(b.name == "type" for b in island._stage.scene.buttons)), (island._stage.scene.key, island._look, island.running)
        time.sleep(0.7)
        button = next(b for b in island._stage.scene.buttons if b.name == "type")
        left, top, _, _ = island._monitor
        centre = island._home(island._stage.size()[0] * island._scale)
        x = round(centre + (button.x + button.w / 2 - island._stage.scene.w / 2) * island._scale)
        y = round(island._origin[1] + int(PAD * island._scale) + (button.y + button.h / 2) * island._scale)
        assert overlay.covers(x, y) and not overlay.covers(x, y + 600)
        HandsOn(lambda: agent.uses_screen, on_island=overlay.covers).pressed()
        window, at = ctypes.c_void_p(island._window), (y - island._origin[1]) << 16 | (x - island._origin[0])
        for message in (0x200, 0x201, 0x202):
            user32.PostMessageW(window, message, 0, at)
        assert wait_for(lambda: overlay.typing)
        for letter in "the list":
            user32.PostMessageW(window, 0x102, ord(letter), 0)
        assert wait_for(lambda: island._typed == "the list") and island._stage.scene.key[0] == "ask"
        time.sleep(6.5)  # longer than the time to answer: nobody is cut off while writing
        assert overlay.typing and not answers
        user32.PostMessageW(window, 0x102, 13, 0)
        thread.join(3)
        assert answers == ["the list"] and not overlay.typing
    finally:
        overlay.stop()
        CONTROL.release()
