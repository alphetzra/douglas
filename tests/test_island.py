"""The island: motion, looks, clicks, voice mode, and the real window on Windows."""

import ctypes
import ctypes.wintypes
import queue
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

import config
from audio.duplex_voice import Engines, VoiceUnavailable
from audio.voice_mode import VoiceMode
from core.executor import Executor
from core.safety import ABORT_EVENT, ConfirmationGate
from core.shown import Tray
from core.vlm_client import ClickTag
from main import Agent, next_request
from tests.conftest import MONITORS, FakeDesktop, FakeInput, FakeOverlay, make_frame
from ui.being import FACES, POSES, Being, mood_for
from ui.island import Island
from ui.motion import Spring
from ui.stage import PAD, PALETTES, SceneMaker, Stage


def wait_for(condition, timeout_s: float = 3.0) -> bool:  # type: ignore[no-untyped-def]
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return False


def all_scenes(make: SceneMaker) -> list:  # type: ignore[type-arg]
    long = "Fill in the reservation for four people on Friday evening and check it twice " * 4
    return [make.idle(False), make.idle(True), make.loading("Getting ready"), make.listening(""),
            make.listening(long), make.working("Working", long, False), make.asking(long, True),
            make.asking(long * 5, True, long, True), make.asking("How many?", True, ""), make.asking(long, False),
            make.saying(long * 5 + "".join(f"\n• {long}\t{long}" for _ in range(9)), False, long),
            make.typing("", "Ask Douglas"), make.typing(long, long), make.confirming(long * 2, "yes"),
            make.confirming("Send", None), make.result(long, "failed"), make.result("Done.", "done"),
            make.saying("Hello.", True), make.saying(long * 9, False),
            make.saying(long * 5 + "".join(f"\n• {long}\t{long}" for _ in range(9)), True)]


# --- Motion and drawing -----------------------------------------------------
def test_spring_arrives_and_survives_a_slow_frame() -> None:
    spring = Spring.at(0.0)
    spring.target = 100.0
    seen = [spring.step(1 / 60) for _ in range(120)]
    assert spring.settled() and 100 < max(seen) < 104  # a slight overshoot, no more
    spring.target = 0.0
    assert abs(spring.step(5.0)) < 200


@pytest.mark.parametrize("scale", [1.0, 1.5])
def test_every_look_is_drawn_inside_its_island(scale: float) -> None:
    make = SceneMaker(scale)
    for scene in all_scenes(make):
        assert scene.w <= 500 and scene.h <= 560  # the size make_way() counts on
        assert scene.sheet[:, -int(8 * scale):, 3].max() == 0, scene.key  # no text at the edge
        for button in scene.buttons:
            assert 0 <= button.x and button.x + button.w <= scene.w
            assert 0 <= button.y and button.y + button.h <= scene.h
        stage = Stage(scale, make.idle(False))
        stage.show(scene)
        for _ in range(12):
            stage.step(0.1)
        body, shadow, half, top = stage.draw()
        assert body.shape[:2] == shadow.shape and np.isfinite(body).all()
        assert 0 <= body.min() and body.max() <= 1
        assert (body[..., :3] <= body[..., 3:] + 1e-4).all()  # premultiplied
        assert body[top + 3, half, 3] == 1
        for edge in (shadow[0], shadow[-1], shadow[:, 0], shadow[:, -1]):
            assert edge.max() < 0.02  # the shadow is never cut off


def test_a_change_midway_keeps_the_shape_continuous() -> None:
    make = SceneMaker(1.0)
    stage = Stage(1.0, make.idle(False))
    widths = []
    for i in range(90):
        if i == 5:
            stage.show(make.confirming("Send it?", None))
        if i == 14:
            stage.show(make.listening(""))
        stage.step(1 / 60)
        widths.append(stage.size()[0])
    assert max(abs(a - b) for a, b in zip(widths, widths[1:])) < 60


