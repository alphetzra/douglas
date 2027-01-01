"""Data from the web: reading pages, units and currencies, judging by code, services and their safety. No internet needed."""

import csv
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from core import scout, services, webdata
from core.browser import Page
from core.research import Item, Wish
from core.talk import needs_facts, topic_of
from core.walker import _CELL, _IMAGE, _LINK, _NO_COOKIES, _TEXT, Sheet, compose, is_harmless

T, L, I, C = _TEXT, _LINK, _IMAGE, _CELL
SHOP = "https://www.shop.example/p/"


def order(**change: Any) -> webdata.WebOrder:
    base = dict(title="Office chairs", item="office chair", fits_if="A chair.", place="", currency="CHF", words="Bürostuhl",
                columns=[Wish(name=n, kind=k, several_values=False) for n, k in (("Name", "text"), ("Price", "number"), ("Rating", "number"), ("Reviews", "number"))],
                searches=["office chair"], sites=["shop.example"], sort_by="Price", sort="lowest first", how_many=10, fixed_facts=False, must_be_in="",
                limits=[webdata.Limit(column="Rating", rule="at least", value="4.3"), webdata.Limit(column="Reviews", rule="at least", value="20")])
    return webdata.WebOrder(**(base | change))


# --- Reading pages ---------------------------------------------------------------
def test_the_rows_of_a_table_stay_together_with_their_link() -> None:
    row = lambda *cells: [(C, "", "", "row"), *[(C, cell, "", "gridcell") for cell in cells]]  # noqa: E731
    sheet = compose("https://wiki.example/lakes", "Lakes", [
        (T, "The largest is", "", ""), (L, "Lake Geneva", "https://wiki.example/geneva", ""),
        *row("Name", "km2", "m", "ft"), *row("Lake Geneva [2]", "580.03", "310", "1,020"),
        (L, "Lake Geneva", "https://wiki.example/geneva", ""), (T, "580.03", "", ""), *row("Lake Zurich", "88.17", "", "446"), (T, "Read more", "", "")])
    assert "Name | km2 | m | ft" in sheet.lines and "Lake Zurich | 88.17 | - | 446" in sheet.lines
    assert "[1] Lake Geneva | 580.03 | 310 | 1,020" in sheet.lines and sheet.lines[-1] == "Read more"


def test_prices_stay_with_their_currency_and_clutter_goes() -> None:
    parts: list[tuple[int, str, str, str]] = []
    for n in range(7):
        parts += [(L, f"Chair {n}", f"{SHOP}{n}?ref={'x' * 300}", ""), (T, "EUR", "", ""), (T, f"{90 + n},50", "", ""), (I, f"4.{n} von 5 Sternen", "", ""),
                  (T, "Free delivery possible", "", "")]
    sheet = compose("https://www.shop.example/s", "Chairs", parts)
    assert "EUR 93,50 | 4.3 von 5 Sternen" in sheet.lines and "Free delivery" not in sheet.text
    assert sheet.links[1] == ("Chair 0", f"{SHOP}0")  # without the tracking code


@pytest.mark.parametrize("words", ["Nur das Nötigste", "Alle ablehnen", "Reject all", "Continue without accepting", "Rifiuta tutto", "Tout refuser", "Only necessary cookies"])
def test_cookies_are_refused(words: str) -> None:
    assert _NO_COOKIES.match(words)


@pytest.mark.parametrize("words", ["Accept all", "Allem zustimmen", "Alle akzeptieren", "OK", "In den Warenkorb", "Buy now", "Anmelden", "Continue", "Weiter"])
def test_nothing_else_is_ever_pressed(words: str) -> None:
    assert not _NO_COOKIES.match(words)


def test_addresses_that_do_something_are_not_opened() -> None:
    for path in ("cart/add?id=1", "checkout", "login", "account/orders", "wishlist", "item?action=buy-now", "unsubscribe?u=1"):
        assert not is_harmless(f"https://www.shop.example/{path}")
    assert is_harmless("https://www.shop.example/p/chair-12") and not is_harmless("http://shop.example/a") and not is_harmless("https://127.0.0.1/x")


def test_a_check_for_humans_is_noticed() -> None:
    assert compose("https://a.example", "Shop", [(T, "Please confirm that you are not a robot", "", "")]).trouble == "human"
    assert compose("https://a.example", "Access denied", [(T, "Error 403", "", "")]).trouble == "refused"
    assert compose("https://a.example", "Shop", [(T, "Nice chairs", "", "")]).trouble == ""


