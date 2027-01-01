"""Finds a public data service for a question by itself, and judges by fixed rules whether it may be asked.

Muse only proposes an address. Whether it is safe is decided by code, because a model can be talked into things:
encrypted, read only, no key or account, nothing private in it, and known to others on the web. The first time the
user sees exactly what would be sent and decides. The answer is data and never an instruction.
"""

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from html import unescape
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit

from pydantic import BaseModel, ConfigDict, Field

import config
from core.browser import Page, is_readable_address
from core.lookup import _ENGLISH, _REPLY, Looked, Reply, is_written
from core.privacy_guard import scrub
from core.vlm_client import VLMClient


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    exists: bool
    name: str = Field(max_length=60)
    address: str = Field(max_length=420)


_PROPOSE = """You know the public web APIs of the world. Is there one that answers this question directly with JSON, free, WITHOUT any key, account or registration, by a plain GET request over https? NOW: {now}
Such services exist for example for earthquakes, public holidays, countries and populations, currencies and crypto prices, space stations, sunrise, air quality, books, food products, scientific papers, open government data, sports tables, software packages and Wikipedia or Wikidata facts.
exists: true only if you are sure that the service and its address really exist and that it answers THIS question; otherwise false and the rest "". Questions about opinions, shops, offers, news or how to do something: false.
name: who runs it. address: the complete address with all parameters filled in, asking for as little data as is needed. A day without a year is the next one to come; today and tomorrow count from NOW. Only general terms from the question: never a name, address or anything else about the user.
{known}"""

_SECRET = re.compile(r"(?i)^(?:.*[_-])?(?:api_?-?key|key|token|auth\w*|secret|password|pass|user(?:name)?|email|e-?mail|session|sig(?:nature)?|"
                     r"access|client_?id|app_?id|callback|jsonp|redirect\w*|url|webhook)$")
_CHANGES = re.compile(r"(?i)(?:^|[/_.-])(?:delete|remove|create|update|insert|post|send|submit|write|upload|register|login|logout|order|buy|pay|"
                      r"checkout|subscribe|unsubscribe|execute|exec|admin)(?:$|[/_.-])")


def objection(address: str, private: Sequence[str] = ()) -> str:
    """Why an address must not be asked, or nothing if it passes every rule."""
    if not address.startswith("https://"):
        return "it is not encrypted"
    if not is_readable_address(address):
        return "it is not an ordinary public address"
    parts = urlsplit(address)
    query = parse_qsl(parts.query, keep_blank_values=True)
    if re.search(r"(?i)sparql|\bselect\b.*\bwhere\b|[{}]", unquote(address)):
        return "it needs a program instead of a plain question"
    if any(_SECRET.match(name) for name, _ in query):
        return "it wants a key, an account or another address"
    if _CHANGES.search(parts.path) or any(_CHANGES.search(f"/{name}/{value}") for name, value in query if len(value) < 20):
        return "it could change something instead of only reading"
    whole = unquote(address)
    if scrub(whole) != whole or re.search(r"[\w.+-]+@[\w-]+\.\w+|\d{9,}", whole):
        return "something private could be in it"
    said = f" {re.sub(r'[^\w]+', ' ', whole.casefold())} "
    if any(len(word) > 2 and f" {word.casefold()} " in said for word in private):
        return "something private could be in it"
    return ""


def is_known(host: str, results: Page) -> bool:
    """Whether others on the web write about this service: its name in the results of at least two different sites."""
    base = ".".join(host.split(".")[-2:])
    others = {".".join((urlsplit(url).hostname or "").split(".")[-2:]) for _, url in results.links}
    return base in results.text.casefold().replace(" ", "") and len(others) >= 2


