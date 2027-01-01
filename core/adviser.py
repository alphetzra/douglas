"""Works like a good adviser: asks what matters, searches, tells the best finds, and lets the user choose what next."""

import json
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

import config
from core.research import Findings, Item, ResearchOrder, _identity
from core.vlm_client import VLMClient


# --- What matters to the user ---------------------------------------------------------
class Interview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    questions: list[Annotated[str, Field(min_length=6, max_length=130)]] = Field(max_length=5)


_INTERVIEW = """You advise a user who wants to find the best real offers on the web. Which questions would an experienced adviser really ask before searching? As many as the matter is worth and no more: [] if it is small, cheap or clear enough to just look, one or two if the answer changes what to look for, up to 5 only for big decisions such as a home or a car. The most decisive first: hard limits (budget, size, area), what the result has to be near, what must be there and what would be a deal-breaker, and what counts most if not everything is possible. For a home also taxes at the place and the way to work, if they matter to the user. Ask one thing per question, in short spoken English. Leave out everything the request or ABOUT THE USER already says."""


def questions_for(vlm: VLMClient, goal: str, facts: str, cancelled: Callable[[], bool]) -> list[str]:
    found = vlm.ask(Interview, _INTERVIEW, f"REQUEST: {goal}\nABOUT THE USER: {facts or 'nothing'}", cancelled)
    return [] if found is None else [q.strip() for q in found.questions]


# --- Telling what was found --------------------------------------------------------------
def _money(value: Any, currency: str) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return f"{value:,} {currency}".strip() if isinstance(value, (int, float)) else str(value)


def _labelled(column: str, text: str) -> str:
    from core.webdata import labelled
    return f"{text} of 5 stars" if re.fullmatch(r"(?i)rating.*", column) and re.fullmatch(r"[0-5](?:\.\d+)?", text) else (
        f"{text} reviews" if re.fullmatch(r"(?i)(?:number of )?reviews?", column) else labelled(column, text))


def described(item: Item, order: ResearchOrder, short: bool = True) -> str:
    """One find in words, only with values that were on its page."""
    columns = [wish for wish in order.columns if item.values.get(wish.name) not in (None, "", [])]
    if not columns:
        return item.url
    name = str(item.values[columns[0].name])[:90]
    facts = []
    for wish in columns[1:]:
        value = item.values[wish.name]
        if wish.several_values or (short and wish.kind == "date"):
            continue
        prices = re.search(r"(?i)price|rent|cost|salary|fee", wish.name) is not None
        text = _money(value, order.currency if prices else "") if wish.kind == "number" else str(value)[:50]
        facts.append(text if prices or wish.kind == "text" else _labelled(wish.name, text))
    return name + (f", {', '.join(facts[:3 if short else 6])}" if facts else "")


def spoken_result(found: Findings, count: int = 3) -> str:
    if hasattr(found.order, "fixed_facts"):
        from core import webdata
        return webdata.spoken(found)
    good = [item for item in found.items if item.fit == "high"]
    total = len(found.items)
    text = f"I found {total} on {len(found.sites)} {'site' if len(found.sites) == 1 else 'sites'}"
    if good:
        text += f", and {len(good)} {'fits' if len(good) == 1 else 'fit'} everything you asked for."
    else:
        text += ", but none fits everything you asked for."
    best = (good or found.items)[:count]
    places = ("The best one", "Then", "And", "Then", "And")
    for place, item in zip(places, best):
        text += f" {place}: {described(item, found.order)}."
    if found.refused:
        text += f" {len(found.refused)} {'site does' if len(found.refused) == 1 else 'sites do'} not let me read them, so there may be more."
    return text


def for_talk(found: Findings, count: int = 10) -> str:
    """The finds as information for the conversation, so that the user can ask about them."""
    return "\n".join(f"{i}. {described(item, found.order, False)}. {item.reason}"[:300]
                     for i, item in enumerate(found.items[:count], 1))


# --- What next? -----------------------------------------------------------------------------
Way = Literal["spreadsheet", "program", "report", "watch", "tell", "nothing"]
OFFER = ("Shall I put it all into a spreadsheet, write a short report, keep watching for new ones, or build you a small "
         "program with it? You can take more than one, or just say no.")