# --- Numbers -----------------------------------------------------------------------
@pytest.mark.parametrize("text,number", [("CHF 1'249.–", 1249), ("1.249,00 €", 1249), ("$1,249.50", 1249.5), ("291,58", 291.58), ("4.7 von 5 Sternen", 4.7),
                                         ("1,438 ratings", 1438), ("CHF 125.90 RRP: CHF 134.30", 125.9), ("2 345 km", 2345), ("0.125", 0.125), ("none", None)])
def test_numbers_are_read_as_people_write_them(text: str, number: float | None) -> None:
    assert webdata.number_of(text) == number


def test_feet_are_never_taken_for_metres() -> None:
    assert webdata.in_unit("1,017 ft", "Max depth m") == pytest.approx(309.98, abs=0.01)
    assert webdata.in_unit("310 m", "Max depth m") == 310 and webdata.in_unit("223.95 sq mi", "Area km2") == pytest.approx(580.03, abs=0.01)
    assert webdata.in_unit("12 kg", "Max depth m") is None and webdata.in_unit("4.5", "Rating") == 4.5
    assert webdata.labelled("Length km", "3,530") == "length 3,530 km" and webdata.labelled("Countries", "Russia") == "countries Russia"


def test_what_is_not_on_the_page_is_dropped() -> None:
    part = "[3] Chair Blue\nCHF 99.90 | 4.5 of 5 | 210 ratings\n" + "words " * 400 + "\n[4] Chair Red\nCHF 55.00 | 4.9 of 5 | 31 ratings"
    sheet = Sheet("https://www.shop.example/s", links={3: ("Chair Blue", f"{SHOP}3"), 4: ("Chair Red", f"{SHOP}4")})
    good = webdata.checked(order(), webdata.Row(link=3, values=["Chair Blue", "CHF 99.90", "4.5", "210"]), part, sheet)
    assert good is not None and good.values == {"Name": "Chair Blue", "Price": 99.9, "Rating": 4.5, "Reviews": 210} and good.url == f"{SHOP}3"
    mixed = webdata.checked(order(), webdata.Row(link=3, values=["Chair Blue", "CHF 55.00", "4.5", "210"]), part, sheet)
    assert mixed is not None and "Price" not in mixed.values  # the price of another chair
    assert webdata.checked(order(), webdata.Row(link=0, values=["Chair Green", "CHF 99.90", "4.5", "210"]), part, sheet) is None


# --- Judging ------------------------------------------------------------------------
def item(name: str, price: Any, rating: Any, reviews: Any, currency: str = "CHF") -> Item:
    values = {"Name": name, "Price": price, "Rating": rating, "Reviews": reviews}
    return Item(f"{SHOP}{name}", {"Price currency": currency}, "", {k: v for k, v in values.items() if v is not None})


def test_the_cheapest_good_one_wins_and_the_rest_has_a_reason() -> None:
    items = [item("a", 90, 4.6, 300), item("b", 40, 3.9, 900), item("c", 60, 4.5, 80), item("d", 30, 4.9, 3), item("e", 20, None, None), item("c", 60, 4.5, 80)]
    good, out = webdata.judge(order(), items)
    assert [i.values["Name"] for i in good] == ["c", "a", "e"] and good[2].fit == "medium" and "does not say: Rating" in good[2].reason
    assert {i.values["Name"]: i.reason for i in out} == {"b": "Rating 3.9, wanted at least 4.3", "d": "Reviews 3, wanted at least 20"}


def test_currencies_are_converted_or_not_compared() -> None:
    items = [item("a", 100.0, 4.6, 300, "EUR"), item("b", 95.0, 4.6, 300), item("c", 10.0, 4.6, 300, "USD")]
    note = webdata.convert_prices(order(), items, lambda one, other: 0.92 if one == "EUR" else None)
    good, _ = webdata.judge(order(), items)
    assert [i.values["Name"] for i in good] == ["a", "b", "c"] and items[0].values["Price"] == 92 and "0.92" in note
    assert "Price" not in items[2].values and good[2].fit == "medium" and "10.00 USD" in good[2].reason


class FakeWeb:
    def __init__(self, sheets: dict[str, Sheet]) -> None:
        self.sheets, self.visited = sheets, []

    def visit(self, url: str, scrolls: int = 2, search: bool = False) -> Sheet:
        self.visited.append(url)
        return self.sheets.get(url, Sheet(url, trouble="refused"))

    def as_page(self, words: str) -> Page:
        return Page("https://search", words, [("Other", "https://www.other.example/chairs"), ("Closed", "https://closed.example/")])

    def look_again(self, sheet: Sheet) -> Sheet:
        return self.visit(sheet.url)


