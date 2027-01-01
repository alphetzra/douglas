"""What Douglas and the user just did together. Kept in memory only and gone when Douglas closes."""

import re
import time
from collections import deque
from dataclasses import dataclass, field

import config

_REFERS = re.compile(
    r"(?i)\b(?:it|its|this|that|these|those|them|there|here|one|ones|another|again|same|instead|also|too|more|"
    r"less|now|then|next|other|others|else|still|back|first|second|last|shorter|longer|bigger|smaller)\b")
_COMPLAINT = re.compile(
    r"(?i)^\W*(?:no\b|nope|wrong|that(?:'s| is| was) (?:wrong|not|bad|terrible)|not (?:what|like)|you (?:did|have) "
    r"(?:not|n't|it wrong)|you didn'?t|that didn'?t|it didn'?t|undo|try again|do it again|again\b|fix (?:it|that|this))")
_REWORK = re.compile(
    r"(?i)^\W*(?:(?:now|please|can you|could you|ok(?:ay)?)\W+)*(?:make|rewrite|turn|keep|rephrase|change)\s+(?:it|this|that|"
    r"the (?:text|letter|tone))\b.*\b(?:short|long|formal|friend|simple|simpler|personal|polite|professional|"
    r"warm|clear|convinc|concise|word|sentence|paragraph|tone|style)\w*")


@dataclass(frozen=True)
class Done:
    goal: str
    app: str
    result: str
    steps: list[str]
    at: float = field(default_factory=time.monotonic)


class Recent:
    def __init__(self) -> None:
        self._done: deque[Done] = deque(maxlen=config.RECENT_TASKS)
        self.text = ""  # the last text Douglas wrote for the user
        self.apart = False  # the present request has nothing to do with what was before

    def add(self, goal: str, app: str, result: str, steps: list[str]) -> None:
        self._done.append(Done(goal, app, result, steps[-6:]))

    def last(self) -> Done | None:
        return self._done[-1] if self._done and time.monotonic() - self._done[-1].at < config.RECENT_S else None

    def for_prompt(self) -> str:
        """The last requests, newest last. Only the newest with its steps. Nothing if the present one stands on its own."""
        if self.apart:
            return ""
        now = time.monotonic()
        done = [d for d in self._done if now - d.at < config.RECENT_S]
        lines = [f'- "{d.goal[:200]}" in {d.app or "no program"}: {d.result}' for d in done]
        if done and done[-1].steps:
            lines.append("  its steps: " + "; ".join(done[-1].steps)[:700])
        return "\n".join(lines)

    def explained(self, goal: str) -> str:
        """The goal with what it refers to, for questions to the model without a picture."""
        last = self.last()
        if last is None or self.apart or not _REFERS.search(goal):
            return goal
        return f'{goal}\n(Just before, the user asked: "{last.goal[:300]}")'

    def is_complaint(self, goal: str) -> bool:
        return self.last() is not None and _COMPLAINT.search(goal) is not None

    def reworks_text(self, goal: str) -> bool:
        """Whether the user wants the text changed that Douglas has just written."""
        return bool(self.text) and self.last() is not None and _REWORK.search(goal) is not None
