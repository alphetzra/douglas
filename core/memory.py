"""Local SQLite store of successful action sequences.

Typed text, clipboard contents, file contents and tool output are never stored,
only the shape of the task. What remains is scrubbed for secrets.
"""

import json
import re
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import config
from core.privacy_guard import scrub
from core.screen_som import TASKBAR_ROLE, Frame
from core.vlm_client import ActionStep, ClickTag, ClickXY, DoubleClickTag, RunShell, SetCheckbox, SetField

_STOPWORDS = frozenset(
    "a an and at by for from in into it me my of on or please so the then this that to up "
    "with der die das ein eine und im in auf mit den dem zu bitte".split())
# Labels of these roles are fixed UI text. Other roles (list items, links, text
# fields) often show personal content such as mail subjects, so only the role is kept.
_STATIC_ROLES = frozenset({"Button", "SplitButton", "MenuItem", "TabItem", "CheckBox",
                           "RadioButton"})


def keywords(text: str) -> set[str]:
    return {w for w in re.findall(r"\w{2,}", text.lower()) if w not in _STOPWORDS}


def describe_step(step: ActionStep, frame: Frame) -> dict[str, Any]:
    """Reduce an executed step to what is safe and useful to remember."""
    if isinstance(step, (ClickTag, DoubleClickTag, SetCheckbox, SetField)):
        tag = frame.tags[step.tag]
        entry = {"type": step.type, "role": tag.role}
        if tag.role in _STATIC_ROLES:
            entry["label"] = scrub(tag.label)[:60]
        elif tag.role == TASKBAR_ROLE:  # "App - 2 running windows": keep the app only
            entry["label"] = scrub(tag.label.split(" - ")[0])[:60]
        return entry
    if isinstance(step, ClickXY):
        return {"type": step.type, "x": step.x, "y": step.y}
    if isinstance(step, RunShell):
        return {"type": step.type, "command": scrub(step.command)[:200]}
    if step.type in ("press_key", "hotkey", "scroll", "wait", "open_app"):
        return step.model_dump()
    return {"type": step.type}


class EpisodicMemory:
    def __init__(self, path: Path = config.MEMORY_DB) -> None:
        self._path = path
        with closing(self._connect()) as db, db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS episodes (
                    id INTEGER PRIMARY KEY,
                    app_name TEXT NOT NULL,
                    goal TEXT NOT NULL,
                    action_sequence_json TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    UNIQUE (app_name, goal))""")
            db.execute("CREATE INDEX IF NOT EXISTS episodes_app ON episodes (app_name)")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self._path)
        db.execute("PRAGMA secure_delete = ON")
        return db

    def store(self, app_name: str, goal: str, steps: Sequence[dict[str, Any]]) -> None:
        """Save a successful run, replacing an earlier one for the same goal."""
        if not steps:
            return
        with closing(self._connect()) as db, db:
            db.execute(
                """INSERT INTO episodes (app_name, goal, action_sequence_json, timestamp)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT (app_name, goal) DO UPDATE SET
                       action_sequence_json = excluded.action_sequence_json,
                       timestamp = excluded.timestamp""",
                (app_name, scrub(goal), json.dumps(list(steps), ensure_ascii=False),
                 datetime.now(timezone.utc).isoformat(timespec="seconds")))

    def forget(self, goal: str) -> None:
        """The user was not satisfied, so this is no example to follow."""
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM episodes WHERE goal = ?", (scrub(goal),))

    def retrieve(self, app_name: str, goal: str, limit: int = config.MEMORY_TOP_K) -> list[str]:
        """Return the most similar past runs, formatted for the prompt."""
        wanted = keywords(goal)
        if not wanted:
            return []
        with closing(self._connect()) as db:
            rows = db.execute("SELECT app_name, goal, action_sequence_json FROM episodes "
                              "ORDER BY timestamp DESC LIMIT 2000").fetchall()
        scored: list[tuple[float, str]] = []
        for app, past_goal, steps in rows:
            known = keywords(past_goal)
            overlap = len(wanted & known) / len(wanted | known) if known else 0.0
            if overlap >= 0.25:
                score = overlap + (0.2 if app == app_name else 0.0)
                scored.append((score, f"- [{app}] {past_goal}: {steps[:900]}"))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [text for _, text in scored[:limit]]