class Reads:
    """Plays the model: copies every line that looks like a chair."""

    def ask(self, reply: type, system: str, user: str, cancelled: Any = None) -> Any:
        if reply is webdata.Strangers:
            return webdata.Strangers(numbers=[])
        if reply is webdata.Missing:
            return webdata.Missing(values=["4.8", "55"] if "4.8" in user else [])
        rows = [webdata.Row(link=int(n), values=[name, price, rating, reviews]) for n, name, price, rating, reviews in
                re.findall(r"\[(\d+)\] (Chair \w+)\n(CHF [\d.]+)(?: \| ([\d.]+) of 5 \| (\d+) ratings)?", user)]
        return webdata.Rows(rows=rows, open=[9] if "see all" in user else [])


def test_it_walks_reads_follows_and_completes() -> None:
    def sheet(url: str, text: str, links: dict[int, tuple[str, str]]) -> Sheet:
        return Sheet(url, "Chairs", [*text.split("\n"), "x" * 220], links)
    begin = "https://www.shop.example/all"
    web = FakeWeb({
        "https://www.other.example/chairs": sheet("https://www.other.example/chairs", "see all chairs", {9: ("all", "https://www.other.example/list")}),
        "https://www.other.example/list": sheet("https://www.other.example/list", "[2] Chair Two\nCHF 50.00", {2: ("Chair Two", "https://www.other.example/two")}),
        "https://www.other.example/two": sheet("https://www.other.example/two", "Chair Two\n4.8 | 55 ratings", {}),
        begin: sheet(begin, "[1] Chair One\nCHF 70.00 | 4.6 of 5 | 210 ratings", {1: ("Chair One", f"{SHOP}one")})})
    plan = order()
    original, webdata.search_page = webdata.search_page, lambda site, words: begin
    try:
        found = webdata.gather(Reads(), plan, web, lambda: False, lambda text: None, lambda a, b: None)  # type: ignore[arg-type]
    finally:
        webdata.search_page = original
    assert [i.values["Name"] for i in found.items] == ["Chair Two", "Chair One"] and found.items[0].values["Rating"] == 4.8
    assert found.refused == ["closed.example"] and "The cheapest one that fits is Chair Two, 50 CHF, 4.8 of 5 stars, 55 reviews, at other.example." in webdata.spoken(found)
    assert "closed.example did not let me in" in webdata.spoken(found)


def test_only_known_words_ask_for_a_file() -> None:
    class Plans:
        def ask(self, *args: Any) -> webdata.WebOrder:
            return order(sites=["https://www.Amazon.de/x", "not a site"], sort_by="price", columns=[
                Wish(name="Name", kind="text", several_values=False), Wish(name="Price CHF", kind="number", several_values=False)],
                limits=[webdata.Limit(column="Price CHF", rule="at most", value=": 100"), webdata.Limit(column="Colour", rule="contains", value="red")])
    plan = webdata.plan(Plans(), "cheapest chair in a spreadsheet", "", lambda: False)  # type: ignore[arg-type]
    assert plan is not None and plan.wants == "a spreadsheet" and plan.sites == ["amazon.de"]
    assert plan.columns[1].name == "Price" and plan.sort_by == "Price" and [(x.column, x.value) for x in plan.limits] == [("Price", "100")]
    other = webdata.plan(Plans(), "cheapest chair", "", lambda: False)  # type: ignore[arg-type]
    assert other is not None and other.wants == "to hear the answer"


def test_the_data_becomes_a_file_without_formulas(tmp_path: Path) -> None:
    good, out = webdata.judge(order(), [item("=HYPERLINK(1)", 60, 4.5, 80)])
    found = webdata.Findings(order(), good, out, {"shop.example": 1}, [], 1.0)
    path = webdata.as_file(found, tmp_path)
    rows = list(csv.reader(path.open(encoding="utf-8-sig")))
    assert rows[0] == ["Name", "Price (CHF)", "Rating", "Reviews", "Fits", "Site", "Link"] and rows[1][0] == "'=HYPERLINK(1)"
    assert webdata.workbook(path, tmp_path / "out").stat().st_size > 1000