_WAYS: tuple[tuple[Way, str], ...] = (
    ("spreadsheet", r"spread ?sheet|excel|table|workbook|first (?:one|option)?$|the first\b|number one|both|all (?:three|of (?:them|it))|everything"),
    ("report", r"report|document|word|summary|write[- ]?up|pdf|the second\b|number two|all (?:three|of (?:them|it))|everything"),
    ("watch", r"watch|keep (?:looking|searching|an eye)|updat|monitor|alert|notify|tell me (?:when|as soon|if)|every (?:day|week|hour|morning)|"
              r"dail|constant|new ones|the third\b|number three|all (?:three|of (?:them|it))|everything"),
    ("program", r"\bprogram\b|\bapp\b|\btool\b|the (?:fourth|last)\b|number four"),
    ("tell", r"just tell|tell me (?:more|about)|read (?:them|it)|say (?:them|it)|out loud"),
    ("nothing", r"^\W*(?:no(?:thing|pe| thanks?| thank you)?|that'?s (?:all|enough|it|fine)|not now|stop|cancel|i'?m (?:good|fine)|never ?mind)\b"))


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ways: list[Way] = Field(max_length=3)


def chosen(vlm: VLMClient, answer: str, cancelled: Callable[[], bool]) -> list[Way]:
    """What the user picked. The words usually say it; only otherwise the model is asked."""
    ways: list[Way] = [way for way, pattern in _WAYS if re.search(f"(?i){pattern}", answer.strip())]
    if "nothing" in ways:
        return ["nothing"] if len(ways) == 1 else [way for way in ways if way != "nothing"]
    if re.search(r"(?i)\bboth\b", answer) and len(ways) == 1:
        ways.append("report")
    if ways or not answer.strip():
        return ways or ["nothing"]
    found = vlm.ask(Choice, "The user was offered: spreadsheet, program (a small program made with the finds), report (a document to read), watch (keep searching and tell "
                    "about new finds), tell (say it aloud), nothing. Which do they choose? Empty if they say something else.",
                    f"THE USER SAID: {answer}", cancelled)
    return [] if found is None else found.ways


def report_text(found: Findings, wishes: str, today: datetime) -> str:
    """The ten best as a document, made by code from what was on the pages."""
    order = found.order
    blocks = [f"# {order.title}", f"As of {today.day} {today:%B %Y}. Read on {len(found.sites)} sites: {', '.join(list(found.sites)[:12])}.",
              f"**What you wanted:** {wishes}"]
    for i, item in enumerate(found.items[:10], 1):
        head = str(item.values.get(order.columns[0].name) or f"Find {i}")
        lines = [f"**{wish.name}:** {', '.join(map(str, value)) if isinstance(value, list) else _money(value, order.currency) if wish.kind == 'number' and re.search(r'(?i)price|rent|cost|salary|fee', wish.name) else value}"
                 for wish in order.columns[1:] if (value := item.values.get(wish.name)) not in (None, "", [])]
        blocks += [f"## {i}. {head}", "\n".join([*lines, f"**Fits:** {'everything' if item.fit == 'high' else 'partly'}. {item.reason}", item.url])]
    if found.refused:
        blocks += ["## Not looked at", f"These sites do not allow automatic reading: {', '.join(found.refused[:15])}. It is worth looking there yourself."]
    blocks.append("Prices and details are copied from the pages. Check them there before you decide.")
    return "\n\n".join(blocks)


# --- Keeping watch ------------------------------------------------------------------------------
@dataclass(frozen=True)
class Watch:
    """A search that is repeated. Kept are the search and the addresses that are known already."""

    title: str
    goal: str
    order: dict[str, Any]
    every_h: float
    next_at: str
    seen: list[str]

    @property
    def due_at(self) -> datetime:
        return datetime.fromisoformat(self.next_at)


def key_of(item: Item) -> str:
    return _identity(item.url) or item.url


def rhythm(text: str) -> float:
    """Hours between two searches. Not more often than every six hours, out of respect for the sites."""
    text = text.lower()
    m = re.search(r"every (\d+|two|three|six|eight|twelve) (hour|day|week)", text)
    if m:
        n = {"two": 2, "three": 3, "six": 6, "eight": 8, "twelve": 12}.get(m[1]) or int(m[1])
        return max(6.0, n * {"hour": 1, "day": 24, "week": 168}[m[2]])
    if "week" in text:
        return 168.0
    if re.search(r"constant|all the time|as often|every hour|hourly|twice a day", text):
        return 12.0 if "twice" in text else 6.0
    return 24.0


