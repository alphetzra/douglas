"""Where a task belongs, decided before looking at the screen.

What happens to be open distracts the model: it clicks what it sees. Asked without a picture and with
a list of the real choices, it knows quite well where an experienced user would go.
"""

import re
from collections.abc import Callable, Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from core.apps import InstalledApp
from core.vlm_client import VLMClient
from core.windows_pages import CONTENTS, PAGES


class Route(BaseModel):
    model_config = ConfigDict(extra="forbid")

    why: str = Field(max_length=120)
    where: Literal["the program in front", "windows settings", "another program"]
    page: Literal[(*PAGES, "")]  # type: ignore[valid-type]
    program: str = Field(max_length=60)


_PROMPT = """You know Windows 11 very well. Say where an experienced user starts for a request.
why: in at most 12 words, what has to be changed or used.
where: "windows settings" for everything about the computer itself: how it looks, sounds, sleeps, connects,
notifies, starts, its language, storage, version, default or installed programs. "another program" if a
program other than the one in front is needed. "the program in front" if the request is about what is
open there now, about its content, or continues what was done just before.
page: for windows settings, the page where exactly this is changed, else "".
program: for another program, its exact name from the list, else "". Files and folders: File Explorer.
Websites, web searches and videos: the browser.
The request is what the user wants; do not invent more."""

_OF_PROGRAM = re.compile(r"(?i)uninstall|readme|help|documentation|website|release notes|\bsetup\b|repair")


def route(vlm: VLMClient, goal: str, in_front: str, earlier: str, installed: Sequence[InstalledApp],
          cancelled: Callable[[], bool]) -> Route | None:
    names = sorted({app.name for app in installed if not _OF_PROGRAM.search(app.name)})[:120]
    return vlm.ask(Route, f"{_PROMPT}\n\nPAGES OF THE WINDOWS SETTINGS:\n{CONTENTS}", "\n".join([
        f"PROGRAMS: {', '.join([*names, 'File Explorer'])}", f"IN FRONT: {in_front}",
        *([f"JUST BEFORE: {earlier}"] if earlier else []), f"REQUEST: {goal}"]), cancelled)
