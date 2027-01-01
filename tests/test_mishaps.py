"""No single mistake may end Douglas."""

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

import config
import main
from core import mishaps
from core.memory import EpisodicMemory
from tests.conftest import MONITORS, FakeDesktop, FakeInput, FakeOverlay, make_frame


def test_started_from_the_icon_it_can_print_every_language() -> None:
    code = ("from core import mishaps; mishaps.speak_every_language(); "
            "print('[douglas] Looking closer at LOT Krak\\u00f3w \\u2192 \\u0141\\u00f3d\\u017a \\u202f \\U0001f600 \\udc00')")
    plain = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    done = subprocess.run([sys.executable, "-c", code], cwd=config.ROOT, env=plain, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.PIPE, text=True)
    assert done.returncode == 0, done.stderr


def test_main_does_that_before_anything_is_printed() -> None:
    source = (config.ROOT / "main.py").read_text("utf-8").split("\ndef main() -> int:")[1]
    assert source.index("mishaps.speak_every_language()") < source.index("print(")


def test_an_error_in_a_task_is_told_and_the_next_task_works(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desktop, overlay = FakeDesktop(), FakeOverlay()
    agent = main.Agent(None, desktop, EpisodicMemory(tmp_path / "m.db"), FakeInput(), MONITORS, overlay,  # type: ignore[arg-type]
                       lambda: make_frame(desktop), lambda: ())
    results: list[Any] = [KeyError("my secret words"), "done"]

    def run(goal: str) -> Any:
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result
    monkeypatch.setattr(agent, "_run", run)
    monkeypatch.setattr(agent, "_look_it_up", lambda goal: False)
    monkeypatch.setattr(agent, "_practise_for", lambda goal: False)
    assert agent.run_task("first") == "error" and not agent.busy
    assert overlay.looks[-1] == ("failed", "Something went wrong inside me")
    assert agent.run_task("second") == "done"
    noted = config.MISHAPS_FILE.read_text("utf-8")
    assert "KeyError while working on a request" in noted and "in run" in noted and "secret" not in noted


def test_noting_an_error_never_fails(tmp_path: Path) -> None:
    mishaps.note(ValueError("x"), "testing", tmp_path)  # a folder instead of a file


def test_the_model_server_is_looked_after_before_each_request(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desktop, order = FakeDesktop(), []
    agent = main.Agent(None, desktop, EpisodicMemory(tmp_path / "m.db"), FakeInput(), MONITORS, FakeOverlay(),  # type: ignore[arg-type]
                       lambda: make_frame(desktop), lambda: ())
    agent.revive = lambda: order.append("alive")
    monkeypatch.setattr(agent, "_run", lambda goal: order.append(goal) or "done")
    agent.run_task("hello")
    assert order == ["alive", "hello"]
