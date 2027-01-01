"""Doubts about a claimed "done", found by plain code: exact, instant, no model call.

A small model likes to believe it is finished. Asking it to judge itself was slower
and often wrong, so only mistakes that can be proven are sent back.
"""

import re
from collections.abc import Sequence
from datetime import date

from core.screen_som import Frame, Tag
from core.vlm_client import ActionStep, Choose, ClickTag, SetCheckbox, SetField, TypeText

_WINDOW_BUTTONS = re.compile(
    r"(?i)^(?:minimi[sz]e|maximi[sz]e|restore|close|back|open|clear|cancel|help)\b|^$")
_MONTHS = ("january february march april may june july august september october november "
           "december").split()
_MONTH = "|".join(f"{name}|{name[:3]}" for name in _MONTHS)
_SPOKEN = (re.compile(rf"(?i)\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_MONTH})\.?,?\s+(\d{{4}})\b"),
           re.compile(rf"(?i)\b({_MONTH})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b"))
_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")


def find_dates(text: str) -> set[date]:
    """Dates that can only be read one way; 5/2/2027 is left out on purpose."""
    found: list[tuple[int, int, int]] = [
        (int(y), int(m), int(d)) for y, m, d in _ISO.findall(text)]
    found += [(int(y), _month(m), int(d)) for d, m, y in _SPOKEN[0].findall(text)]
    found += [(int(y), _month(m), int(d)) for m, d, y in _SPOKEN[1].findall(text)]
    dates: set[date] = set()
    for year, month, day in found:
        try:
            dates.add(date(year, month, day))
        except ValueError:
            continue
    return dates


def _month(name: str) -> int:
    return next(i for i, month in enumerate(_MONTHS, start=1) if month[:3] == name[:3].lower())


def action_buttons(frame: Frame) -> list[str]:
    """Buttons of the window's content, without those of the window itself."""
    return list(dict.fromkeys(tag.label for tag in frame.tags.values()
                              if tag.role == "Button" and not _WINDOW_BUTTONS.search(tag.label)))


def wrong_date(goal: str, step: ActionStep) -> str | None:
    """A date typed although the goal names a different one."""
    if not isinstance(step, (SetField, TypeText)):
        return None
    wanted, typed = find_dates(goal), find_dates(step.text)
    if not wanted or not typed or typed <= wanted:
        return None
    return (f"the date {', '.join(sorted(map(str, typed - wanted)))} was entered, but the goal "
            f"says {', '.join(sorted(map(str, wanted)))}")


def doubt(goal: str, steps: Sequence[tuple[ActionStep, Tag | None]], frame: Frame) -> str | None:
    """Return what speaks against being done, or None."""
    fields: dict[str, ActionStep] = {}
    for step, tag in steps:
        if isinstance(step, SetField):
            fields[tag.label if tag else ""] = step  # only the last content of a field counts
        elif isinstance(step, TypeText):
            fields["\0typed"] = step
    for step in fields.values():
        problem = wrong_date(goal, step)
        if problem:
            return problem
    if not steps:
        return None
    last, tag = steps[-1]
    if frame.window.process == "explorer" and isinstance(last, SetField):
        return ("the text was typed but not confirmed, so the file or folder still has its old "
                "name. Use press_key enter now")
    prepared = isinstance(last, (SetField, SetCheckbox, Choose)) or (
        isinstance(last, ClickTag) and tag is not None
        and tag.role in ("ListItem", "CheckBox", "RadioButton"))
    buttons = action_buttons(frame)
    if not prepared or not buttons:
        return None
    what = (f"chose '{last.option}'" if isinstance(last, Choose)
            else f"filled in '{tag.label}'" if isinstance(last, SetField) and tag
            else f"changed '{tag.label}'" if tag else "filled in a field")
    return (f"the last step only {what}. If a button must still be pressed for it to count, such "
            f"as {', '.join(repr(b[:30]) for b in buttons[:6])}, press it now. "
            "If the goal needs no button, reply done again")
