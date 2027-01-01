"""Notices when the agent goes round in circles, so it stops instead of looping."""

from collections import deque
from typing import Literal

import config
from core.screen_som import Fingerprint, Frame
from core.vlm_client import ActionStep, ClickTag, DoubleClickTag

Verdict = Literal["ok", "warn", "stop"]
# These rightly leave the screen as it is.
_INVISIBLE = frozenset({"wait", "run_shell", "read_file", "write_file",
                        "clipboard_get", "clipboard_set"})


class LoopGuard:
    def __init__(self) -> None:
        self._tried: list[tuple[str, Fingerprint]] = []
        self._failures: deque[bool] = deque(maxlen=config.LOOP_WINDOW)
        self._streak = 0  # turns in a row that began on a screen seen before

    def check(self, actions: list[ActionStep], frame: Frame) -> Verdict:
        """Judge the planned actions against what was already tried."""
        screen = frame.fingerprint
        if screen is None or not actions or all(a.type == "wait" for a in actions):
            return "ok"
        plan = repr([self._describe(action, frame) for action in actions])
        seen = [old for old, before in self._tried
                if screen.changed_cells(before) <= config.UNCHANGED_CELLS]
        self._tried.append((plan, screen))
        if not all(action.type in _INVISIBLE for action in actions):
            self._streak = self._streak + 1 if seen else 0
        repeats = seen.count(plan)
        if repeats >= config.LOOP_REPEATS or self._streak >= config.LOOP_SEEN_SCREENS:
            return "stop"
        if repeats or self._streak >= config.LOOP_SEEN_SCREENS // 2:
            return "warn"
        return "ok"

    def is_new(self, frame: Frame) -> bool:
        """Whether nothing was tried on this screen yet, so no plan for it can be a repetition."""
        return frame.fingerprint is None or all(
            frame.fingerprint.changed_cells(before) > config.UNCHANGED_CELLS
            for _, before in self._tried)

    @property
    def is_calm(self) -> bool:
        """Whether the task went straight ahead, without failures or trying the same screen again."""
        return not any(self._failures) and self._streak < 2

    def record(self, had_effect: bool) -> Verdict:
        """Note how a turn went. Small screen changes can hide that nothing works."""
        self._failures.append(not had_effect)
        failures = sum(self._failures)
        if failures >= config.LOOP_FAILURES:
            return "stop"
        return "warn" if failures == config.LOOP_FAILURES - 1 and not had_effect else "ok"

    @staticmethod
    def _describe(action: ActionStep, frame: Frame) -> object:
        # Badge numbers move between screens; what they point at does not.
        if isinstance(action, (ClickTag, DoubleClickTag)) and action.tag in frame.tags:
            tag = frame.tags[action.tag]
            return action.type, tag.role, tag.label, tag.center_x, tag.center_y
        return action.model_dump()
