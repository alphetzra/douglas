"""Steps the model planned for controls it could not see yet.

They run without asking the model again, but only on controls that appeared since the plan was
made, carry exactly the expected name and are harmless. Everything else is left to a new look.
"""

import re
from collections.abc import Callable, Sequence

import config
from core.safety import find_label_risk
from core.screen_som import OLD_MARK, TASKBAR_ROLE, Frame, Tag
from core.vlm_client import (
    ActionStep, Choose, ClickTag, DoubleClickTag, Hotkey, NextStep, PressKey, SetField,
)

_TROUBLE = re.compile(
    r"(?i)\b(?:error|fail(?:ed|ure)?|invalid|wrong|missing|required|not (?:found|allowed|possible|valid|"
    r"available|supported)|can(?:no|')t|could(?:n't| not)|unable|denied|already (?:exists|taken|in use)|"
    r"try again|must|warning|problem|please (?:enter|choose|select|correct))\b")
_FIELDS = ("Edit", "ComboBox", "Document", "Spinner")
_KEY_LIMIT = 20


def shows_trouble(frame: Frame, before: Frame) -> bool:
    """Whether a new message says that something went wrong or is needed."""
    old = {text.replace(OLD_MARK, "") for text in before.texts}
    new = [text for text in frame.texts if text.replace(OLD_MARK, "") not in old]
    return any(_TROUBLE.search(text) for text in [
        *new, *([frame.window.title] if frame.window.title != before.window.title else [])])


def _plain(label: str) -> str:
    label = re.sub(r"(?<=\w)\s+(?:button|field|box|entry)\b.*$", " ", label, flags=re.IGNORECASE)
    label = re.sub(r"\([^)]*\)|\t.*$", " ", label.lower().replace("&", ""))
    return " ".join(re.findall(r"\w+", label))


def _find(name: str, roles: Sequence[str] | None, frame: Frame, before: Frame) -> int | None:
    """The one new control with this name. None if there is none, or more than one."""
    wanted = _plain(name)
    if not wanted:
        return None
    same_window = frame.window.handle == before.window.handle
    old = {(tag.role, _plain(tag.label)) for tag in before.tags.values()} if same_window else set()

    def fits(tag: Tag) -> bool:
        return (tag.role != TASKBAR_ROLE and tag.role != "CheckBox"
                and (roles is None or tag.role in roles)
                and _plain(tag.label) == wanted and (tag.role, _plain(tag.label)) not in old)

    found = [number for number, tag in frame.tags.items() if fits(tag)]
    return found[0] if len(found) == 1 else None


def steps_for(planned: Callable[[int], NextStep | None], frame: Frame, before: Frame
              ) -> list[ActionStep]:
    """The planned steps, as far as they certainly fit what is on the screen now.

    ``planned`` gives step 0, 1, 2 and so on. A plan that does not fit is not read any further.
    """
    actions: list[ActionStep] = []
    if shows_trouble(frame, before):
        return actions
    while len(actions) < config.MAX_NEXT_STEPS and (step := planned(len(actions))) is not None:
        if step.do == "press":
            keys = [key.strip().lower() for key in step.text.split("+") if key.strip()]
            if not actions or not keys or any(len(key) > _KEY_LIMIT for key in keys):
                break  # a key needs something certain before it
            if set(keys) & {"delete", "del", "backspace", "alt", "win"}:
                break
            actions.append(PressKey(type="press_key", key=keys[0]) if len(keys) == 1
                           else Hotkey(type="hotkey", keys=keys[:4]))
            continue
        tag = _find(step.on, _FIELDS if step.do == "fill" else None, frame, before)
        if tag is None or find_label_risk([step.on, step.text if step.do == "choose" else ""]):
            break
        if step.do == "fill":
            actions.append(SetField(type="set_field", tag=tag, text=step.text))
        elif step.do == "choose":
            if not step.text or frame.tags[tag].role != "ComboBox":
                break
            actions.append(Choose(type="choose", option=step.text[:100], tag=tag))
        elif step.do == "open":
            actions.append(DoubleClickTag(type="double_click_tag", tag=tag))
        else:
            actions.append(ClickTag(type="click_tag", tag=tag))
    return actions
