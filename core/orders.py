"""Understands an order before any work starts: what is wanted, and what has to be asked first."""

import re
from collections.abc import Callable
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from core.vlm_client import VLMClient

_MAY_BE_WORK = re.compile(
    r"(?i)\b(?:spreadsheet|table|list|excel|overview|compar\w*|collect|gather|find (?:me )?(?:all|the best|"
    r"some|every)|for (?:rent|sale|hire)|find (?:me )?(?:the )?(?:\d|an? |some |best)|best (?:\w+ )?(?:deals?|offers?)|deals?|all (?:the )?(?:current|open|available)|research|writ\w*|draft|compos\w*|letter|essay|"
    r"report|article|text|poem|story|speech|summary|post|blog|cv|resume)\b")


class Order(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["table of real items from the web", "text to be written", "something else"]
    questions: list[Annotated[str, Field(min_length=6, max_length=110)]] = Field(max_length=2)
    assumptions: str = Field(max_length=160)


_PROMPT = """You take an order from the user, as an excellent assistant would. Decide what is wanted.
kind: "table of real items from the web" if current, real things have to be found online and compared, such as
postings, products, flats, events or places. "text to be written" if the user wants a text that you
compose, longer than a short message. "something else" for everything done by operating a program,
including typing a given text, short messages, drawing, calculating, sorting or opening something.
questions: only for a table: at most 2 short questions whose answers would really change the result, such as
the level, the price limit or how far around. Never ask what the order already says, for the format or
the file name. Empty if the order is clear, and always empty for the other kinds.
assumptions: what you take if the user has no preference, as a short phrase after "I take", such as "all
levels and full-time or part-time". Empty if there are no questions."""


def understand(vlm: VLMClient, goal: str, cancelled: Callable[[], bool]) -> Order | None:
    """None for ordinary tasks, without asking the model where the words already say so."""
    if not _MAY_BE_WORK.search(goal):
        return None
    order = vlm.ask(Order, _PROMPT, f"ORDER: {goal}", cancelled)
    return order if order is not None and order.kind != "something else" else None


_GO = re.compile(r"(?i)^\W*(?:(?:(?:just|ok(?:ay)?|yes|please)\W+)*(?:go|start|begin|do it|go ahead|yes|ok(?:ay)?|"
                 r"no(?:pe)?|whatever|any(?:thing)?|all|sounds good|fine|no preference|you (?:decide|choose)|"
                 r"doesn'?t matter|don'?t care))\W*$")


def is_go(answer: str) -> bool:
    """Whether the user leaves the details to Douglas."""
    return not answer.strip() or _GO.match(answer) is not None