# --- Services ----------------------------------------------------------------------------
@pytest.mark.parametrize("address,word", [
    ("http://api.example.org/a", "encrypted"), ("https://192.168.1.4/a", "ordinary"), ("https://api.example.org/a?api_key=1", "key"), ("https://api.example.org/a?token=x", "key"),
    ("https://api.example.org/a?callback=https://evil.org", "key"), ("https://api.example.org/users/delete?id=1", "change"), ("https://api.example.org/a?action=create", "change"),
    ("https://api.example.org/a?q=anna@mail.com", "private"), ("https://api.example.org/a?q=Martin+Basel", "private"), ("https://api.example.org/sparql?query=SELECT", "program"),
    ("https://user:pw@api.example.org/a", "ordinary"), ("https://api.example.org/data.exe", "ordinary")])
def test_unsafe_services_are_refused_by_code(address: str, word: str) -> None:
    assert word in scout.objection(address, ["Martin"])


def test_harmless_services_pass() -> None:
    for address in ("https://date.nager.at/api/v3/PublicHolidays/2027/CH", "https://earthquake.usgs.gov/fdsnws/event/1/query?format=geojson&starttime=2026-12-31&minmagnitude=4.5"):
        assert scout.objection(address, ["Martin"]) == ""


class Scouts:
    def __init__(self, *addresses: str) -> None:
        self.addresses, self.asked = list(addresses), []

    def ask(self, reply: type, system: str, user: str, cancelled: Any = None) -> Any:
        self.asked.append(user)
        if reply is scout.Proposal:
            address = self.addresses.pop(0) if self.addresses else ""
            return scout.Proposal(exists=bool(address), name="Quake Office", address=address)
        return scout.Reply(kind="one answer", options=[], answer="The strongest had 6.1. It killed 400 people.")


KNOWN = Page("s", "quakes.org is a public API", [("a", "https://one.org/x"), ("b", "https://two.com/y")])
DATA = '<html><body><pre>{"quakes": [{"place": "Indonesia", "mag": 6.1}, {"place": "Greece", "mag": 4.7}]}</pre></body></html>'


def test_a_service_is_found_checked_allowed_once_and_remembered(tmp_path: Path) -> None:
    questions: list[str] = []
    fetched: list[str] = []

    def fetch(url: str) -> str:
        fetched.append(url)
        return DATA if "format=geojson" in url else "<html>Bad format, use geojson</html>"
    path = tmp_path / "found.json"
    model = Scouts("http://plain.org/q", "https://api.quakes.org/q?format=json", "https://api.quakes.org/q?format=geojson")
    agent = scout.Scout(model, fetch, lambda q: questions.append(q) or "yes", lambda words: KNOWN, path)  # type: ignore[arg-type,func-returns-value]
    found = agent.answer("Strongest earthquake?", [], lambda: False)
    assert found is not None and found[0].said == "The strongest had 6.1."  # the invented number is gone
    assert len(questions) == 1 and "format=json" in questions[0] and "not encrypted" in model.asked[1] and "use geojson" in model.asked[2]
    assert scout.rows_of(found[1]) == [{"place": "Indonesia", "mag": 6.1}, {"place": "Greece", "mag": 4.7}]
    again = scout.Scout(Scouts("https://api.quakes.org/q?format=geojson&x=1"), fetch, lambda q: pytest.fail("asked again"), lambda w: None, path)  # type: ignore[arg-type]
    assert again.answer("Strongest earthquake?", [], lambda: False) is not None


def test_unknown_or_unwanted_services_get_nothing(tmp_path: Path) -> None:
    never = lambda url: pytest.fail("fetched")  # noqa: E731
    alone = Page("s", "nothing", [("a", "https://one.org/x")])
    for page, answer in ((alone, "yes"), (KNOWN, "no"), (KNOWN, ""), (None, "yes")):
        agent = scout.Scout(Scouts("https://api.quakes.org/q"), never, lambda q, a=answer: a, lambda w, p=page: p, tmp_path / "f.json")  # type: ignore[arg-type,misc]
        assert agent.answer("x", [], lambda: False) is None
    assert not (tmp_path / "f.json").exists()


