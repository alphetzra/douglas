"""Simple commands that need no thinking: said and done, without asking the model."""

import re

from core.vlm_client import ActionStep, Hotkey, PressKey, Scroll

_POLITE = r"^\W*(?:(?:hey|ok|okay|please|douglas|now|just|can you|could you)\W+)*"
_END = r"(?:\W+(?:please|now|for me|a (?:bit|little)|there|here|again))*\W*$"


def _keys(*keys: str) -> ActionStep:
    return PressKey(type="press_key", key=keys[0]) if len(keys) == 1 else Hotkey(
        type="hotkey", keys=list(keys))


# Only what can be undone or harms nothing. Closing, deleting and sending are left to the usual way.
_COMMANDS: tuple[tuple[str, ActionStep], ...] = (
    (r"scroll (?:further )?down|further down", Scroll(type="scroll", direction="down", amount=6)),
    (r"scroll (?:further )?up|further up", Scroll(type="scroll", direction="up", amount=6)),
    (r"(?:scroll |go )?(?:all the way |right )?(?:down )?to the (?:bottom|end)(?: of (?:the|this) page)?",
     _keys("ctrl", "end")),
    (r"(?:scroll |go )?(?:all the way |right )?(?:back )?(?:up )?to the (?:top|beginning|start)"
     r"(?: of (?:the|this) page)?", _keys("ctrl", "home")),
    (r"undo(?: (?:that|it|this))?", _keys("ctrl", "z")),
    (r"redo(?: (?:that|it|this))?", _keys("ctrl", "y")),
    (r"copy(?: (?:that|it|this))?", _keys("ctrl", "c")),
    (r"select (?:all|everything)", _keys("ctrl", "a")),
    (r"zoom in", _keys("ctrl", "+")),
    (r"zoom out", _keys("ctrl", "-")),
    (r"(?:open )?(?:a )?new tab", _keys("ctrl", "t")),
    (r"(?:go to (?:the )?|switch to (?:the )?)?next tab", _keys("ctrl", "tab")),
    (r"(?:go to (?:the )?|switch to (?:the )?)?(?:previous|last) tab", _keys("ctrl", "shift", "tab")),
    (r"(?:refresh|reload)(?: (?:the|this) page)?", _keys("f5")),
    (r"(?:go )?(?:back|to the (?:previous|last) page)", _keys("alt", "left")),
    (r"(?:go )?forward", _keys("alt", "right")),
    (r"(?:make it |turn it |turn (?:the )?(?:volume|sound) )?(?:louder|up the volume|volume up)|"
     r"turn (?:the )?(?:volume|sound|music) up|turn up (?:the )?(?:volume|sound|music)|turn it up",
     _keys("volumeup")),
    (r"(?:make it )?(?:quieter|softer)|volume down|turn (?:the )?(?:volume|sound|music) down|"
     r"turn down (?:the )?(?:volume|sound|music)|turn it down", _keys("volumedown")),
    (r"(?:un)?mute(?: (?:the )?(?:sound|volume|pc|computer|it))?", _keys("volumemute")),
    (r"(?:play|pause|resume) (?:the )?(?:music|song|video|playback)", _keys("playpause")),
    (r"(?:play )?(?:the )?next (?:song|track)|skip (?:this )?(?:song|track)", _keys("nexttrack")),
    (r"(?:play )?(?:the )?previous (?:song|track)", _keys("prevtrack")),
    (r"(?:show (?:me )?(?:the )?desktop|minimi[sz]e (?:everything|all(?: windows)?))", _keys("win", "d")),
    (r"maximi[sz]e(?: (?:the|this) window| it| this)?", _keys("win", "up")),
    (r"(?:put|move|snap) (?:the window|this window|it|this) (?:to|on) the left(?: side| half)?",
     _keys("win", "left")),
    (r"(?:put|move|snap) (?:the window|this window|it|this) (?:to|on) the right(?: side| half)?",
     _keys("win", "right")),
    (r"(?:switch|go) (?:back )?to the (?:last|previous|other) (?:window|program|app)", _keys("alt", "tab")),
    (r"press (?:the )?(?:escape|esc)(?: key)?", _keys("esc")),
    (r"press (?:the )?(?:tab)(?: key)?", _keys("tab")),
)


def instant_steps(goal: str) -> list[ActionStep]:
    """The steps for a simple command, or nothing if the goal needs a look at the screen."""
    for pattern, step in _COMMANDS:
        if re.match(f"(?i){_POLITE}(?:{pattern}){_END}", goal):
            loud = isinstance(step, PressKey) and step.key in ("volumeup", "volumedown")
            return [step] * (5 if loud else 1)  # one press is only two percent
    return []
