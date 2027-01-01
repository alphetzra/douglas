"""An answer of the model that can be used while it is still being written.

Each finished step is available at once. The caller decides which steps are safe to run early.
"""

import json
import re
import threading
import time
from collections.abc import Callable

from pydantic import TypeAdapter, ValidationError

from core.vlm_client import ActionStep, AgentResponse, NextStep, VLMError, single_steps

_STEP: TypeAdapter[ActionStep] = TypeAdapter(ActionStep)
# Quotes inside a text are escaped there, so these can only match the real keys.
_THOUGHT = re.compile(r'"thought"\s*:\s*("(?:[^"\\]|\\.)*")')
_SPEECH = re.compile(r'"speech"\s*:\s*("(?:[^"\\]|\\.)*"|null)')
_STATUS = re.compile(r'"status"\s*:\s*"(\w+)"')
_ACTIONS = re.compile(r'"actions"\s*:\s*\[')
_PLAN = re.compile(r'"next"\s*:\s*\[')


class LiveAnswer:
    """Filled by the thread that talks to the model, read by the one that acts."""

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._text = ""
        self._steps: list[ActionStep] = []
        self._scan: int | None = None  # where the next step starts
        self._closed = False  # all steps are written
        self._finished = False
        self._answer: AgentResponse | None = None
        self._problem: Exception | None = None
        self._taken = 0
        self.given_up = False

    # Written by the thread that reads from the server
    def feed(self, piece: str) -> None:
        with self._changed:
            self._text += piece
            self._read_steps()
            self._changed.notify_all()

    def restart(self) -> None:
        """The first try was unusable and the model writes again."""
        with self._changed:
            if not self._taken:
                self._text, self._steps, self._scan, self._closed = "", [], None, False

    def finish(self, answer: AgentResponse | None, problem: Exception | None = None) -> None:
        with self._changed:
            self._answer, self._problem, self._finished = answer, problem, True
            self._changed.notify_all()

    def _read_steps(self) -> None:
        if self._closed:
            return
        if self._scan is None:
            begin = _ACTIONS.search(self._text)
            if begin is None:
                return
            self._scan = begin.end()
        while True:
            while self._scan < len(self._text) and self._text[self._scan] in " \t\r\n,":
                self._scan += 1
            if self._text[self._scan:self._scan + 1] == "]":
                self._closed = True
                return
            try:
                value, self._scan = json.JSONDecoder().raw_decode(self._text, self._scan)
                self._steps += single_steps([_STEP.validate_python(value)])
            except json.JSONDecodeError:
                return  # not complete yet
            except ValidationError:
                self._scan = len(self._text) + 10**9  # the full answer will explain the mistake
                return

    # Used by the thread that acts
    def _wait(self, ready: Callable[[], bool], stop: Callable[[], bool]) -> bool:
        with self._changed:
            while not ready() and not self._finished:
                if stop():
                    self.given_up = True
                    return False
                self._changed.wait(0.02)
        return True

    def head(self, stop: Callable[[], bool]) -> tuple[str, str, str | None] | None:
        """Thought, status and speech, as soon as the first step can follow. None if stopped."""
        if not self._wait(lambda: self._scan is not None, stop):
            return None
        status = _STATUS.search(self._text[:self._scan or None])
        if status is None:
            return None  # the steps came before the status, so nothing may start early
        thought, speech = _THOUGHT.search(self._text), _SPEECH.search(self._text)
        return (json.loads(thought[1]) if thought else "", status[1],
                json.loads(speech[1]) if speech else None)

    def step(self, number: int, stop: Callable[[], bool]) -> ActionStep | None:
        """Step ``number`` (from 0) once it is written, or None if there is none."""
        if not self._wait(lambda: len(self._steps) > number or self._closed, stop):
            return None
        with self._changed:
            if number >= len(self._steps):
                return None
            self._taken = max(self._taken, number + 1)
            return self._steps[number]

    def response(self, stop: Callable[[], bool]) -> AgentResponse | None:
        """The answer without what is planned for later. None if stopped."""
        if not self._wait(lambda: self._closed, stop):
            return None
        if self._closed and not self._finished:
            head = self.head(stop)
            if head is not None:
                # Every step was checked when it was read, and click_tags may be long when written out.
                return AgentResponse.model_construct(
                    thought=head[0], speech=head[2], status=head[1], actions=list(self._steps),
                    next=[])
        if not self._wait(lambda: False, stop):
            return None
        if self._problem is not None:
            if self._taken:  # what was done is done; the next look decides how to go on
                return AgentResponse.model_construct(thought="", speech=None, status="continue", next=[],
                                                     actions=self._steps[:self._taken])
            raise self._problem if isinstance(self._problem, VLMError) else VLMError(str(self._problem))
        return self._answer

    def planned(self, number: int, patience_s: float) -> NextStep | None:
        """Step ``number`` (from 0) of the plan for the next screen, once it is written."""
        deadline = time.monotonic() + patience_s
        with self._changed:
            while True:
                steps, complete = self._read_plan()
                if len(steps) > number:
                    return steps[number]
                left = deadline - time.monotonic()
                if complete or self._finished or left <= 0:
                    return None
                self._changed.wait(min(left, 0.02))

    def _read_plan(self) -> tuple[list[NextStep], bool]:
        begin = _PLAN.search(self._text, self._scan or 0) if self._closed else None
        steps: list[NextStep] = []
        if begin is None:
            return steps, False
        at = begin.end()
        while True:
            while at < len(self._text) and self._text[at] in " \t\r\n,":
                at += 1
            if self._text[at:at + 1] == "]":
                return steps, True
            try:
                value, at = json.JSONDecoder().raw_decode(self._text, at)
                steps.append(NextStep.model_validate(value))
            except json.JSONDecodeError:
                return steps, False
            except ValidationError:
                return steps, True

    def give_up(self) -> None:
        self.given_up = True