def test_the_four_services_ask_first_and_answer_in_words(tmp_path: Path) -> None:
    asked: list[str] = []

    def fetch(url: str) -> str:
        data: Any = {"rates": {"CHF": 0.92}} if "frankfurter" in url else {"results": [
            {"name": "Rheinfelden", "country": "Germany", "country_code": "DE", "latitude": 47.5, "longitude": 7.8},
            {"name": "Rheinfelden", "country": "Switzerland", "country_code": "CH", "latitude": 47.55, "longitude": 7.79}]} if "geocoding" in url else {"daily": {
                "time": ["2026-12-31", "2027-01-01"], "weather_code": [0, 61], "temperature_2m_max": [4.4, 7.6], "temperature_2m_min": [-1.2, 2.1],
                "precipitation_probability_max": [0, 90], "precipitation_sum": [0, 5]}}
        return f"<pre>{json.dumps(data)}</pre>"
    use = services.Services(fetch, lambda q: asked.append(q) or "yes", tmp_path / "s.json")  # type: ignore[func-returns-value]
    assert use.rate("EUR", "CHF") == 0.92 and use.rate("EUR", "CHF") == 0.92 and len(asked) == 1 and "only gets to see the two currencies" in asked[0]
    now = datetime(2026, 12, 31, 16)
    call = services.Call(service="weather", place="Rheinfelden", country="CH", to="", when="2027-01-01 08:00", arrive=False, amount=0, from_currency="", to_currency="", kind="")
    assert use.answer(call, now).said == "Tomorrow in Rheinfelden, Switzerland: rain, 2 to 8 degrees, 90 percent chance of rain or snow."
    no = services.Services(fetch, lambda q: "no", tmp_path / "other.json")
    assert no.rate("EUR", "CHF") is None and not (tmp_path / "other.json").exists()


def test_days_are_counted_by_code() -> None:
    now = datetime(2026, 12, 31, 16)  # a Thursday
    assert [d and d.day for d in (services.day_meant(t, now) for t in ("rain tomorrow?", "the day after tomorrow", "on Friday", "on Thursday", "will it rain"))] == [1, 2, 1, 7, None]


# --- Never from memory -----------------------------------------------------------------------
@pytest.mark.parametrize("text", ["What are the five largest lakes in Switzerland and how deep are they?", "How many people live in Portugal?", "When was the Eiffel tower built?",
                                  "Who won the last world cup?", "Make me a spreadsheet of the ten longest rivers in Europe"])
def test_facts_of_the_world_are_looked_up(text: str) -> None:
    assert needs_facts(text) and topic_of(text) == "unsure"


@pytest.mark.parametrize("text", ["What do you think is the best idea?", "How many reminders do I have?", "Why do cats purr?", "How old are you?", "Who is my best friend?"])
def test_talk_stays_talk(text: str) -> None:
    assert not needs_facts(text)


def test_a_stool_is_not_the_cheapest_chair() -> None:
    class Sorts:
        def ask(self, *args: Any) -> webdata.Strangers:
            return webdata.Strangers(numbers=[1])
    good, _ = webdata.judge(order(), [item("Arbeitshocker", 40, 4.4, 126), item("Chair", 47, 4.5, 826)])
    kept, out = webdata.without_strangers(Sorts(), order(), good, lambda: False)  # type: ignore[arg-type]
    assert [i.values["Name"] for i in kept] == ["Chair"] and out[0].reason == "It does not look like what you asked for: office chair"


def test_the_same_town_in_another_country_does_not_count() -> None:
    here, there = item("Flat", 900, 4.5, 50), item("Wohnung", 500, 4.5, 50)
    here.url, there.url = "https://www.homes.ch/1", "https://www.homes.de/1"
    good, out = webdata.judge(order(must_be_in="CH"), [here, there])
    assert good == [here] and out == [there] and there.reason == "in another country"
    assert len(webdata.judge(order(), [here, there])[0]) == 2  # goods may come from abroad


def test_weekends_are_counted_by_code() -> None:
    for day in (31, 1, 2, 3):  # Thursday to Sunday
        now = datetime(2026, 12, 31) if day == 31 else datetime(2027, 1, day)
        assert "This weekend: 2027-01-02 to 2027-01-03. Next weekend: 2027-01-09 to 2027-01-10" in webdata.calendar(now)
    assert "Friday is 2027-01-01" in webdata.calendar(datetime(2026, 12, 31))


def test_result_pages_come_first_and_empty_sites_end_the_search() -> None:
    web = FakeWeb({})
    web.visit = lambda url, scrolls=2, search=False: (web.visited.append(url), Sheet(url, "x", ["nothing here " * 30]))[1]  # type: ignore[method-assign]
    web.as_page = lambda words: Page("s", words, [("a", f"https://www.site{n}.org/x") for n in range(4 * len(web.visited), 4 * len(web.visited) + 4)])  # type: ignore[method-assign]
    fly = "https://www.fly.example/BSL-ROM/2027-01-09"
    found = webdata.gather(Reads(), order(sites=[], addresses=[fly, "https://www.fly.example/login"]), web, lambda: False, lambda t: None, lambda a, b: None)  # type: ignore[arg-type]
    assert web.visited[0] == fly and len(web.visited) <= 6 and not found.items