def test_the_idle_island_comes_to_rest_and_calm_mode_does_not_move() -> None:
    make = SceneMaker(1.0)
    stage = Stage(1.0, make.listening(""))
    stage.show(make.idle(False))
    assert not stage.resting()
    for _ in range(300):
        stage.step(1 / 60)
    assert stage.resting()
    calm = Stage(1.0, make.idle(False), calm=True)
    calm.show(make.listening(""))
    calm.step(1 / 60)
    assert calm.size() == (264, 44)


# --- The one who lives in the island ------------------------------------------
def test_every_face_and_pose_can_be_combined_and_drawn() -> None:
    from core import feeling
    assert set(feeling.FACES) == set(FACES) and set(feeling.POSES) <= set(POSES)  # the model can only choose what exists
    palette = np.array(PALETTES["calm"], np.float32)
    for n, (face, pose) in enumerate([*((f, "still") for f in FACES), *(("calm", p) for p in POSES)]):
        being = Being(("calm", "still"))
        being.show((face, pose))
        for _ in range(40):
            being.step(1 / 60, level=0.4, pointer=(3.0, -2.0) if n % 2 else None, speaks=n % 3 == 0)
        assert np.isfinite(being.now).all() and np.abs(being.now).max() < 1.3
        canvas = np.zeros((230, 200, 4), np.float32)
        being.draw(canvas, 100, 50, 60, palette, 0.4, 1.0, 110)
        assert 0 <= canvas.min() and canvas.max() <= 1 and (canvas[100:150, 50:150, 3].max() > 0.15) and canvas[30:70, 80:120, 3].max() > 0.4 and canvas[170:].max() < 0.05, (face, pose)
        small = np.zeros((40, 40, 4), np.float32)
        being.draw(small, 20, 16, 23, palette, 0.4)
        assert small[..., 3].max() > 0.35 and small[31:, :, 3].max() < 0.1  # only the face
    being.show(("angry", "fly"))
    assert being.mood[0] in FACES


def test_the_dots_stand_still_and_only_grow_with_the_light(monkeypatch: pytest.MonkeyPatch) -> None:
    from ui import being as module
    palette, seen, places, real = np.array(PALETTES["calm"], np.float32), [], [], module._splat
    monkeypatch.setattr(module, "_splat", lambda target, at, *rest: (places.append(at), real(target, at, *rest)))
    for pointer in ((-9.0, 0.0), (9.0, 0.0)):  # the light comes from the side of the pointer
        being = Being(("calm", "still"))
        for _ in range(200):
            being.step(1 / 60, pointer=pointer)
        canvas = np.zeros((120, 120, 4), np.float32)
        being.draw(canvas, 60, 60, 80, palette, 0.3)
        seen.append(canvas[..., 3])
    left, right = ([float(s[:, 30:60].sum()), float(s[:, 60:90].sum())] for s in seen)
    assert left[0] > left[1] * 1.15 and right[1] > right[0] * 1.15
    gap = 40 * 0.088
    for at in places:  # every dot lies on the same grid, wherever the head turns
        row = (at[:, 1] - 60) / (gap * 0.87)
        column = (at[:, 0] - 60) / gap - 0.5 * (np.round(row) % 2)
        assert np.abs(row - np.round(row)).max() < 1e-3 and np.abs(column - np.round(column)).max() < 1e-3


def test_it_moves_without_jumps_and_rests_when_idle() -> None:
    being = Being(("calm", "still"))
    assert being.resting()
    being.show(("sorry", "still"))
    far = []
    for _ in range(90):
        before = being.now.copy()
        being.step(1 / 60)
        far.append(float(np.abs(being.now - before).max()))
    assert max(far) < 0.04 and being.now[1] > 0.2 and not being.resting()  # the head is lowered, slowly
    being.show(("calm", "still"))
    for _ in range(240):
        being.step(1 / 60)
    assert being.resting()
    being.blink()
    being.step(0.05)
    assert not being.resting()