class Watches:
    def __init__(self, path: Path = config.WATCHES_FILE, clock: Callable[[], datetime] = datetime.now) -> None:
        self._path, self._clock = path, clock
        self._all: list[Watch] = []
        try:
            self._all = [Watch(**entry) for entry in json.loads(path.read_text("utf-8"))]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError):
            path.replace(path.with_suffix(".unreadable"))

    def _save(self) -> None:
        fresh = self._path.with_suffix(".new")
        fresh.write_text(json.dumps([asdict(w) for w in self._all], indent=1, ensure_ascii=False), "utf-8")
        fresh.replace(self._path)

    def all(self) -> list[Watch]:
        return list(self._all)

    def add(self, goal: str, found: Findings, every_h: float) -> Watch:
        watch = Watch(found.order.title, goal, found.order.model_dump(), every_h,
                      (self._clock() + timedelta(hours=every_h)).isoformat(timespec="seconds"),
                      [key_of(item) for item in (*found.items, *found.others)][:2000])
        self._all = [w for w in self._all if w.title != watch.title] + [watch]
        self._save()
        return watch

    def due(self, now: bool = False) -> Watch | None:
        ready = [w for w in self._all if now or w.due_at <= self._clock()]
        return min(ready, key=lambda w: w.next_at, default=None)

    def later(self, watch: Watch, hours: float) -> None:
        """Try again after this time, for example because there was no connection."""
        self._replace(watch, replace(watch, next_at=(self._clock() + timedelta(hours=hours)).isoformat(timespec="seconds")))

    def new_in(self, watch: Watch, found: Findings | None) -> list[Item]:
        """What was not known before and fits. Everything seen now is known from now on."""
        items = [] if found is None else [i for i in found.items if i.fit == "high" and key_of(i) not in watch.seen]
        seen = watch.seen + [k for i in (() if found is None else (*found.items, *found.others)) if (k := key_of(i)) not in watch.seen]
        self._replace(watch, replace(watch, seen=seen[-2000:], next_at=(
            self._clock() + timedelta(hours=watch.every_h)).isoformat(timespec="seconds")))
        return items

    def _replace(self, old: Watch, new: Watch) -> None:
        self._all = [new if w.title == old.title else w for w in self._all]
        self._save()

    def stop(self, words: str) -> list[Watch]:
        wanted = {w for w in re.findall(r"\w+", words.lower()) if len(w) > 3} - {"stop", "watching", "watch", "looking", "searching", "please", "search"}
        gone = [w for w in self._all if len(self._all) == 1 or "all" in words.lower().split()
                or wanted & set(re.findall(r"\w+", f"{w.title} {w.goal}".lower()))]
        self._all = [w for w in self._all if w not in gone]
        self._save()
        return gone


def news(watch: Watch, items: Sequence[Item]) -> str:
    order = ResearchOrder(**watch.order)
    head = f"I found something new for {watch.title}" if len(items) == 1 else f"I found {len(items)} new ones for {watch.title}"
    return f"{head}. " + " ".join(f"{described(item, order)}." for item in items[:3])


def spoken_rhythm(hours: float) -> str:
    return "once a week" if hours >= 168 else "once a day" if hours == 24 else f"every {hours / 24:.0f} days" if hours > 24 else f"every {hours:.0f} hours"


_WATCHED = re.compile(r"(?i)\b(?:what|which)\b.*\b(?:watching|looking out for|keeping an eye on)\b")
_UNWATCH = re.compile(r"(?i)^\W*(?:please |can you |douglas )*(?:stop|cancel|end|quit) (?:watching|looking (?:for|out)|searching|the (?:watch|search)|keeping)\b")
_NOW = re.compile(r"(?i)\b(?:check|look|search)\b.*\b(?:again|now|for new (?:ones|offers|deals))\b.*|\banything new\b")


def about_watches(text: str, watches: Iterable[Watch]) -> Literal["list", "stop", "now"] | None:
    if _UNWATCH.search(text):
        return "stop"
    if _WATCHED.search(text):
        return "list"
    return "now" if any(watches) and _NOW.search(text) and len(text.split()) < 12 else None
