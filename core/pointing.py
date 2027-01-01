"""From what the model points at to the control that is really there.

The model sees the plain screen, as a person does, and points with the eye. Where the system knows
the control under that point, the click goes to its exact middle and gets all checks for controls.
"""

import re

from core.screen_som import TASKBAR_ROLE, Frame, Tag
from core.vlm_client import ActionStep, ClickTag, ClickXY

_FAR = 90  # pixels: further away than this, the eye is trusted more than the name


def _plain(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))


def _names(target: str, tag: Tag) -> bool:
    """Whether a description such as "Save button" means this control."""
    label, wanted = _plain(tag.label), _plain(target)
    return bool(label) and (label == wanted or f" {label} " in f" {wanted} "
                            or (len(wanted) > 3 and f" {wanted} " in f" {label} "))


def to_control(step: ActionStep, frame: Frame) -> ActionStep:
    """The same click on the known control it means, or the step as it is."""
    if not isinstance(step, ClickXY):
        return step
    x, y = frame.geometry.normalized_to_native(step.x, step.y)
    under = [(number, rect) for number, rect in frame.tag_rects.items()
             if rect[0] <= x < rect[2] and rect[1] <= y < rect[3] and number in frame.tags]
    under.sort(key=lambda item: (item[1][2] - item[1][0]) * (item[1][3] - item[1][1]))
    for number, _ in under:
        tag = frame.tags[number]
        if tag.role != "Document" and _names(step.target, tag):
            return ClickTag(type="click_tag", tag=number)
    named = [number for number, tag in frame.tags.items()
             if _plain(tag.label) and _plain(tag.label) == _plain(step.target)
             and tag.role != TASKBAR_ROLE]
    if len(named) == 1:  # just missed, or the layout moved a little
        tag = frame.tags[named[0]]
        if abs(tag.center_x - x) + abs(tag.center_y - y) <= _FAR:
            return ClickTag(type="click_tag", tag=named[0])
    return step
