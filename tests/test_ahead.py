"""Starting before the sentence, the answer or the next screen is complete."""

import json
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pytest

import config
from core import brains
from audio.duplex_voice import Audio, DuplexVoice, Engines, Utterance
from core.apps import InstalledApp, app_to_open_early
from core.foresight import steps_for
from core.live_answer import LiveAnswer
from core.memory import EpisodicMemory
from core.safety import ABORT_EVENT, INTERRUPT_EVENT
from core.screen_som import Control, Frame, WindowInfo
from core.vlm_client import AgentResponse, NextStep, VLMClient, VLMError
from main import Agent
from tests.conftest import MONITORS, FakeDesktop, FakeInput, FakeOverlay, make_frame


def go() -> bool:
    return False


# --- The answer while it is written -----------------------------------------
ANSWER = {"thought": 'say "status": "done" [now]', "status": "continue", "actions": [
    {"type": "type_text", "text": 'a ] } , "next": ['}, {"type": "click_tag", "tag": 3}],
    "next": [{"do": "fill", "on": "File name", "text": "Plan"}, {"do": "click", "on": "Save", "text": ""}]}


def test_steps_are_there_as_soon_as_they_are_written() -> None:
    text, live, seen = json.dumps(ANSWER), LiveAnswer(), []
    for at, char in enumerate(text):  # one letter at a time: nothing may be read too early
        live.feed(char)
        seen.append((at, len(live._steps), live._closed))
    first = next(at for at, count, _ in seen if count == 1)
    assert text[:first + 1].endswith('["}')
    assert live.head(go) == ('say "status": "done" [now]', "continue", None)
    assert live.step(1, go).tag == 3 and live.step(2, go) is None  # type: ignore[union-attr]
    answer = live.response(go)  # before the server has finished
    assert answer is not None and answer.status == "continue" and len(answer.actions) == 2
    assert [live.planned(n, 0).on for n in (0, 1)] == ["File name", "Save"]  # type: ignore[union-attr]
    assert live.planned(2, 0) is None


def test_waiting_ends_when_the_user_stops() -> None:
    live = LiveAnswer()
    began = time.monotonic()
    assert live.head(lambda: time.monotonic() - began > 0.05) is None and live.given_up
    assert time.monotonic() - began < 0.5


def test_a_broken_answer_after_the_first_steps_keeps_what_was_done() -> None:
    live = LiveAnswer()
    live.feed('{"thought":"","status":"continue","actions":[{"type":"click_tag","tag":1},{"type":"cli')
    assert live.step(0, go) is not None
    live.restart()  # a second try must not renumber what already ran
    live.finish(None, VLMError("invalid"))
    answer = live.response(go)
    assert answer is not None and len(answer.actions) == 1
    unused = LiveAnswer()
    unused.finish(None, VLMError("server gone"))
    with pytest.raises(VLMError, match="server gone"):
        unused.response(go)


# --- The whole loop with a server that writes slowly --------------------------
class Slowly(httpx.SyncByteStream):
    def __init__(self, text: str, marks: list[float]) -> None:
        self.text, self.marks = text, marks

    def __iter__(self) -> Any:
        for start in range(0, len(self.text), 12):
            time.sleep(0.004)
            yield json.dumps({"response": self.text[start:start + 12]}).encode() + b"\n"
        self.marks.append(time.monotonic())
        yield json.dumps({"done": True}).encode() + b"\n"


class Timed(FakeInput):
    def __init__(self) -> None:
        super().__init__()
        self.at: list[float] = []

    def click(self, x: int, y: int, count: int) -> None:
        self.at.append(time.monotonic())
        super().click(x, y, count)


def agent_with(answers: list[dict[str, Any]], tmp_path: Path, desktop: FakeDesktop | None = None
               ) -> tuple[Agent, Timed, list[float], list[Any]]:
    marks: list[float] = []
    sent: list[Any] = []

    def reply(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if not body.get("stream"):
            return httpx.Response(200, json={"models": []})
        if body["prompt"].endswith(brains.THINK):
            return httpx.Response(200, json={"response": "I see.", "done": True})
        sent.append(body)
        text = json.dumps(answers[min(len(sent), len(answers)) - 1])
        return httpx.Response(200, stream=Slowly(text, marks))

    def transport(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"models": []}) if request.method == "GET" else reply(request)

    desktop = desktop or FakeDesktop()
    driver = Timed()
    agent = Agent(VLMClient(transport=httpx.MockTransport(transport)), desktop,
                  EpisodicMemory(tmp_path / "m.db"), driver, MONITORS, FakeOverlay(),  # type: ignore
                  capture=lambda: make_frame(desktop))
    agent.executor._settle_s = 0
    return agent, driver, marks, sent


DONE = {"thought": "", "status": "done", "actions": [], "next": []}