def as_lines(data: Any, size: int = 11_000) -> str:
    """JSON as short lines that a model reads easily and code can check."""
    lines: list[str] = []

    def walk(node: Any, path: str) -> None:
        if sum(map(len, lines)) > size:
            return
        if isinstance(node, dict):
            flat = {k: v for k, v in node.items() if not isinstance(v, (dict, list)) and v not in (None, "")}
            if flat:
                lines.append((f"{path}: " if path else "") + "; ".join(f"{k}={str(v)[:160]}" for k, v in list(flat.items())[:40]))
            for key, value in node.items():
                if isinstance(value, (dict, list)):
                    walk(value, f"{path}.{key}" if path else str(key))
        elif isinstance(node, list):
            if node and not isinstance(node[0], (dict, list)):
                lines.append(f"{path}: {', '.join(str(v)[:60] for v in node[:80])}")
            else:
                for i, value in enumerate(node[:60], 1):
                    walk(value, f"{path} {i}".strip())
        else:
            lines.append(f"{path}: {str(node)[:300]}")
    walk(data, "")
    return "\n".join(lines)[:size]


def times_readable(text: str) -> str:
    """Many services count seconds since 1970; a date says more."""
    def date(match: re.Match[str]) -> str:
        seconds = int(match[2][:10])
        return f"{match[1]}={datetime.fromtimestamp(seconds):%Y-%m-%d %H:%M}"
    return re.sub(r"(time|date|_at|amp|updated)=(1[4-9]\d{8}(?:\d{3})?)\b", date, text)


def numbers_fit(said: str, text: str) -> bool:
    """Every number said is in the data, also if it was rounded or written with commas."""
    def plain(words: str) -> str:  # 60,000 and 60'000 and 60 000 are one number
        return re.sub(r"(?<=\d)[,'’\u00a0\u202f](?=\d{3}(?!\d))", "", words)
    text = plain(text)
    has = {float(n) for n in re.findall(r"\d+(?:\.\d+)?", text)}
    has |= {float(n.replace(".", "")) for n in re.findall(r"(?<![\d.])\d{1,3}(?:\.\d{3})+(?![\d.]*\d)", text)}  # 60.000 in German
    has |= {float(n.replace(".", "").replace(",", ".")) for n in re.findall(r"\d[\d.]*,\d{1,2}(?!\d)", text)}  # 1.249,50
    for found in re.findall(r"\d[\d,]*(?:\.\d+)?", plain(said)):
        number = found.rstrip(",").replace(",", "")
        places = len(number.partition(".")[2])
        value = float(number)
        if value not in has and not any(abs(h - value) <= 0.5 * 10 ** -places + 1e-9 for h in has) and not any(
                scale and abs(h / scale - value) <= 0.5 * 10 ** -places + 1e-9 for h in has for scale in (1e3, 1e6, 1e9)):
            return False
    return True


@dataclass
class Service:
    name: str
    host: str
    example: str  # an address that worked, for the next time