def test_it_shows_what_is_going_on() -> None:
    for text, pose in (("Looking up the best chairs", "search"), ("Reading contract.pdf", "read"), ("Writing the letter", "write"), ("Calculating", "count"), ("Trying out: find words", "build"),
                       ("Studying the manual (2 of 15): tabs", "read"), ("Copying 3 files", "receive"), ("Clicking Save", "work")):
        assert mood_for(text)[1] == pose, text
    make = SceneMaker(1.0)
    assert [s.mood[1] for s in (make.idle(False), make.listening(""), make.asking("Which?", True), make.result("Done", "done"), make.result("No", "failed"), make.dropping(True))] == [
        "still", "listen", "still", "nod", "still", "receive"]
    ask = make.confirming("Send?", "yes")
    assert ask.floor is not None and all(b.y >= ask.floor - 4 for b in ask.buttons)  # it never stands on a button


def test_it_answers_to_the_pointer_and_to_the_model() -> None:
    make = SceneMaker(1.0)
    stage = Stage(1.0, make.confirming("Send?", None))
    for hovered, mood in (("yes", ("warm", "nod")), ("no", ("serious", "shake")), (None, ("serious", "steady"))):
        stage.hovered = hovered  # what a button would do is shown before it is pressed
        stage.step(1 / 60)
        assert stage.being.mood == mood
    look = []
    for side in (200.0, -200.0):
        idle = Stage(1.0, make.idle(True))
        idle.pointer = (idle.orb[0].value + side, idle.orb[1].value)
        for _ in range(60):
            idle.step(1 / 60)
        look.append(idle.being.now[0])
    assert look[0] > 0.12 and look[1] < -0.12  # it looks at the pointer
    island = Island(MONITORS)
    island._user32 = SimpleNamespace(SetWindowPos=lambda *a: 1)
    island._handle("show", ("say", "That did not work."))
    island._handle("feel", ("That did not work.", ("sorry", "still")))
    island._stage.step(1 / 60)
    assert island._stage.being.mood == ("sorry", "still")
    island._handle("show", ("say", "But this did."))  # for other words it is not meant
    island._stage.step(1 / 60)
    assert island._stage.being.mood == ("warm", "speak")


# --- Approval ---------------------------------------------------------------
def test_a_click_answers_only_after_the_delay_and_only_while_asked() -> None:
    now = [0.0]
    gate = ConfirmationGate(lambda text: None, clock=lambda: now[0])
    assert not gate.offer_click(True)
    results: list[bool] = []
    thread = threading.Thread(target=lambda: results.append(gate.request("Send?")))
    thread.start()
    assert wait_for(lambda: gate.pending)
    assert not gate.offer_click(True)  # a click meant for something else
    now[0] = config.CONFIRM_ARM_DELAY_S + 0.1
    assert gate.offer_click(True)
    thread.join(2)
    assert results == [True]


def test_simulated_clicks_never_approve() -> None:
    island = Island(MONITORS)
    events: list[str] = []
    island.on_event = lambda kind, text: events.append(kind)
    island._question = ("Send?", None)
    island._clicked("yes", False)
    assert events == []
    island._clicked("yes", True)
    assert events == ["yes"]


def test_douglas_clears_the_way_before_it_looks_and_clicks() -> None:
    log: list[str] = []
    desktop, driver = FakeDesktop(), FakeInput()
    desktop.labels_at = lambda x, y: log.append("look") or []  # type: ignore[method-assign,func-returns-value]
    driver.click = lambda x, y, count: log.append("click")  # type: ignore[method-assign]
    executor = Executor(
        desktop, driver, ConfirmationGate(lambda text: None), MONITORS, lambda x, y: None,
        settle_s=0, make_way=lambda points: log.append("way" if points else "solid"))
    frame = make_frame(desktop)
    tag = next(n for n, t in frame.tags.items() if t.label == "Open")
    executor.execute([ClickTag(type="click_tag", tag=tag)], frame)
    assert log[0] == "way" and "click" in log and log[-1] == "solid"


# --- Voice mode -------------------------------------------------------------
class Mic:
    def __init__(self) -> None:
        self.on = False

    def __call__(self, feed: object) -> "Mic":
        self.on = True
        return self

    def stop(self) -> None:
        self.on = False

    def close(self) -> None: ...


def silent_engines() -> Engines:
    return Engines(lambda frame: 0.0, lambda audio: "", lambda text: (np.zeros(1, np.float32), 1),
                   lambda rate: None)  # type: ignore[arg-type,return-value]