def test_the_first_click_does_not_wait_for_the_last_word(tmp_path: Path) -> None:
    many = {"thought": "", "status": "continue", "next": [],
            "actions": [{"type": "click_tag", "tag": 3}] * 12}
    agent, driver, marks, _ = agent_with([many, DONE], tmp_path)
    assert agent.run_task("press the button Open twelve times") == "done"
    assert len(driver.at) == 12 and driver.at[0] < marks[0] - 0.05


@pytest.mark.parametrize("status", ["needs_confirmation", "ask", "error"])
def test_nothing_starts_early_when_the_user_is_needed(tmp_path: Path, status: str) -> None:
    asks = {"thought": "", "status": status, "next": [], "actions": [{"type": "click_tag", "tag": 3}]}
    agent, driver, _, _ = agent_with([asks, asks, DONE], tmp_path)
    agent.gate.request = lambda *a, **k: False  # type: ignore[method-assign]
    agent.run_task("press the button Open")
    assert driver.at == []


def test_an_invented_detail_stops_the_early_start(tmp_path: Path) -> None:
    invents = {"thought": "", "status": "continue", "next": [], "actions": [
        {"type": "click_tag", "tag": 3}, {"type": "set_field", "tag": 1, "text": "room 417"},
        {"type": "click_tag", "tag": 3}]}
    agent, driver, _, sent = agent_with([invents, DONE], tmp_path)
    agent.run_task("press Open and search")
    assert len(driver.at) == 1 and "Only the first 1 steps" in sent[1]["prompt"]


# --- Planned for the next screen ----------------------------------------------
class Dialog(FakeDesktop):
    """A click on "Open" shows a dialog with new controls."""

    trouble = False


def screens(trouble: str = "", *, extra: list[Control] | None = None) -> tuple[Frame, Frame]:
    desktop = FakeDesktop()
    before = make_frame(desktop)
    desktop.window = WindowInfo(2, "Save as", "editor", (0, 0, 1920, 1080))
    desktop.items = [Control("File name:", "Edit", (100, 100, 500, 140)),
                     Control("&Save", "Button", (100, 300, 200, 340)),
                     Control("Delete", "Button", (600, 100, 700, 140)), *(extra or [])]
    after = make_frame(desktop)
    after.texts = [trouble] if trouble else []
    return before, after


def plan(*steps: tuple[str, str, str]) -> Any:
    made = [NextStep(do=do, on=on, text=text) for do, on, text in steps]  # type: ignore[arg-type]
    return lambda number: made[number] if number < len(made) else None


SAVE = plan(("fill", "File name", "Plan"), ("click", "Save button in the dialog", ""))


def test_planned_steps_find_their_controls() -> None:
    before, after = screens()
    assert [step.type for step in steps_for(SAVE, after, before)] == ["set_field", "click_tag"]
    assert steps_for(SAVE, before, before) == []  # the dialog has not opened


@pytest.mark.parametrize("message", ["File name is invalid", "You must enter a date",
                                     "A file with this name already exists"])
def test_a_message_ends_the_plan(message: str) -> None:
    before, after = screens(message)
    assert steps_for(SAVE, after, before) == []


def test_planned_steps_are_never_risky_ambiguous_or_blind() -> None:
    before, after = screens(extra=[Control("Save", "Button", (100, 500, 200, 540))])
    assert [s.type for s in steps_for(SAVE, after, before)] == ["set_field"]  # two "Save" buttons
    assert steps_for(plan(("click", "Delete", "")), after, before) == []
    assert steps_for(plan(("press", "", "enter")), after, before) == []
    keys = plan(("fill", "File name", "x"), ("press", "", "enter"))
    assert [s.type for s in steps_for(keys, after, before)] == ["set_field", "press_key"]
    assert len(steps_for(plan(("fill", "File name", "x"), ("press", "", "alt+f4")), after, before)) == 1


def test_a_dialog_is_filled_in_without_asking_again(tmp_path: Path) -> None:
    desktop = FakeDesktop()
    opens = {"thought": "", "status": "continue", "actions": [{"type": "click_tag", "tag": 3}],
             "next": [{"do": "fill", "on": "File name", "text": "Plan"}]}
    agent, driver, _, sent = agent_with([opens, DONE], tmp_path, desktop)
    click = driver.click

    def clicked(x: int, y: int, count: int) -> None:
        click(x, y, count)
        if desktop.window.handle == 1:
            desktop.window = WindowInfo(2, "Save as", "editor", (0, 0, 1920, 1080))
            desktop.items = [Control("File name", "Edit", (100, 100, 500, 140))]

    driver.click = clicked  # type: ignore[method-assign]
    assert agent.run_task("save it as Plan") == "done"
    assert len(sent) == 2  # one to begin, one to check the result
    assert ("type", "Plan") in driver.log


