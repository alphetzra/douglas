"""Notices details the model made up, so that Douglas asks instead of guessing.

A small model rather invents "2 people at 19:00" than admits that nobody told it. Numbers can
be checked by code: each must come from the user, from the screen or from the calendar.
"""

import re
from collections.abc import Iterable, Sequence
from datetime import date

from core.done_check import _MONTHS, find_dates
from core.screen_som import Frame
from core.vlm_client import ActionStep, Choose, SetField

_WORDS = {word: number for number, word in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen twenty".split())}
_WORDS |= {"thirty": 30, "forty": 40, "fifty": 50, "couple": 2, "both": 2,
           "pair": 2, "dozen": 12, "noon": 12, "midday": 12, "midnight": 0, "half": 30,
           "quarter": 15, "first": 1, "second": 2, "third": 3, "single": 1, "alone": 1, "me": 1}
_RELATIVE = re.compile(r"(?i)\b(?:today|tonight|tomorrow|week|weekend|month|year|day after|"
                       r"(?:mon|tues|wednes|thurs|fri|satur|sun)day)\b")
_FREE = re.compile(r"(?i)\b(?:you (?:decide|choose|pick)|up to you|any(?:thing)?|whatever|"
                   r"surprise me|don'?t care|does(?:n'?t| not) matter)\b")


def _numbers(text: str) -> set[int]:
    return {int(number) for number in re.findall(r"\d{1,9}", text)}


def is_invented(value: str, told: str, seen: str = "") -> bool:
    """Whether a value holds a number that neither the user nor the screen explains."""
    sources = f"{told} {seen}"
    wanted = _numbers(value)
    if not wanted or len(value) > 40 or _FREE.search(told):  # long texts are writing, not details
        return False
    known = _numbers(sources) | {0}
    words = re.findall(r"[a-z]+", sources.lower())
    known |= {_WORDS[word] for word in words if word in _WORDS}
    known |= {i for i, month in enumerate(_MONTHS, start=1)
              if any(word in (month, month[:3]) for word in words)}
    known |= {number + 12 for number in known if number <= 12}  # half past seven is 19:30
    if "quarter" in words:
        known |= {45} | {number - 1 for number in known if number > 0}  # a quarter to eight
    known |= {date.today().year, date.today().year + 1}
    if _RELATIVE.search(sources) and re.search(r"\d{4}|\d[./-]\d", value):
        return False  # a date worked out from "next Friday"
    # A phone or card number may be grouped differently.
    joined = re.sub(r"\D", "", value)
    return not wanted <= known and not (len(joined) > 4 and joined in re.sub(r"\D", "", sources))


def invented_fields(actions: Iterable[ActionStep], frame: Frame, told: str) -> list[str]:
    """Names of the fields that would get a detail nobody mentioned."""
    # What a field holds now may be an earlier invention, so states do not count as a source.
    seen = " ".join([*frame.texts, *(tag.label for tag in frame.tags.values())])
    found: list[str] = []
    for action in actions:
        if isinstance(action, SetField):
            value = action.text
        elif isinstance(action, Choose) and action.tag is not None:
            value = action.option
        else:
            continue
        tag = frame.tags.get(action.tag)
        if tag is not None and tag.label and is_invented(value, told, seen):
            found.append(tag.label[:40])
    return list(dict.fromkeys(found))


def question_for(fields: Sequence[str]) -> str:
    names = fields[0] if len(fields) == 1 else f"{', '.join(fields[:-1])} and {fields[-1]}"
    return f"I am missing a detail. What should I enter for {names}?"



_CONTACTS = (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), re.compile(r"(?:https?://|www\.)\S+"),
             re.compile(r"\+?\d[\d ()/-]{6,}\d"))


def made_up_details(actions: Iterable[ActionStep], frame: Frame, told: str) -> list[str]:
    """Contact details and percentages in a longer text that nobody gave to Douglas."""
    seen = " ".join([told, *frame.texts, *(f"{t.label} {t.state}" for t in frame.tags.values())])
    plain, digits = seen.lower(), re.sub(r"\D", "", seen)
    found: list[str] = []
    for action in actions:
        text = getattr(action, "text", None) or getattr(action, "content", None)
        if not isinstance(text, str) or len(text) <= 40 or _FREE.search(told):
            continue
        for pattern in _CONTACTS:
            for match in pattern.findall(text):
                number = re.sub(r"\D", "", match)
                known = match.lower().strip(".,;") in plain or (
                    pattern is _CONTACTS[2] and (number in digits or find_dates(match)))
                if not known:
                    found.append(match.strip(".,; "))
        found += [f"{n}%" for n in re.findall(r"(\d+(?:[.,]\d+)?)\s*(?:%|percent)", text)
                  if n not in seen]
    return list(dict.fromkeys(found))
