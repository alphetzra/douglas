"""Coordinates, Set-of-Mark, safety gates, sandboxes and the full agent loop."""

import json
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from tests.conftest import MONITORS, FakeDesktop, FakeInput, FakeOverlay, make_frame
from pydantic import ValidationError

import config
from core import brains
from audio.duplex_voice import Utterance
from core import executor as executor_module
from core.airgap import SecurityError
from core.executor import (
    Executor, child_environment, resolve_in_workspace, run_command, validate_command,
)
from core.memory import EpisodicMemory
from core.privacy_guard import PrivacyBlocked
from core.safety import (
    ABORT_EVENT, INTERRUPT_EVENT, ConfirmationGate, KillSwitch, find_risk, in_corner,
    keys_are_risky,
)
from core.screen_som import Control, ScreenGeometry, WindowInfo, build_tags, select_monitor
from core.vlm_client import AgentResponse, VLMClient, VLMError
from main import Agent


def chunk(*actions: dict[str, Any], status: str = "continue") -> AgentResponse:
    return AgentResponse.model_validate(
        {"thought": "t", "speech": None, "actions": list(actions), "status": status})


# --- (a) Coordinate math ----------------------------------------------------
LAYOUTS = [
    (0, 0, 1920, 1080), (-1920, 0, 1920, 1080), (1920, -400, 3840, 2160),
    (0, 0, 2560, 1440), (0, 1080, 3440, 1440), (-1200, 0, 1200, 1920), (0, 0, 1024, 768),
]