# --- While the user is still talking --------------------------------------------
APPS = [InstalledApp(name, name) for name in ("Paint", "Visual Studio Code", "Excel")]


@pytest.mark.parametrize("draft,app", [
    ("Open Excel and make", "Excel"), ("please open visual studio code and", "Visual Studio Code"),
    ("Open Excel", None), ("Open Visual Studio", None), ("Don't open Excel but", None),
    ("Close Excel and then", None), ("Tell me what", None), ("Draw a cat in Paint with", "Paint")])
def test_only_a_certain_program_is_opened_early(draft: str, app: str | None) -> None:
    assert app_to_open_early(draft, APPS) == app


def test_a_program_opens_while_you_talk_and_only_once(tmp_path: Path) -> None:
    desktop = FakeDesktop()
    agent, _, _, sent = agent_with([DONE], tmp_path, desktop)
    agent.on_speech_start()
    agent.on_draft("Open")
    agent.on_draft("Open Paint and draw")
    deadline = time.monotonic() + 3
    while not desktop.launched and time.monotonic() < deadline:
        agent.on_draft("Open Paint and draw")
        time.sleep(0.01)
    assert desktop.launched == ["Paint"] and sent == []
    assert agent.run_task("Open Paint and look at it") == "done"
    assert desktop.launched == ["Paint"]


def test_risky_or_unfinished_requests_open_nothing(tmp_path: Path) -> None:
    desktop = FakeDesktop()
    agent, _, _, _ = agent_with([DONE], tmp_path, desktop)
    agent.gate.request = lambda *a, **k: pytest.fail("asked while the user was talking")  # type: ignore
    for draft in ("Open Windows PowerShell and type", "Never open Paint because"):
        agent.on_speech_start()
        agent.on_draft(draft)
        if agent._head_start is not None:
            agent._head_start.join(2)
    assert desktop.launched == []


def microphone(delay: float) -> tuple[DuplexVoice, list[Utterance], list[str], list[int]]:
    said: list[Utterance] = []
    drafts: list[str] = []
    calls: list[int] = []

    def transcribe(audio: Audio) -> str:
        calls.append(len(audio))
        time.sleep(delay)
        return f"{int((np.abs(audio) > 0.01).sum()) // config.FRAME_SAMPLES} words"

    voice = DuplexVoice(Engines(
        speech_score=lambda frame: 1.0 if np.abs(frame).max() > 0.01 else 0.0, transcribe=transcribe,
        synthesize=lambda text: (np.zeros(10, np.float32), 24_000), open_output=lambda rate: None),  # type: ignore
        lambda: None, said.append, drafts.append)
    voice.start()
    return voice, said, drafts, calls


def feed(voice: DuplexVoice, level: float, count: int, pace: float = 0.0) -> None:
    for _ in range(count):
        voice.feed(np.full(config.FRAME_SAMPLES, level, np.float32))
        time.sleep(pace)


def until(ready: Any) -> None:
    deadline = time.monotonic() + 3
    while not ready() and time.monotonic() < deadline:
        time.sleep(0.005)


def test_the_text_is_ready_when_the_pause_turns_out_to_be_the_end() -> None:
    voice, said, _, calls = microphone(0.02)
    feed(voice, 0.5, 12)
    feed(voice, 0.0, 25, 0.004)
    until(lambda: said)
    assert [u.text for u in said] == ["12 words"] and len(calls) == 1  # not transcribed twice
    voice.stop()


def test_going_on_after_a_pause_loses_nothing() -> None:
    voice, said, drafts, _ = microphone(0.005)
    feed(voice, 0.5, 12)
    feed(voice, 0.0, 9, 0.004)
    feed(voice, 0.5, 45, 0.002)
    feed(voice, 0.0, 25, 0.004)
    until(lambda: said)
    assert [u.text for u in said] == ["57 words"] and drafts[0] == "12 words"
    voice.stop()
    assert not {"draft", "stt", "vad"} & {t.name for t in threading.enumerate()}


def test_the_fixed_instructions_are_read_only_once() -> None:
    asked: list[dict[str, Any]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(json.loads(request.content))
        return httpx.Response(200, json={})

    client = VLMClient(transport=httpx.MockTransport(answer))
    client.warm_up()
    client.prime_if_cold()
    primes = [body for body in asked if "prompt" in body]
    assert len(primes) == 1 and "images" not in primes[0]
    client._used_at = time.monotonic() - config.KEEP_ALIVE_S - 1
    client.prime_if_cold()
    until(lambda: len([body for body in asked if "prompt" in body]) == 2)
    assert len([body for body in asked if "prompt" in body]) == 2


def test_the_status_comes_before_the_steps() -> None:
    names = list(AgentResponse.model_json_schema()["properties"])
    assert names.index("status") < names.index("actions") < names.index("next")
    assert not ABORT_EVENT.is_set() and not INTERRUPT_EVENT.is_set()