def test_the_microphone_is_on_only_while_voice_mode_is_open() -> None:
    mic, states = Mic(), []
    mode = VoiceMode(lambda: None, lambda heard: None,
                     lambda state, voice, problem: states.append(state), silent_engines, mic)
    mode.start()
    time.sleep(0.05)
    assert not mic.on and states == []
    mode.toggle()
    assert wait_for(lambda: states == ["opening", "open"]) and mic.on and not mode.expired()
    mode.toggle()
    assert wait_for(lambda: states[-1] == "closed" and not mic.on)
    mode.close()  # closing twice must not open it
    mode.toggle()
    assert wait_for(lambda: mic.on)
    mode.stop()
    assert not mic.on and states.count("open") == 2


def test_missing_voice_files_are_explained() -> None:
    def load() -> Engines:
        raise VoiceUnavailable("Missing voice weights:\n  x")

    problems: list[str] = []
    mode = VoiceMode(lambda: None, lambda heard: None,
                     lambda state, voice, problem: problems.append(problem), load, Mic())
    mode.start()
    mode.toggle()
    assert wait_for(lambda: any("Missing" in p for p in problems)) and not mode.is_open
    mode.stop()


def test_requests_need_no_wake_word_and_silence_closes_voice_mode() -> None:
    log: list[str] = []
    mode = SimpleNamespace(touch=lambda: None, is_open=True, expired=lambda: not log,
                           close=lambda: log.append("closed"))
    agent = SimpleNamespace(utterances=queue.Queue(), quitting=threading.Event())
    threading.Timer(0.5, lambda: [agent.utterances.put(t) for t in
                                  ("Stop.", "Douglas", "...", "Douglas, open Paint")]).start()
    assert next_request(agent, mode, FakeOverlay()) == "open Paint"  # type: ignore[arg-type]
    assert log == ["closed", "closed"]  # once for silence, once for "stop"


def test_the_stop_button_stops_only_a_running_task() -> None:
    ABORT_EVENT.clear()
    agent = SimpleNamespace(busy=False, _busy=False, _asking=False, on_abort=lambda: None,
                            utterances=queue.Queue())
    Agent.on_display_event(agent, "stop", "")  # type: ignore[arg-type]
    assert not ABORT_EVENT.is_set()
    agent._busy = True
    Agent.on_display_event(agent, "stop", "")  # type: ignore[arg-type]
    assert ABORT_EVENT.is_set()
    ABORT_EVENT.clear()
    agent._busy = False
    Agent.on_display_event(agent, "text", "four people")  # type: ignore[arg-type]
    assert agent.utterances.get_nowait() == "four people"


# --- Typing -----------------------------------------------------------------
def test_typing_into_the_island() -> None:
    island = Island(MONITORS)
    island._user32 = SimpleNamespace(GetForegroundWindow=lambda: 0)
    sent: list[str] = []
    island.on_event = lambda kind, text: sent.append(text)
    island.typing = True
    for character in "open the  painx\bt 🎨"[:-1]:
        island._character(ord(character))
    for half in (0xD83C, 0xDFA8, 8, 127, 13):  # an emoji, then remove it and one word
        island._character(half)
    assert sent == ["open the"] and not island.typing


# --- The real window --------------------------------------------------------
@pytest.mark.skipif(not config.IS_WINDOWS, reason="Win32 window")
def test_after_an_answer_the_user_can_always_reply() -> None:
    island = Island(MONITORS)
    events: list[tuple[str, str]] = []
    island.on_event = lambda kind, text: events.append((kind, text))
    island._handle("rest", "listen")
    island._handle("show", ("say", "I found two.\n• Shop\tMain Street"))
    assert [b.name for b in island._scene().buttons] == ["add", "type"]
    island._handle("rest", "idle")  # the microphone has closed itself
    assert island._look[0] == "say" and island._scene().key[-1] is False  # and the island says so
    island._clicked(None, True)
    assert events == [("toggle", "")]  # one click and Douglas listens again
    island._until = 0
    island._set_look(island._rest, "")
    assert island._look == ("idle", "")


