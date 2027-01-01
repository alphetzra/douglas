"""Live control: every word, key and movement of the user counts at once."""

import threading
import time
from pathlib import Path
from typing import Any

import pytest

import config
import main
from audio.duplex_voice import Utterance
from core.control import CONTROL, Control, HandsOn, intent_of
from core.memory import EpisodicMemory
from core.safety import ABORT_EVENT, INTERRUPT_EVENT
from core.vlm_client import AgentResponse
from tests.conftest import MONITORS, FakeDesktop, FakeInput, FakeOverlay, make_frame


@pytest.fixture(autouse=True)
def free() -> Any:
    yield
    CONTROL.release()
    CONTROL.on_change = lambda reasons: None
    ABORT_EVENT.clear()
    INTERRUPT_EVENT.clear()


@pytest.mark.parametrize("text,intent", [
    ("Pause.", "pause"), ("wait", "pause"), ("Hold on a second", "pause"), ("Douglas, wait please", "pause"),
    ("stop for a moment", "pause"), ("one moment please", "pause"), ("Go on", "go_on"),
    ("ok continue", "go_on"), ("okay, go ahead please", "go_on"), ("Stop!", "stop"),
    ("cancel that", "stop"), ("never mind", "stop"), ("undo that", "undo"), ("no, go back", "undo"),
    ("That's wrong", "undo"), ("What are you doing?", "status"), ("how far are you", "status"),
    ("", "nothing"), ("...", "nothing"), ("wait until the page has loaded", "change"),
    ("stop at the third row", "change"), ("go back to the first tab", "change"),
    ("no, make it blue", "change"), ("continue with the second list", "change"),
    ("use the other file", "change")])
def test_what_the_user_means(text: str, intent: str) -> None:
    assert intent_of(text)[0] == intent


def test_later_requests_keep_their_words() -> None:
    assert intent_of("After that, open my mail.") == ("later", "open my mail.")
    assert intent_of("and when you're done print it") == ("later", "print it")


def test_holds_add_up_and_run_out() -> None:
    now = [0.0]
    control = Control(clock=lambda: now[0])
    control.hold("user")
    control.hold("hands", 2.0)
    now[0] = 3.0
    assert control.held  # the hands are gone, the spoken pause is not
    control.release("user")
    assert not control.held


def test_only_a_real_movement_takes_over() -> None:
    now, control = [0.0], Control(clock=lambda: now[0])
    hands = HandsOn(lambda: True, control)
    for x in (100, 104, 101, 106):  # the table shakes
        hands.moved(x, 100, 0.0)
    assert not control.held
    hands.moved(100 + config.HANDS_ON_PIXELS, 130, 0.1)
    assert control.held
    now[0] = config.HANDS_OFF_S + 0.1
    assert not control.held  # and goes on by itself


class Model:
    """Plans one batch of clicks, then is done; may be told something in between."""

    last_stats = None

    def __init__(self, steps: int) -> None:
        self.steps, self.corrections, self.calls = steps, [], 0  # type: ignore[var-annotated]
        self.notes: list[str] = []

    def decide(self, goal: str, frame: Any, history: Any, corrections: Any, *_: Any, **__: Any
               ) -> AgentResponse:
        self.calls += 1
        self.corrections = list(corrections)
        self.notes = [entry.summary for entry in history]
        if self.calls > 1:
            return AgentResponse(thought="", actions=[], status="done")
        return AgentResponse.model_validate({"thought": "", "status": "continue", "actions": [
            {"type": "type_text", "text": f"{i}"} for i in range(self.steps)]})

    def ask(self, *_: Any) -> None: ...
    def vram_warning(self) -> None: ...


class SlowInput(FakeInput):
    def type_text(self, text: str) -> None:
        time.sleep(0.02)
        super().type_text(text)


@pytest.fixture
def douglas(tmp_path: Path) -> Any:
    def make(steps: int) -> main.Agent:
        desktop = FakeDesktop()
        agent = main.Agent(Model(steps), desktop, EpisodicMemory(tmp_path / "m.db"),  # type: ignore
                           SlowInput(), MONITORS, FakeOverlay(),  # type: ignore[arg-type]
                           capture=lambda: make_frame(desktop))
        agent.executor._settle_s = 0
        return agent
    return make


def say(agent: main.Agent, text: str) -> None:
    agent.on_speech_start()
    time.sleep(0.05)
    agent.on_utterance(Utterance(text, time.monotonic(), False))


def run(agent: main.Agent) -> tuple[threading.Thread, list[str]]:
    result: list[str] = []
    thread = threading.Thread(target=lambda: result.append(agent.run_task("type numbers")))
    thread.start()
    time.sleep(0.12)
    return thread, result


def log(agent: main.Agent) -> list[Any]:
    return agent.executor._driver.log  # type: ignore[attr-defined]


def test_a_pause_keeps_the_plan_and_goes_on_in_the_same_place(douglas: Any) -> None:
    agent = douglas(20)
    thread, result = run(agent)
    say(agent, "Wait a second")
    done = len(log(agent))
    time.sleep(0.25)
    assert 0 < done < 20 and len(log(agent)) <= done + 1  # it stands still at once
    assert agent._overlay.looks[-1][0] == "paused"
    say(agent, "okay, go on")
    thread.join(5)
    assert result == ["done"] and [e[1] for e in log(agent)] == [str(i) for i in range(20)]
    assert agent._vlm.calls == 2  # no new thinking was needed


def test_a_noise_or_a_question_changes_nothing(douglas: Any) -> None:
    agent = douglas(15)
    thread, result = run(agent)
    say(agent, "")
    say(agent, "what are you doing?")
    thread.join(5)
    assert result == ["done"] and len(log(agent)) == 15 and agent._vlm.corrections == []


def test_a_new_instruction_reaches_the_model_at_once(douglas: Any) -> None:
    agent = douglas(24)
    thread, _ = run(agent)
    say(agent, "no, use letters instead")
    thread.join(5)
    assert len(log(agent)) < 24 and agent._vlm.corrections == ["no, use letters instead"]


def test_going_back_undoes_and_tries_another_way(douglas: Any) -> None:
    agent = douglas(6)
    model, decide = agent._vlm, agent._vlm.decide

    def slow(*args: Any, **keys: Any) -> AgentResponse:
        if model.calls == 1:
            time.sleep(0.4)  # the user looks at the result meanwhile
        return decide(*args, **keys)

    model.decide = slow
    thread, result = run(agent)
    time.sleep(0.15)
    say(agent, "no, that's wrong")
    thread.join(5)
    assert result == ["done"] and log(agent).count(("hotkey", "ctrl", "z")) == 6
    assert any("last step was wrong" in note for note in model.notes)


def test_stop_ends_the_task_and_later_requests_wait(douglas: Any) -> None:
    agent = douglas(24)
    thread, result = run(agent)
    say(agent, "after that, open the mail")
    say(agent, "stop")
    thread.join(5)
    assert result == ["aborted"] and len(log(agent)) < 24
    assert agent.utterances.get_nowait() == "open the mail"
