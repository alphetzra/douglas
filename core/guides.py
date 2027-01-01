"""Short local how-to files that tell the model how an application works.

Every ``guides/*.md`` starts with a line "Names: a, b". A guide is used when its
file name matches the active program or the goal mentions one of its names.
The folder is outside the workspace, so the agent itself cannot change a guide.
"""

import re
from pathlib import Path

import config


def guides_for(process: str, goal: str, folder: Path = config.GUIDES_DIR) -> list[str]:
    """Return the matching guides, those named in the goal first."""
    named: list[str] = []
    active: list[str] = []
    for path in sorted(folder.glob("*.md")):
        text = path.read_text(encoding="utf-8-sig")
        header, _, body = text.partition("\n")
        if not header.lower().startswith("names:"):
            continue
        names = [n.strip().lower() for n in header[len("names:"):].split(",") if n.strip()]
        is_active = path.stem.lower() == process
        state = "" if is_active else (
            " (NOT the active app: use open_app first and end the batch, or "
            "its hotkeys would go to the wrong app)")
        entry = f"{path.stem}{state}:\n{body.strip()[:config.GUIDE_MAX_CHARS]}"
        if any(re.search(rf"(?<!\w){re.escape(name)}(?!\w)", goal.lower()) for name in names):
            named.append(entry)
        elif is_active:
            active.append(entry)
    return (named + active)[:config.GUIDE_LIMIT]