def test_no_look_ignores_a_click() -> None:
    for look in ("idle", "listen", "heard", "say", "think", "work", "ask", "paused", "done", "failed"):
        for rest in ("idle", "listen"):
            island = Island(MONITORS)
            events: list[str] = []
            island.on_event = lambda kind, text, events=events: events.append(kind)
            island._start_typing = lambda events=events: events.append("typing")  # type: ignore[method-assign]
            island._rest = rest  # type: ignore[assignment]
            island._set_look(look, "x")  # type: ignore[arg-type]
            before = island._look
            island._clicked(None, True)
            assert events or island._look != before, (look, rest)


def test_an_old_display_never_pretends_to_listen() -> None:
    island = Island(MONITORS)
    island._handle("rest", "listen")
    island._handle("show", ("heard", "something"))
    island._handle("rest", "idle")
    assert island._look == ("idle", "")


def test_the_real_window_keeps_out_of_the_way() -> None:
    from core.screen_som import enable_dpi_awareness, list_monitors

    enable_dpi_awareness()
    user32 = ctypes.WinDLL("user32")
    user32.WindowFromPoint.argtypes = [ctypes.wintypes.POINT]
    user32.WindowFromPoint.restype = user32.GetForegroundWindow.restype = ctypes.c_void_p
    island = Island(list_monitors(), talks=False)
    island._dock = -1  # the user's own Douglas may be running in the middle
    try:
        assert island.start()
        assert island.capture_excluded
        island.show("work", "Testing the island")
        time.sleep(0.8)
        assert user32.GetForegroundWindow() != island._window
        left, top, width, _ = island._monitor
        middle = round(island._home(440 * island._scale)), top + 40
        under = lambda x, y: user32.WindowFromPoint(ctypes.wintypes.POINT(x, y))  # noqa: E731
        assert under(*middle) == island._window
        assert under(middle[0] - 236, middle[1]) != island._window  # only its shadow
        island.make_way([middle])
        assert under(*middle) != island._window
        island.confirm("Send?")  # must stay clickable while it asks
        assert under(*middle) == island._window
        island.confirm(None)
        assert under(*middle) != island._window
        island.make_way(None)
        assert under(*middle) == island._window
        island.make_way([(left + 5, top + 700)])  # far away: nothing changes
        assert under(*middle) == island._window

        # Clicks as another program could send them: fine to stop a task, never to approve.
        events: list[str] = []
        island.on_event = lambda kind, text: events.append(kind)

        def click(name: str) -> None:
            # The island changes its look with its next picture, not at once.
            assert wait_for(lambda: any(b.name == name for b in island._stage.scene.buttons))
            time.sleep(0.6)  # and needs a moment to reach its size
            button = next(b for b in island._stage.scene.buttons if b.name == name)
            scale, stage = island._scale, island._stage
            x = middle[0] + (button.x + button.w / 2 - stage.scene.w / 2) * scale
            y = island._origin[1] + int(PAD * scale) + (button.y + button.h / 2) * scale
            at = int(y - island._origin[1]) << 16 | int(x - island._origin[0])
            for message in (0x200, 0x201, 0x202):
                user32.PostMessageW(ctypes.c_void_p(island._window), message, 0, at)
            time.sleep(0.15)

        click("stop")
        assert events == ["stop"]
        island.confirm("Send?")
        time.sleep(0.8)
        click("yes")
        assert events == ["stop"]
    finally:
        island.stop()
    assert not island.running


# --- Starting from the icon -------------------------------------------------
@pytest.mark.skipif(not config.IS_WINDOWS, reason="Win32 events")
def test_a_second_start_only_wakes_the_first() -> None:
    from core.startup import SingleDouglas

    woken: list[int] = []
    first = SingleDouglas("Local\\DouglasTest")
    assert first.is_first
    first.on_wake(lambda: woken.append(1))
    second = SingleDouglas("Local\\DouglasTest")
    assert not second.is_first
    second.wake_other()
    second.close()
    assert wait_for(lambda: woken == [1])
    first.close()
    assert woken == [1]
    third = SingleDouglas("Local\\DouglasTest")
    assert third.is_first
    third.close()