@pytest.mark.parametrize("monitor", LAYOUTS)
def test_normalized_corners_and_centre(monitor: tuple[int, int, int, int]) -> None:
    left, top, width, height = monitor
    geometry = ScreenGeometry.fit(*monitor)
    assert geometry.normalized_to_native(0, 0) == (left, top)
    assert geometry.normalized_to_native(1000, 1000) == (left + width - 1, top + height - 1)
    assert geometry.normalized_to_native(500, 500) == (left + width // 2, top + height // 2)


@pytest.mark.parametrize("monitor", LAYOUTS)
def test_downscale_keeps_aspect_ratio(monitor: tuple[int, int, int, int]) -> None:
    geometry = ScreenGeometry.fit(*monitor)
    assert geometry.image_width <= 1280 and geometry.image_height <= 720
    assert geometry.image_width / geometry.image_height == pytest.approx(
        monitor[2] / monitor[3], rel=0.005)


@pytest.mark.parametrize("monitor", LAYOUTS)
def test_image_and_normalized_coordinates_agree(monitor: tuple[int, int, int, int]) -> None:
    geometry = ScreenGeometry.fit(*monitor)
    for nx, ny in ((123, 877), (1, 999), (640, 360)):
        x, y = geometry.native_to_image(*geometry.normalized_to_native(nx, ny))
        # Up to one native pixel of truncation plus half an image pixel of rounding.
        assert abs(x - nx * geometry.image_width / 1000) <= 1.5
        assert abs(y - ny * geometry.image_height / 1000) <= 1.5


def test_out_of_range_coordinates_are_rejected() -> None:
    with pytest.raises(ValueError):
        ScreenGeometry.fit(0, 0, 1920, 1080).normalized_to_native(1001, 5)
    with pytest.raises(ValidationError):
        chunk({"type": "click_xy", "x": 1200, "y": 5, "target": "a"})


def test_monitor_selection_uses_largest_overlap() -> None:
    assert select_monitor(MONITORS, (-1900, 10, -100, 900)) == MONITORS[1]
    assert select_monitor(MONITORS, (-100, 10, 900, 900)) == MONITORS[0]
    assert select_monitor(MONITORS, (0, 0, 0, 0)) == MONITORS[0]


# --- (b) Set-of-Mark --------------------------------------------------------
def test_tags_map_to_native_centres_in_reading_order(desktop: FakeDesktop) -> None:
    tags, _ = build_tags(desktop.items, ScreenGeometry.fit(*MONITORS[0]))
    assert [(t.center_x, t.center_y, t.label, t.role) for t in tags.values()] == [
        (300, 120, "Search", "Edit"), (650, 120, "Delete", "Button"),
        (150, 320, "Open", "Button")]
    assert list(tags) == [1, 2, 3]


def test_tags_skip_offscreen_tiny_duplicate_and_hidden() -> None:
    geometry = ScreenGeometry.fit(*MONITORS[1])
    tags, _ = build_tags([
        Control("other monitor", "Button", (10, 10, 60, 60)),
        Control("tiny", "Button", (-1000, 10, -998, 12)),
        Control("", "Button", (-500, 10, -400, 50)),
        Control("Named", "Button", (-500, 10, -400, 50)),
        Control("covered", "Button", (-1900, 500, -1800, 540)),
        Control("clipped", "Button", (-1950, 900, -1900, 940)),
    ], geometry, hidden=[(-1920, 450, -1700, 600)])
    assert [t.label for t in tags.values()] == ["Named", "clipped"]
    assert tags[2].center_x == -1910  # centre of the visible part


def test_badges_are_drawn_on_a_copy(desktop: FakeDesktop) -> None:
    frame = make_frame(desktop)
    assert frame.image.size == (1280, 720)
    assert len(frame.image.getcolors(100_000) or []) > 3
    assert "[2] Button: Delete" in frame.tag_list()


# --- (c) Safety -------------------------------------------------------------
@pytest.mark.parametrize("label", [
    "Delete", "De&lete", "DELETE ALL", "btnDelete", "delete_all", "Del\u200bete", "Remove",
    "Pay now", "Purchase", "Send", "Transfer", "Submit", "Install", "Format", "rm -rf /",
    "Löschen", "Endgültig löschen", "Entfernen", "Senden", "Jetzt kaufen", "Bezahlen",
    "Zahlungspflichtig bestellen", "Installieren", "Überweisen", "Formatieren"])
def test_risky_labels_are_found(label: str) -> None:
    assert find_risk(label)


@pytest.mark.parametrize("label", ["Open", "Save", "Sender", "Payload", "Information", "Cancel",
                                   "Speichern", "Bearbeiten", "Absender", "Abbrechen", ""])
def test_harmless_labels_are_not(label: str) -> None:
    assert find_risk(label) is None


class Harness:
    def __init__(self, desktop: FakeDesktop, driver: FakeInput, workspace: Path) -> None:
        self.desktop, self.driver = desktop, driver
        self.prompts: list[str] = []
        self.answer: str | None = None
        self.gate = ConfirmationGate(self._notify, timeout_s=0.15, arm_delay_s=0)
        self.executor = Executor(desktop, driver, self.gate, MONITORS, lambda x, y: None,
                                 workspace, settle_s=0)

    def _notify(self, text: str | None) -> None:
        if text is not None:
            self.prompts.append(text)
            if self.answer:
                self.gate.offer_key(self.answer)

    def run(self, *actions: dict[str, Any]) -> Any:
        return self.executor.execute(chunk(*actions).actions, make_frame(self.desktop))


@pytest.fixture
def harness(desktop: FakeDesktop, driver: FakeInput, tmp_path: Path) -> Harness:
    return Harness(desktop, driver, tmp_path)


def test_batch_runs_in_order(harness: Harness) -> None:
    outcome = harness.run({"type": "click_tag", "tag": 1}, {"type": "type_text", "text": "hi"},
                          {"type": "press_key", "key": "enter"})
    assert outcome.stopped == "completed" and not harness.prompts
    assert harness.driver.log == [("click", 300, 120, 1), ("type", "hi"), ("press", "enter")]


@pytest.mark.parametrize("answer,stopped,clicks", [("y", "completed", 1), ("n", "denied", 0),
                                                   (None, "denied", 0)])
def test_risky_click_needs_approval(harness: Harness, answer: str | None, stopped: str,
                                    clicks: int) -> None:
    harness.answer = answer
    outcome = harness.run({"type": "click_tag", "tag": 2}, {"type": "wait", "seconds": 0.1})
    assert outcome.stopped == stopped and len(harness.driver.log) == clicks
    assert "Delete" in harness.prompts[0]


def test_denial_drops_the_rest_of_the_chunk(harness: Harness) -> None:
    harness.answer = "n"
    harness.run({"type": "click_tag", "tag": 2}, {"type": "type_text", "text": "x"})
    assert harness.driver.log == []


def test_live_label_overrides_what_the_model_claims(harness: Harness) -> None:
    harness.desktop.live_labels = ["Alle löschen"]
    outcome = harness.run({"type": "click_xy", "x": 500, "y": 500, "target": "OK button"})
    assert outcome.stopped == "denied" and harness.driver.log == []


def test_stale_badge_stops_the_chunk(harness: Harness) -> None:
    harness.desktop.live_labels = ["Something else"]
    outcome = harness.run({"type": "wait", "seconds": 0.1}, {"type": "click_tag", "tag": 3})
    assert outcome.stopped == "changed" and harness.driver.log == []


@pytest.mark.parametrize("action,setup", [
    ({"type": "press_key", "key": "delete"}, {}),
    ({"type": "hotkey", "keys": ["win", "r"]}, {}),
    ({"type": "hotkey", "keys": ["altleft", "f4"]}, {}),
    ({"type": "press_key", "key": "enter"}, {"focused": ["Send"]}),
    ({"type": "press_key", "key": "space"}, {"focused": ["Löschen"]}),
    ({"type": "press_key", "key": "enter"}, {"process": "slack"}),
    ({"type": "type_text", "text": "hello\n"}, {"process": "discord"}),
    ({"type": "type_text", "text": "dir"}, {"process": "windowsterminal"}),
    ({"type": "press_key", "key": "return"}, {"process": "powershell"}),
])
def test_keyboard_cannot_bypass_the_gate(harness: Harness, action: dict[str, Any],
                                         setup: dict[str, Any]) -> None:
    harness.desktop.focused = setup.get("focused", [])
    harness.desktop.window = WindowInfo(1, "w", setup.get("process", "editor"), (0, 0, 9, 9))
    assert harness.run(action).stopped == "denied"
    assert len(harness.prompts) == 1 and harness.driver.log == []


def test_window_switch_during_confirmation_cancels(harness: Harness) -> None:
    def notify(text: str | None) -> None:
        if text:
            harness.desktop.window = WindowInfo(2, "Other", "other", (0, 0, 9, 9))
            harness.gate.offer_key("y")

    harness.gate._notify = notify
    assert harness.run({"type": "click_tag", "tag": 2}).stopped == "changed"
    assert harness.driver.log == []


def test_blocked_window_stops_actions(harness: Harness) -> None:
    harness.desktop.window = WindowInfo(1, "My Vault - Bitwarden", "x", (0, 0, 9, 9))
    with pytest.raises(PrivacyBlocked):
        harness.run({"type": "type_text", "text": "x"})
    assert harness.driver.log == []


# Gate details
def test_gate_ignores_synthetic_and_early_keys() -> None:
    now = [0.0]
    gate = ConfirmationGate(lambda text: None, timeout_s=5, arm_delay_s=1, clock=lambda: now[0])
    result: list[bool] = []
    thread = threading.Thread(target=lambda: result.append(gate.request("x")))
    thread.start()
    while not gate.pending:
        time.sleep(0.001)
    assert not gate.offer_key("y")  # still arming
    now[0] = 2
    assert not gate.offer_key("y", injected=True)
    gate.offer_voice("confirm action", started_at=1.5, during_playback=True)
    gate.offer_voice("confirm action", started_at=0.5, during_playback=False)
    gate.offer_voice("please confirm action now", started_at=1.5, during_playback=False)
    assert gate.pending and not result
    gate.offer_voice("Confirm action.", started_at=1.5, during_playback=False)
    thread.join(2)
    assert result == [True]
    assert not gate.offer_key("y")  # nothing pending


def test_gate_spoken_refusal_and_abort() -> None:
    gate = ConfirmationGate(
        lambda text: gate.offer_voice("no, cancel", 0, True) if text else None, arm_delay_s=0)
    assert gate.request("x") is False
    ABORT_EVENT.set()
    assert gate.request("x") is False


# Kill switch
def test_double_escape(harness: Harness) -> None:
    calls: list[int] = []
    switch = KillSwitch(harness.gate, lambda: calls.append(1))
    assert not switch.press_escape(1.0)
    assert not switch.press_escape(1.1)  # auto-repeat of a held key
    switch.release_escape()
    assert not switch.press_escape(2.0)  # too slow
    switch.release_escape()
    assert switch.press_escape(2.2)
    assert ABORT_EVENT.is_set() and calls == [1]


def test_abort_and_interrupt_stop_a_running_chunk(harness: Harness) -> None:
    for event, reason in ((ABORT_EVENT, "aborted"), (INTERRUPT_EVENT, "interrupted")):
        event.clear()
        threading.Timer(0.1, event.set).start()
        began = time.monotonic()
        outcome = harness.run({"type": "wait", "seconds": 5}, {"type": "type_text", "text": "x"})
        assert outcome.stopped == reason and time.monotonic() - began < 1
        assert harness.driver.log == []
        event.clear()


def test_mouse_corner_aborts(harness: Harness) -> None:
    harness.driver.pointer = (-1920, 0)
    assert harness.run({"type": "type_text", "text": "x"}).stopped == "aborted"
    assert not in_corner((960, 0), MONITORS)


def test_agent_cannot_trip_its_own_corner_failsafe(harness: Harness) -> None:
    harness.run({"type": "click_xy", "x": 0, "y": 0, "target": "menu"})
    assert harness.driver.log == [("click", 3, 3, 1)]


def test_key_aliases() -> None:
    assert keys_are_risky(["ShiftLeft", "DEL"]) and not keys_are_risky(["ctrl", "a"])


# Sandboxes
@pytest.mark.parametrize("path", [
    "../secret", "..\\..\\x", "C:\\Windows\\win.ini", "C:x", "/etc/passwd", "\\\\host\\share\\f",
    "//host/share/f", "~/.ssh/id_rsa", "a/../../x", "file.txt:stream", "NUL", "sub/con.txt", ".",
])
def test_path_traversal_is_refused(tmp_path: Path, path: str) -> None:
    with pytest.raises(SecurityError):
        resolve_in_workspace(path, tmp_path)


def test_file_tools(harness: Harness, tmp_path: Path) -> None:
    write = {"type": "write_file", "path": "notes/a.txt", "content": "password: hunter2 ok"}
    outcome = harness.run(write, {"type": "read_file", "path": "notes/a.txt"})
    assert outcome.stopped == "completed"
    assert "hunter2" not in outcome.history[-1].output
    assert harness.run(write).stopped == "denied"  # overwriting needs approval
    bad = harness.run({"type": "write_file", "path": "run.bat", "content": "x"})
    assert bad.stopped == "failed" and not (tmp_path / "run.bat").exists()


def test_symlink_escape_is_refused(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    inside = tmp_path / "workspace"
    outside.mkdir()
    inside.mkdir()
    try:
        (inside / "link").symlink_to(outside, target_is_directory=True)
    except OSError:
        import _winapi

        _winapi.CreateJunction(str(outside), str(inside / "link"))
    with pytest.raises(SecurityError):
        resolve_in_workspace("link/file.txt", inside)


@pytest.mark.parametrize("command", [
    "cmd /c dir", "CMD.EXE", "powershell -c x", "bash -c x", "curl 127.0.0.1", "python -c 1",
    "whoami https://example.com", "whoami \\\\host\\share", "whoami\ndel x", "", "no-such-tool"])
def test_dangerous_commands_are_refused(command: str) -> None:
    with pytest.raises(SecurityError):
        validate_command(command)


def test_shell_always_asks_and_never_interprets(harness: Harness) -> None:
    assert harness.run({"type": "run_shell", "command": "whoami"}).stopped == "denied"
    harness.answer = "y"
    outcome = harness.run({"type": "run_shell", "command": "whoami"})
    assert outcome.stopped == "completed" and outcome.history[0].output
    assert validate_command("whoami & del x")[1:] == ["&", "del", "x"]


def test_slow_command_is_killed_on_abort(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    monkeypatch.setattr(executor_module, "is_gui_program", lambda path: False)
    monkeypatch.setattr(config, "WORKSPACE_DIR", Path(__file__).parent)
    argv = [sys.executable, "-c", "import time; time.sleep(30)"]
    assert run_command(argv, timeout_s=0.3) == (False, "stopped: timed out")
    threading.Timer(0.2, ABORT_EVENT.set).start()
    assert run_command(argv) == (False, "stopped: aborted")


def test_child_environment_has_no_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MY_API_KEY", "x")
    env = child_environment()
    assert "MY_API_KEY" not in env and env["HTTPS_PROXY"].startswith("http://127.0.0.1")


# --- Schema -----------------------------------------------------------------
@pytest.mark.parametrize("bad", [
    {"type": "eval", "code": "1"}, {"type": "click_tag"}, {"type": "click_tag", "tag": 1, "z": 1},
    {"type": "click_xy", "x": 1, "y": 1}, {"type": "wait", "seconds": 999}])
def test_invalid_actions_are_rejected(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        chunk(bad)


def test_the_batch_length_is_limited() -> None:
    with pytest.raises(ValidationError):
        chunk(*[{"type": "wait", "seconds": 1}] * (config.MAX_ACTIONS_PER_CHUNK + 1))


# --- (d) Whole loop over a real loopback socket -----------------------------
class FakeOllama:
    """Speaks the Ollama protocol on 127.0.0.1 and replays scripted replies."""

    def __init__(self) -> None:
        self.replies: list[str] = []
        self.requests: list[dict[str, Any]] = []
        self.delay_s = 0.0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None: ...

            def _send(self, body: bytes) -> None:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                gb = 1024**3
                self._send(json.dumps({"cloud": {"disabled": True}, "models": [
                    {"name": config.BUILD_MODEL, "size": 11 * gb, "size_vram": 11 * gb}]}).encode())

            def do_POST(self) -> None:
                size = int(self.headers["Content-Length"])
                body = json.loads(self.rfile.read(size))
                if body["prompt"].endswith(brains.THINK):
                    self._send(b'{"response": "I see.", "done": true}\n')
                    return
                outer.requests.append(body)
                text = outer.replies.pop(0)
                self.send_response(200)
                self.end_headers()
                try:
                    for start in range(0, len(text), 20):
                        line = {"response": text[start:start + 20], "done": False}
                        self.wfile.write(json.dumps(line).encode() + b"\n")
                        self.wfile.flush()
                        time.sleep(outer.delay_s)
                    self.wfile.write(b'{"done": true, "total_duration": 5000000}\n')
                except OSError:  # the client cancelled
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def script(self, *responses: AgentResponse) -> None:
        self.replies += [r.model_dump_json() for r in responses]


@pytest.fixture
def ollama() -> Iterator[FakeOllama]:
    server = FakeOllama()
    yield server
    server.server.shutdown()
    server.server.server_close()


@pytest.fixture
def agent(ollama: FakeOllama, desktop: FakeDesktop, driver: FakeInput, tmp_path: Path
          ) -> Iterator[Agent]:
    vlm = VLMClient(ollama.url)
    yield Agent(vlm, desktop, EpisodicMemory(tmp_path / "memory.db"), driver, MONITORS,
                FakeOverlay(), capture=lambda: make_frame(desktop))  # type: ignore[arg-type]
    vlm.close()


SEARCH = chunk({"type": "click_tag", "tag": 1}, {"type": "type_text", "text": "cats"},
               {"type": "press_key", "key": "enter"})


def test_full_task_and_memory_recall(agent: Agent, ollama: FakeOllama, driver: FakeInput) -> None:
    ollama.script(SEARCH, chunk(status="done"), chunk(status="done"))
    assert agent.run_task("search for cats") == "done"
    assert [entry[0] for entry in driver.log] == ["click", "type", "press"]
    request = ollama.requests[0]
    assert request["model"] == config.BUILD_MODEL and request["format"]["type"] == "object"
    assert len(request["images"]) == 1 and "[img-0]" in request["prompt"]
    assert "pressed enter" in ollama.requests[1]["prompt"]
    agent.run_task("search for dogs and cats")
    recalled = ollama.requests[2]["prompt"]
    assert "SIMILAR TASKS" in recalled and "click_tag" in recalled


def test_malformed_reply_is_retried_once(agent: Agent, ollama: FakeOllama) -> None:
    ollama.replies += ['{"thought": "x"}', chunk(status="done").model_dump_json()]
    assert agent.run_task("g") == "done"
    ollama.replies += ["nonsense", "nonsense"]
    assert agent.run_task("g") == "error"


def test_two_denials_end_the_task(agent: Agent, ollama: FakeOllama, driver: FakeInput,
                                  tmp_path: Path) -> None:
    agent.gate._timeout_s = 0.1
    delete = chunk({"type": "click_tag", "tag": 2})
    ollama.script(delete, delete)
    assert agent.run_task("clean up") == "cancelled"
    assert driver.log == []
    assert EpisodicMemory(tmp_path / "memory.db").retrieve("editor", "clean up") == []


def test_abort_cancels_generation_quickly(agent: Agent, ollama: FakeOllama) -> None:
    ollama.delay_s = 0.2
    ollama.script(SEARCH)
    threading.Timer(0.4, ABORT_EVENT.set).start()
    began = time.monotonic()
    assert agent.run_task("g") == "aborted"
    assert time.monotonic() - began < 1.5


def test_spoken_correction_reaches_the_next_prompt(agent: Agent, ollama: FakeOllama) -> None:
    ollama.delay_s = 0.05
    ollama.script(SEARCH, chunk(status="done"))

    def speak() -> None:
        agent.on_speech_start()
        agent.on_utterance(Utterance("search for birds instead", time.monotonic(), False))

    threading.Timer(0.2, speak).start()
    assert agent.run_task("search for cats") == "done"
    assert "search for birds instead" in ollama.requests[-1]["prompt"]


def test_spoken_stop_cancels(agent: Agent, ollama: FakeOllama) -> None:
    ollama.delay_s = 0.05
    ollama.script(SEARCH)
    threading.Timer(0.2, lambda: (agent.on_speech_start(), agent.on_utterance(
        Utterance("Stop.", time.monotonic(), False)))).start()
    assert agent.run_task("search for cats") == "aborted"


def test_window_switch_while_thinking_discards_the_answer(
        agent: Agent, ollama: FakeOllama, desktop: FakeDesktop, driver: FakeInput) -> None:
    ollama.delay_s = 0.05
    ollama.script(SEARCH, chunk(status="done"))

    def switch() -> None:
        desktop.window = WindowInfo(9, "Other", "other", (0, 0, 1920, 1080))

    threading.Timer(0.2, switch).start()
    agent.run_task("g")
    assert driver.log == []


def test_missing_model_is_explained(ollama: FakeOllama) -> None:
    client = VLMClient(ollama.url, model="absent")
    with pytest.raises(VLMError, match="absent is not installed"):
        client.check_ready()
    client.close()


def test_vram_budget(ollama: FakeOllama, monkeypatch: pytest.MonkeyPatch) -> None:
    client = VLMClient(ollama.url)
    assert client.vram_warning() is None
    monkeypatch.setattr(config, "VRAM_LIMIT_GB", 10)
    assert "over 10 GB" in (client.vram_warning() or "")
    client.close()
