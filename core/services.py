"""Four free, public services that answer with data instead of a web page: weather, trains, exchange rates, places.

Muse only fills in a form. The addresses are written here, so it can never call anything else. Everything is
read only, goes through the invisible Chrome, and the user allows each service once.
"""

import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from html import unescape
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlencode

from pydantic import BaseModel, ConfigDict, Field

import config
from core.vlm_client import VLMClient

Name = Literal["weather", "trains", "exchange rates", "places nearby"]
ABOUT: dict[Name, tuple[str, str]] = {  # who answers, and what they get to see
    "weather": ("Open-Meteo, a free weather service", "the name of the place"),
    "trains": ("the Swiss public transport timetable at opendata.ch", "from where to where, and when"),
    "exchange rates": ("Frankfurter, which has the central banks' rates", "the two currencies"),
    "places nearby": ("the Swiss server of OpenStreetMap, the free map", "the place and the kind of thing")}


class Call(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service: Literal["weather", "trains", "exchange rates", "places nearby", "none"]
    place: str = Field(max_length=60)
    country: str = Field(max_length=2)
    to: str = Field(max_length=60)
    when: str = Field(max_length=16)
    arrive: bool
    amount: float = Field(ge=0, le=1e12)
    from_currency: str = Field(max_length=3)
    to_currency: str = Field(max_length=3)
    kind: str = Field(max_length=40)


_CALL = """Decide whether one of these services answers the question. NOW: {now}
weather: forecast for the next 7 days for a place. trains: trains, trams and buses from one place in or near Switzerland to another. exchange rates: converting money. places nearby: ONLY plain kinds of places that a map knows, such as a pharmacy, bakery, cash machine or petrol station near a place, without quality, price or specialities.
"none" for everything else, also if a place is needed and neither the question nor what is known about the user names one.
place: where, or the start of a journey. country: its two-letter code, such as CH. to: the destination. For trains both are names of stations as the timetable has them, in the local language, such as Zürich Flughafen for Zurich airport, or Basel SBB. when: the day and time meant as YYYY-MM-DD HH:MM, "" if now or not said. arrive: true if that is when they want to arrive. amount, from_currency, to_currency: for money, three-letter codes; amount 1 if they only ask for the rate. kind: for places nearby its OpenStreetMap tag, such as amenity=pharmacy, shop=bakery, amenity=atm, amenity=fuel. The map only covers Switzerland. Fill the rest with "", false or 0."""
_MAYBE = re.compile(r"(?i)\b(?:weather|rain\w*|snow\w*|sunny|sunshine|temperature|degrees|forecast|storm\w*|wind\w*|umbrella|cold|warm|hot|"
                    r"trains?|bus(?:es)?|trams?|connections?|departure|timetable|next one to|get (?:from|to)|"
                    r"exchange rate|convert|francs?|euros?|dollars?|pounds?|chf|eur|usd|gbp|yen|"
                    r"near(?:by|est)?|closest|around here|around me)\b")


def wanted(vlm: VLMClient, goal: str, context: str, now: datetime, stop: Callable[[], bool]) -> Call | None:
    """The form for one of the services, or None. Most questions do not even need to be looked at."""
    if not _MAYBE.search(goal):
        return None
    call = vlm.ask(Call, _CALL.format(now=f"{now:%A %Y-%m-%d %H:%M}"), f"{context}\n\nTHE USER ASKS: {goal}".strip(), stop)
    if call is None or call.service == "none":
        return None
    day = day_meant(goal, now)
    if day is not None:  # counting days is work for code
        at = _moment(call.when)
        call.when = f"{day:%Y-%m-%d} {at:%H:%M}" if at is not None and len(call.when.strip()) > 10 else f"{day:%Y-%m-%d} 08:00"
    complete = {"weather": bool(call.place), "trains": bool(call.place and call.to),
                "exchange rates": _is_code(call.from_currency) and _is_code(call.to_currency),
                "places nearby": bool(call.place and re.fullmatch(r"[a-z_]{3,20}=[a-z_]{2,25}", call.kind))}
    return call if complete[call.service] else None


_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def day_meant(text: str, now: datetime) -> datetime | None:
    """The day named in a question; None if it names none."""
    text = text.lower()
    if re.search(r"\bday after tomorrow\b", text):
        return now + timedelta(2)
    if re.search(r"\btomorrow\b", text):
        return now + timedelta(1)
    found = re.search(rf"\b({'|'.join(_DAYS)})\b", text)
    return now + timedelta((_DAYS.index(found.group(1)) - now.weekday() - 1) % 7 + 1) if found else None


def _is_code(text: str) -> bool:
    return re.fullmatch(r"[A-Za-z]{3}", text) is not None


@dataclass
class Told:
    said: str
    rows: list[tuple[str, str]] = field(default_factory=list)  # name, facts
    source: str = ""


class ServiceProblem(RuntimeError):
    """Said to the user as it is."""


class Services:
    def __init__(self, fetch: Callable[[str], str], ask: Callable[[str], str], path: Path | None = None) -> None:
        """``ask`` puts a question to the user and returns the answer."""
        self._fetch, self._ask = fetch, ask
        self._path = path or config.SERVICES_FILE
        try:
            known = json.loads(self._path.read_text("utf-8"))
            self._allowed: dict[str, bool] = {k: v for k, v in known.items() if k in ABOUT and isinstance(v, bool)}
        except (OSError, ValueError, AttributeError):
            self._allowed = {}

    def may(self, name: Name) -> bool:
        """Asks the first time. Only a clear yes counts, and only that is kept."""
        if self._allowed.get(name):
            return True
        who, sees = ABOUT[name]
        answer = self._ask(f"For this I would ask {who}. It only gets to see {sees}, and your internet address, as every website does. "
                           "May I use it from now on?")
        if re.match(r"(?i)^\W*(?:yes|yeah|yep|sure|ok(?:ay)?|of course|please do|go(?: ahead)?|you may|fine|allow)\b", answer):
            self._allowed[name] = True
            self._path.write_text(json.dumps(self._allowed, indent=1), "utf-8")
            return True
        return False

    def _get(self, address: str, **query: Any) -> Any:
        page = self._fetch(f"{address}?{urlencode(query)}")
        found = re.search(r"(?is)<pre[^>]*>(.*?)</pre>", page)
        text = unescape(found.group(1)) if found else page
        try:
            return json.loads(text)
        except ValueError:
            raise ServiceProblem("The service did not answer. Maybe there is no internet.") from None

    def rate(self, one: str, other: str) -> float | None:
        """How much one unit is in the other currency, or None if that is not known or not allowed."""
        if one.upper() == other.upper():
            return 1.0
        if not _is_code(one) or not _is_code(other) or not self.may("exchange rates"):
            return None
        try:
            value = self._get("https://api.frankfurter.dev/v1/latest", base=one.upper(), symbols=other.upper())["rates"][other.upper()]
            return float(value) if float(value) > 0 else None
        except (ServiceProblem, KeyError, TypeError, ValueError):
            return None

    def answer(self, call: Call, now: datetime) -> Told:
        if call.service == "none":
            raise ServiceProblem("There is no service for that.")
        try:
            return {"weather": self._weather, "trains": self._trains, "exchange rates": self._money,
                    "places nearby": self._places}[call.service](call, now)
        except (KeyError, IndexError, TypeError, ValueError) as error:
            raise ServiceProblem("The service gave an answer that I do not understand.") from error

    # The four services
    def _where(self, place: str, country: str) -> tuple[str, float, float]:
        query: dict[str, Any] = {"name": place, "count": 5, "language": "en", "format": "json"}
        found = self._get("https://geocoding-api.open-meteo.com/v1/search", **query).get("results") or []
        if not found:
            raise ServiceProblem(f"I do not find a place called {place}.")
        best = next((f for f in found if f.get("country_code", "").upper() == country.upper()), found[0])
        return f"{best['name']}, {best.get('country', '')}".strip(", "), float(best["latitude"]), float(best["longitude"])

    def _weather(self, call: Call, now: datetime) -> Told:
        where, lat, lon = self._where(call.place, call.country)
        data = self._get("https://api.open-meteo.com/v1/forecast", latitude=lat, longitude=lon, timezone="auto", forecast_days=7,
                         daily="weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum")["daily"]
        rows, day_said = [], ""
        wished = _moment(call.when) or now
        for i, day in enumerate(data["time"]):
            date = datetime.fromisoformat(day)
            name = "Today" if date.date() == now.date() else "Tomorrow" if date.date() == now.date() + timedelta(1) else f"{date:%A}"
            low, high = round(data["temperature_2m_min"][i]), round(data["temperature_2m_max"][i])
            chance = data["precipitation_probability_max"][i]
            sky = _sky(data["weather_code"][i])
            wet = f", {chance} percent chance of rain or snow" if chance is not None else ""
            rows.append((name, f"{sky}, {low} to {high} degrees{wet}"))
            if date.date() == wished.date():
                day_said = f"{name} in {where}: {sky}, {low} to {high} degrees{wet}."
        if not day_said:
            raise ServiceProblem("The forecast only reaches seven days ahead.")
        return Told(day_said, rows, "Open-Meteo")

    def _trains(self, call: Call, now: datetime) -> Told:
        when = _moment(call.when) or now
        found = self._get("https://transport.opendata.ch/v1/connections", **{
            "from": call.place, "to": call.to, "date": f"{when:%Y-%m-%d}", "time": f"{when:%H:%M}", "limit": 5,
            "isArrivalTime": int(call.arrive)})["connections"]
        if not found:
            raise ServiceProblem(f"I find no connection from {call.place} to {call.to}.")
        ends = [found[0][k]["station"]["name"] for k in ("from", "to")]
        for asked, got in zip((call.place, call.to), ends):  # the timetable guesses if it does not know a name
            if not set(_plain(asked)) & set(_plain(got)) or len(_plain(asked)) > 1 and len(set(_plain(asked)) & set(_plain(got))) < 2:
                raise ServiceProblem(f"The timetable does not know {asked}. Is there another name for that stop?")
        rows = []
        for way in found:
            start, end = (datetime.fromisoformat(way[k][t][:19]) for k, t in (("from", "departure"), ("to", "arrival")))
            days, hours, minutes = re.fullmatch(r"(\d+)d(\d+):(\d+):\d+", way["duration"]).groups()  # type: ignore[union-attr]
            whole = (int(days) * 24 + int(hours)) * 60 + int(minutes)
            changes = way["transfers"]
            platform = way["from"].get("platform")
            rows.append((f"{start:%H:%M} to {end:%H:%M}", (f"{whole // 60} h " if whole >= 60 else "") + f"{whole % 60} min, " + (
                "direct" if not changes else f"{changes} change{'s' if changes > 1 else ''}") + (f", platform {platform}" if platform else "")))
        first, last = ends
        pick = rows[-1] if call.arrive else rows[0]
        return Told(f"{'The latest that fits' if call.arrive else 'The next one'} from {first} to {last} leaves at {pick[0].replace(' to ', ' and arrives at ')}: "
                    f"{pick[1]}.", rows, "transport.opendata.ch")

    def _money(self, call: Call, now: datetime) -> Told:
        rate = self.rate(call.from_currency, call.to_currency)
        if rate is None:
            raise ServiceProblem(f"I have no rate from {call.from_currency.upper()} to {call.to_currency.upper()}.")
        amount = call.amount or 1.0
        return Told(f"{amount:,.2f} {call.from_currency.upper()} are {amount * rate:,.2f} {call.to_currency.upper()}, at the central "
                    "bank's rate. Your bank takes a little more.", [], "Frankfurter")

    def _places(self, call: Call, now: datetime) -> Told:
        where, lat, lon = self._where(call.place, call.country)
        key, value = call.kind.split("=")
        found = self._get("https://overpass.osm.ch/api/interpreter", data=f"[out:json][timeout:15];nwr[{key}={value}](around:3000,{lat:.4f},{lon:.4f});"
                          "out center 40;")["elements"]
        rows = []
        for place in found:
            tags = place.get("tags", {})
            at = place.get("center", place)
            if not tags.get("name") or "lat" not in at:
                continue
            far = math.hypot((at["lat"] - lat) * 111.2, (at["lon"] - lon) * 111.2 * math.cos(math.radians(lat)))
            street = f"{tags.get('addr:street', '')} {tags.get('addr:housenumber', '')}".strip()
            rows.append((far, tags["name"][:70], ", ".join(filter(None, (
                street, f"{far:.1f} km from the centre", f"open {tags['opening_hours']}"[:80] if tags.get("opening_hours") else "")))))
        rows.sort()
        if not rows:
            raise ServiceProblem(f"The map shows nothing like that within 3 kilometres of {where}.")
        return Told(f"I found {len(rows)} near {where}. The closest is {rows[0][1]}, {rows[0][0]:.1f} kilometres from the centre.",
                    [(name, facts) for _, name, facts in rows[:7]], "OpenStreetMap")


def _plain(name: str) -> list[str]:
    flat = name.casefold().translate(str.maketrans({"ü": "u", "ö": "o", "ä": "a", "é": "e", "è": "e", "à": "a"})).replace("ue", "u")
    return re.findall(r"[a-z]{3,}", flat)


def _moment(text: str) -> datetime | None:
    for form in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text.strip(), form)
        except ValueError:
            continue
    return None


def _sky(code: int) -> str:
    return ("clear" if code == 0 else "partly cloudy" if code < 3 else "cloudy" if code == 3 else "foggy" if code < 50 else
            "drizzle" if code < 60 else "rain" if code < 70 else "snow" if code < 80 else "showers" if code < 85 else
            "snow showers" if code < 90 else "thunderstorms")