def test_quit_ends_the_wait_and_the_running_task() -> None:
    ABORT_EVENT.clear()
    agent = SimpleNamespace(_busy=True, on_abort=lambda: None, utterances=queue.Queue(),
                            quitting=threading.Event())
    Agent.on_display_event(agent, "quit", "")  # type: ignore[arg-type]
    assert ABORT_EVENT.is_set()
    ABORT_EVENT.clear()
    mode = SimpleNamespace(touch=lambda: None)
    assert next_request(agent, mode, FakeOverlay()) is None  # type: ignore[arg-type]


def test_the_model_server_is_started_only_if_needed_and_without_cloud(
        monkeypatch: pytest.MonkeyPatch) -> None:
    from core import startup

    monkeypatch.setattr(startup.subprocess, "Popen", lambda *a, **k: pytest.fail("started"))
    assert startup.start_model_server(lambda: True) is None
    monkeypatch.setenv("OLLAMA_NO_CLOUD", "0")
    monkeypatch.setenv("OLLAMA_HOST", "0.0.0.0")
    environment = startup.server_environment()
    assert environment["OLLAMA_NO_CLOUD"] == "1"
    assert environment["OLLAMA_HOST"] == "127.0.0.1:11434"


# --- Answering in writing ----------------------------------------------------
def writing_island(look: str, text: str) -> tuple[Island, list[tuple[str, str]]]:
    island = Island(MONITORS)
    island._user32 = SimpleNamespace(GetForegroundWindow=lambda: 0, SetForegroundWindow=lambda window: 1,
                                     SetFocus=lambda window: 0, IsWindow=lambda window: 0)
    events: list[tuple[str, str]] = []
    island.on_event = lambda kind, text: events.append((kind, text))
    island._handle("show", (look, text))
    return island, events


@pytest.mark.parametrize("look", ["ask", "say"])
@pytest.mark.parametrize("rest", ["idle", "listen"])
def test_every_question_has_a_field_and_stays_in_sight_while_you_write(look: str, rest: str) -> None:
    question = "Shall I make a list, or remind you every evening?"
    island, events = writing_island(look, question)
    island._handle("rest", rest)
    field = next(b for b in island._scene().buttons if b.name == "type")
    assert field.w > 300 and field.h >= 30  # not a tiny icon
    island._clicked("type", True)
    for letter in "the list":
        island._character(ord(letter))
    scene = island._scene()
    assert scene.key[:3] == (look, question, "the list") and scene.caret is not None
    assert scene.buttons[0].name == "submit" and island.writing
    island._clicked("submit", True)
    assert events == [("text", "the list")] and not island.writing


def test_the_whole_question_is_shown() -> None:
    make = SceneMaker(1.0)
    long = "I can make a table of all flats, a report to read, or keep searching and tell you what is new. " * 3
    assert make.asking(long, True).h > make.asking("Which one?", True).h + 60


def test_a_noise_does_not_answer_for_someone_who_writes() -> None:
    agent = SimpleNamespace(gate=SimpleNamespace(pending=False), _overlay=SimpleNamespace(writing=True), _busy=True,
                            _asking=True, _talking=False, utterances=queue.Queue(), _heard=None)
    spoken = SimpleNamespace(text="Thank you.", sure=0.0, started_at=0.0, during_playback=False)
    Agent.on_utterance(agent, spoken)  # type: ignore[arg-type]
    assert agent.utterances.empty()
    agent._overlay.writing = False
    Agent.on_utterance(agent, spoken)  # type: ignore[arg-type]
    assert agent.utterances.get_nowait() == "Thank you."


def test_the_time_to_answer_starts_after_the_question_was_spoken() -> None:
    ABORT_EVENT.clear()
    until = time.monotonic() + 0.5
    agent = SimpleNamespace(_answer_time=0.2, _overlay=SimpleNamespace(typing=False), utterances=queue.Queue(),
                            is_speaking=lambda: time.monotonic() < until, report=lambda *a, **k: None, tray=Tray(), _asks_in_window=False, window=None)
    threading.Timer(0.6, lambda: agent.utterances.put("the list")).start()
    assert Agent._wait_for_answer(agent) == "the list"  # type: ignore[arg-type]