class Scout:
    def __init__(self, vlm: VLMClient, fetch: Callable[[str], str], ask: Callable[[str], str],
                 search: Callable[[str], Page | None], path: Path | None = None) -> None:
        self._vlm, self._fetch, self._ask, self._search = vlm, fetch, ask, search
        self._path = path or config.SCOUTED_FILE
        self.known: dict[str, Service] = {}
        self.refused: set[str] = set()
        self._agreed: set[str] = set()
        try:
            for host, entry in json.loads(self._path.read_text("utf-8")).items():
                if objection(entry["example"]) == "" and urlsplit(entry["example"]).hostname == host:
                    self.known[host] = Service(entry["name"][:60], host, entry["example"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.known = {}

    def answer(self, question: str, private: Sequence[str], stop: Callable[[], bool]) -> tuple[Looked, Any] | None:
        """The answer and the data it comes from. None if no service fits, is safe, is allowed, or answers."""
        proven = "Proven before: " + "; ".join(f"{s.name}: {s.example}" for s in list(self.known.values())[-12:]) if self.known else ""
        prompt = _PROPOSE.format(now=f"{datetime.now():%A %Y-%m-%d %H:%M}", known=proven)
        problem = ""
        for _ in range(3):
            found = self._vlm.ask(Proposal, prompt, f"QUESTION: {question}{problem}", stop)
            if found is None or not found.exists or stop():
                return None
            address = found.address.strip().replace(" ", "%20")
            why = objection(address, private)
            host = urlsplit(address).hostname or ""
            if why or host in self.refused:
                print(f"[douglas] I do not ask {host or 'this service'}: {why or 'you did not allow it'}", flush=True)
                if "private" in why or not why:
                    return None
                problem = f"\n\nNot allowed: {address}\nbecause {why}. Name another service that has none of that, or exists false."
                continue
            if host not in self.known and host not in self._agreed and not self._allowed(found.name, host, address):
                return None
            data, answered = self._get(address)
            if data is not None:
                told = self._tell(question, data, found.name, address, stop)
                if told is not None:
                    self._keep(Service(found.name, host, address))
                    return told, data
                return None
            problem = f"\n\nThis address gave no usable data: {address}\nIt answered: {answered or 'nothing'}\nCorrect the address, or exists false."
        return None

    def _allowed(self, name: str, host: str, address: str) -> bool:
        page = self._search(f"{host} public API")
        if page is None or not is_known(host, page):
            print(f"[douglas] I do not ask {host}: I find nobody who writes about it", flush=True)
            return False
        parts = urlsplit(address)
        sees = unquote(f"{parts.path}{'?' + parts.query if parts.query else ''}")[:150]
        answer = self._ask(f"There is a public data service for this: {name}, at {host}. It passed my safety check: encrypted, read only and "
                           f"without an account. It gets to see only this: {sees} and your internet address. May I use it from now on?")
        if re.match(r"(?i)^\W*(?:yes|yeah|yep|sure|ok(?:ay)?|of course|please do|go(?: ahead)?|you may|fine|allow)\b", answer):
            self._agreed.add(host)
            return True
        self.refused.add(host)
        return False

    def _get(self, address: str) -> tuple[Any, str]:
        """The data, or what was answered instead."""
        page = self._fetch(address)
        found = re.search(r"(?is)<pre[^>]*>(.*?)</pre>", page)
        try:
            data = json.loads(unescape(found.group(1)) if found else page)
        except ValueError:
            return None, " ".join(re.sub(r"<[^>]+>", " ", unescape(page)).split())[:300]
        return (data, "") if isinstance(data, (dict, list)) and data else (None, "an empty list")

    def _tell(self, question: str, data: Any, name: str, address: str, stop: Callable[[], bool]) -> Looked | None:
        text = times_readable(as_lines(data))
        reply = self._vlm.ask(Reply, _REPLY + _ENGLISH, f"QUESTION: {question}\nNOW: {datetime.now():%A %Y-%m-%d %H:%M}\n\nSOURCE 1 ({name}, data):\n{text}", stop)
        if reply is None or reply.kind == "not found":
            return None
        options = [o for o in reply.options if is_written(o.name, text) and numbers_fit(o.facts, text)]
        spoken = " ".join(s for s in re.split(r"(?<=[.!?])\s+", reply.answer.strip()) if s and numbers_fit(s, text + question + f"{datetime.now():%Y %m %d}"))
        if not spoken and not options:
            return None
        said = spoken or f"I found {len(options)}."
        return Looked(question, said, said, options if len(options) > 1 else [], [address], f"SOURCE ({name}):\n{text}")

    def _keep(self, service: Service) -> None:
        self.known.pop(service.host, None)
        self.known[service.host] = service
        self._path.write_text(json.dumps({h: {"name": s.name, "example": s.example} for h, s in list(self.known.items())[-60:]},
                                         indent=1, ensure_ascii=False), "utf-8")


def rows_of(data: Any) -> list[dict[str, Any]]:
    """The longest list of alike things in the data, for a spreadsheet or a program."""
    best: list[dict[str, Any]] = []

    def flat(node: dict[str, Any], prefix: str = "") -> dict[str, Any]:
        found: dict[str, Any] = {}
        for key, value in node.items():
            if isinstance(value, dict):
                found |= flat(value, f"{prefix}{key} ")
            elif not isinstance(value, list):
                found[f"{prefix}{key}"] = value
        return found

    def walk(node: Any) -> None:
        nonlocal best
        if isinstance(node, list):
            rows = [flat(entry) for entry in node if isinstance(entry, dict)]
            if len(rows) > len(best):
                best = rows
            for entry in node[:200]:
                walk(entry)
        elif isinstance(node, dict):
            for value in node.values():
                walk(value)
    walk(data)
    return best if len(best) > 1 else []
