"""Finds an installed application by the name a person would use for it."""

import re
from collections.abc import Sequence
from dataclasses import dataclass

_ALIASES = {"mspaint": "paint", "winword": "word", "powerpnt": "powerpoint", "msedge": "edge",
            "calc": "calculator", "explorer": "file explorer", "code": "visual studio code"}
_FILLER = frozenset({"the", "app", "application", "program", "microsoft", "ms", "windows", "for"})

_MAKERS = frozenset({"adobe", "google", "mozilla"})


@dataclass(frozen=True)
class InstalledApp:
    name: str
    app_id: str  # what Windows starts it by


def _words(name: str) -> list[str]:
    name = name.strip().lower().removesuffix(".exe")
    return re.findall(r"\w+", _ALIASES.get(name, name))


def _is_program(app: InstalledApp) -> bool:
    """The Start menu also lists web links and documents; those are not programs."""
    return ("://" not in app.app_id
            and not re.search(r"\.(?!exe$)(?:url|html?|txt|pdf|chm|rtf|bat|cmd|ps1|vbs|js|msc|msi)$",
                              app.app_id, re.IGNORECASE))


def find_app(wanted: str, installed: Sequence[InstalledApp]) -> InstalledApp:
    """Return the best match, or raise ValueError saying what is there instead."""
    programs = [app for app in installed if _is_program(app)]
    for app in programs:
        if _words(app.name) == _words(wanted):
            return app
    words = set(_words(wanted)) - _FILLER
    ranked: list[tuple[int, InstalledApp]] = []
    related: list[str] = []
    for app in programs:
        name = set(_words(app.name)) - _FILLER
        if not name or not words or "uninstall" in name:
            continue
        if name <= words or words <= name:
            ranked.append((len(name ^ words), app))
        elif name & words:
            related.append(app.name)
    if ranked:
        best = min(score for score, _ in ranked)
        matches = [app for score, app in ranked if score == best]
        if len({app.name.lower() for app in matches}) == 1:
            return matches[0]
        related = [app.name for app in matches]
        problem = f"several installed apps match '{wanted}'"
    else:
        problem = f"'{wanted}' is not installed"
    hint = f"; similar: {', '.join(dict.fromkeys(related[:6]))}" if related else ""
    raise ValueError(problem + hint)


_LEAD = r"(?:open|launch|start|run|use|using|in|with|on|to)\s+(?:up\s+)?(?:the\s+|my\s+)?"


_NOT_OPEN = re.compile(r"(?i)\b(?:don'?t|do not|never|not|without|instead|close|quit|exit|uninstall|install|"
                       r"delete|remove|study|learn|get to know|if|unless|when|after|before)\b")


def app_to_open_early(draft: str, installed: Sequence[InstalledApp]) -> str | None:
    """The program that an unfinished request surely needs first.

    The last word is left out: it may still be growing, as "Visual" does before "Studio".
    """
    words = draft.split()
    if len(words) < 3 or _NOT_OPEN.search(draft):
        return None
    return app_in_goal(" ".join(words[:-1]), installed)


def app_in_goal(goal: str, installed: Sequence[InstalledApp]) -> str | None:
    """The first app the goal names, as in "open Paint" or "in Paint", if it is installed."""
    text = " ".join(re.findall(r"\w+", goal.lower()))
    found: list[tuple[int, int, str]] = []
    for app in installed:
        full = re.findall(r"\w+", app.name.lower())
        if not _is_program(app) or not full or "uninstall" in full:
            continue
        short = [w for w in full if w not in _FILLER and w not in _MAKERS and not w.isdigit()]
        for name in {" ".join(full), " ".join(short)} - {""}:
            match = re.search(rf"\b{_LEAD}(?:microsoft |ms |adobe )?{re.escape(name)}\b"
                              r"(?!\s+(?:folder|file|directory|tab|page|list|section|album)\b)", text)
            if match:
                found.append((match.start(), -len(name), app.name))  # earliest, then longest
    return min(found)[2] if found else None
