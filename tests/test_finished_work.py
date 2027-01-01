"""Finished files from real data: research, workbooks, documents, texts and quick questions."""

import json
import zipfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from xml.dom.minidom import parseString

import pytest

import config
import main
from core.browser import Page
from core.executor import Executor
from core.orders import Order, is_go, understand
from core.report_table import build, save
from core.research import (
    Item, Link, Mapping, ResearchOrder, Row, Rows, Survivors, Wish, convert, foreign_currency,
    item_links, list_pages, records, research, without_twins,
)
from core.safety import ABORT_EVENT, ConfirmationGate
from core.sheets import Column, Table, Workbook, letter, write_workbook
from core.vlm_client import AgentResponse
from core.worddoc import write_document
from core.writing import Order as TextOrder
from core.writing import (
    form_faults, is_supported, text_faults, unused_facts, without_hollow_sentences,
)
from tests.conftest import MONITORS, FakeDesktop, FakeInput, make_frame

WANTED = ResearchOrder(
    title="Flats in Lucerne", item="flat for rent", fits_if="a flat in Lucerne", related=["Loft"],
    place="Lucerne", currency="CHF", searches=["flats Lucerne", "Wohnung Luzern"], columns=[
        Wish(name="Title", kind="text", several_values=False),
        Wish(name="Agency", kind="text", several_values=False),
        Wish(name="Price", kind="number", several_values=False),
        Wish(name="Published", kind="date", several_values=False),
        Wish(name="Features", kind="text", several_values=True)])
HOME = "https://homes.org/en/list/"


def flat(number: int, title: str, currency: str = "CHF") -> str:
    record = {"@context": "x", "@type": "Apartment", "name": title, "datePosted": f"2026-12-{number:02}",
              "seller": {"@type": "Organization", "name": "Nest AG" if number % 2 else "Nest"},
              "offers": {"price": 1000 + number, "priceCurrency": currency},
              "description": "&lt;p&gt;Bright flat with balcony and lift near the lake. " + "Text. " * 20}
    return (f'<title>{title}</title><script type="application/ld+json">{json.dumps(record)}</script>'
            f"<p>{'Bright flat with balcony and lift. ' * 10}</p>")


SITE = {HOME: "<nav><a href='/en/about'>About</a></nav>" + "".join(
    f"<a href='/en/flat/{100000 + n}?pos={n}'>{t}</a>" for n, t in (
        (1, "Flat by the lake"), (2, "Loft in the old town"), (3, "Parking space"), (4, "Flat in dollars")))
    + "text " * 100,
    "https://homes.org/en/flat/100001": flat(1, "Flat by the lake"),
    "https://homes.org/en/flat/100002": flat(2, "Loft in the old town"),
    "https://homes.org/en/flat/100004": flat(4, "Flat in dollars", "USD"),
    "https://homes.org/robots.txt": "", "https://closed.org/robots.txt": "User-agent: *\nDisallow: /"}


class Model:
    def __init__(self) -> None:
        self.asked: list[str] = []

    def ask(self, reply: type, system: str, user: str, cancelled: Any = None) -> Any:
        self.asked.append(user)
        if reply is Survivors:
            return Survivors(numbers=[n for n, line in enumerate(user.split("\n"), 1)
                                      if "Parking" not in line])
        if reply is Mapping:
            return Mapping(links=[Link(column="Title", fields=["name"]),
                                  Link(column="Agency", fields=["seller.name"]),
                                  Link(column="Price", fields=["offers.price"]),
                                  Link(column="Published", fields=["datePosted"])])
        rows = []
        for n, block in enumerate(user.split("ITEM ")[1:], 1):
            title = block.split(": ", 1)[1].split(" | ")[0]
            rows.append(Row(number=n, title=title, place_and_limits="met", reason="It is a flat",
                            same_kind="different" if "Loft" in title else "exactly",
                            values=["balcony, lift, swimming pool"]))
        return Rows(rows=list(reversed(rows)))  # the order of answers must not matter


def run_research() -> Any:
    read: list[str] = []

    def fetch(url: str) -> str:
        read.append(url)
        return SITE.get(url, "")

    results = [Page("", "", [("Flats in Lucerne", HOME), ("Flats Lucerne", "https://closed.org/flats"),
                             ("Something else", "https://other.org/x")])]
    found = research(Model(), WANTED, results, fetch, lambda: False, lambda text: None)  # type: ignore
    return found, read


def test_research_reads_judges_and_keeps_only_what_is_true() -> None:
    found, read = run_research()
    assert found is not None
    best = found.items[0]
    assert best.values == {"Title": "Flat by the lake", "Agency": "Nest", "Price": 1001,
                           "Published": date(2026, 12, 1), "Features": "balcony, lift"}  # no pool
    assert [(i.values["Title"], i.fit) for i in found.items] == [
        ("Flat by the lake", "high"), ("Loft in the old town", "medium")]  # a named related kind
    reasons = {i.facts.get("name") or i.facts["title"]: i.reason for i in found.others}
    assert "USD" in reasons["Flat in dollars"] and "Parking space" in reasons
    assert "https://homes.org/en/flat/100003" not in read  # its title was enough
    assert found.refused == ["closed.org"] and "https://closed.org/flats" not in read
    assert not any("other.org" in url for url in read)


def test_the_workbook_is_complete_and_never_replaces_another(tmp_path: Path) -> None:
    found, _ = run_research()
    path = save(found, tmp_path / "Douglas")
    assert path.name == "Flats in Lucerne.xlsx" and save(found, tmp_path / "Douglas").stem.endswith(" 2")
    with zipfile.ZipFile(path) as archive:
        parts = {name: archive.read(name).decode() for name in archive.namelist()}
    for name, content in parts.items():
        parseString(content.encode())  # well formed, or Excel would refuse it
        assert f'PartName="/{name}"' in parts["[Content_Types].xml"] or name.endswith((".rels", "s].xml"))
    assert "https://homes.org/en/flat/100001" in parts["xl/worksheets/_rels/sheet2.xml.rels"]
    assert "ROWS(Data1[Title])" in parts["xl/worksheets/sheet1.xml"]
    assert "Flat in dollars" in parts["xl/worksheets/sheet3.xml"]
    assert [c.column for c in build(found).counts] == ["Features"]  # one agency only is no chart


def test_text_from_the_web_can_never_become_a_formula(tmp_path: Path) -> None:
    table = Table("T", [Column("A"), Column("a"), Column("L", "link")],
                  [("=cmd|' /c calc'!A1", "x\x07", "javascript:alert(1)")])
    path = write_workbook(Workbook("t", "s", table), tmp_path / "t.xlsx")
    sheet = zipfile.ZipFile(path).read("xl/worksheets/sheet2.xml").decode()
    assert "<f>" not in sheet and "=cmd|" in sheet and "hyperlink" not in sheet
    assert (letter(0), letter(25), letter(26), letter(701)) == ("A", "Z", "AA", "ZZ")


@pytest.mark.parametrize("value,kind,result", [
    ("FULL_TIME", "text", "Full time"), ("1'250.-", "number", 1250), ("12,5", "number", 12.5),
    ("2026-12-29T10:00:27+01:00", "date", date(2026, 12, 29)), ("soon", "date", None),
    ("https://schema.org/InStock", "text", "In Stock"), ("https://a.org/x.jpg", "text", None),
    ("n/a", "text", None)])
def test_values_are_cleaned(value: str, kind: str, result: Any) -> None:
    assert convert(value, kind) == result


def test_lists_links_twins_and_currencies() -> None:
    assert list(item_links(HOME, SITE[HOME]).values())[0] == "Flat by the lake"
    assert item_links(HOME, "<a href='/en/flat/100001'>only one</a>") == {}
    page = Page("", "", [("Flats Lucerne", f"https://a.org/{n}") for n in range(5)])
    assert list_pages([page], "Flats in Lucerne") == ["https://a.org/0", "https://a.org/1"]
    assert records('<script type="application/ld+json">{broken</script>') == []
    twins = [Item(f"https://{site}.org/x", {}, "", {"T": title, "C": "Roche"}) for site, title in (
        ("a", "Data Engineer (m/w/d) 80-100%"), ("b", "Data Engineer"), ("c", "Cook"))]
    assert len(without_twins(twins, ["T", "C"])) == 2
    assert foreign_currency(Item("", {"offers.priceCurrency": "USD"}, ""), "CHF") == "USD"
    assert foreign_currency(Item("", {"offers.priceCurrency": "CHF"}, ""), "CHF") == ""


# --- Texts ------------------------------------------------------------------
BROKEN = ("Dear Sir,\n\nI built a sales forecast for a dairy company in two years.\n\nSincerely,\n[Your Name]"
          "ast for a dairy.\n\nI built a sales forecast for a dairy company in two years.\n\n[Your Name]")
FACTS = "My name is Ada. I built a sales forecast in R that cut waste by a tenth. I like the sea."


def test_a_broken_text_is_recognised_without_the_model() -> None:
    faults = " ".join(text_faults(BROKEN))
    assert "[Your Name]" in faults and "twice" in faults
    order = TextOrder("write a letter", words=(180, 320))
    assert any("greeting" in fault for fault in form_faults(order, "word " * 100))
    assert unused_facts(FACTS, "I built a sales forecast in R that cut waste by a tenth.") == [
        "My name is Ada.", "I like the sea."]


def test_only_what_the_client_said_is_supported() -> None:
    assert is_supported("cut waste by 10 percent with a sales forecast", FACTS)
    assert not is_supported("led several machine learning projects at a bank", FACTS)
    text = "Dear Sir,\n\nMy forecast cut waste by 10 percent. I am excited about the opportunity.\n\nAda"
    assert without_hollow_sentences(text) == "Dear Sir,\n\nMy forecast cut waste by 10 percent.\n\nAda"


def test_a_document_holds_the_text_exactly_once(tmp_path: Path) -> None:
    path = write_document("# Title\n\nDear **Sir** & Co,\nline two\n\nEnd", tmp_path / "a.docx")
    xml = zipfile.ZipFile(path).read("word/document.xml").decode()
    parseString(xml)
    assert xml.count("Dear ") == 1 and "&amp; Co," in xml and "<w:br/>" in xml and "Heading1" in xml


def test_a_long_text_goes_in_once_and_in_one_piece() -> None:
    desktop, driver = FakeDesktop(), FakeInput()
    executor = Executor(desktop, driver, ConfirmationGate(lambda text: None), MONITORS,
                        lambda x, y: None, settle_s=0)
    text = "A long letter. " * 20
    step = AgentResponse.model_validate({"thought": "", "status": "continue", "actions": [
        {"type": "type_text", "text": text}]}).actions
    assert executor.execute(step, make_frame(desktop)).stopped == "completed"
    again = executor.execute(step, make_frame(desktop))
    assert again.stopped == "failed" and "already in the document" in again.history[-1].summary
    assert driver.log == [("paste", text)]
    executor.begin_task()
    assert executor.execute(step, make_frame(desktop)).stopped == "completed"


# --- Orders and questions ---------------------------------------------------
def test_ordinary_tasks_are_not_delayed() -> None:
    assert understand(None, "open the calculator", lambda: False) is None  # type: ignore[arg-type]


@pytest.mark.parametrize("answer,go", [("go", True), ("ok, go ahead", True), ("", True), ("whatever", True),
                                       ("no preference", True), ("only senior roles", False),
                                       ("go for the cheap ones", False)])
def test_leaving_it_to_douglas(answer: str, go: bool) -> None:
    assert is_go(answer) is go


@pytest.mark.parametrize("answer,expected", [
    ("go", "all sizes"), ("at least three rooms", "at least three rooms")])
def test_the_answer_reaches_the_plan(monkeypatch: pytest.MonkeyPatch, answer: str, expected: str) -> None:
    ABORT_EVENT.clear()
    asked, planned = [], []
    agent = SimpleNamespace(_vlm=None, talk=None, _reading=False, _stopping=lambda: False, report=lambda text, **k: None,
                            _ask_first=lambda text, seconds: (asked.append(text), answer)[1],
                            _gather=lambda goal, known="": planned.append(goal))
    order = Order(kind="table of real items from the web", questions=["How many rooms?"],
                  assumptions="I take all sizes.")
    assert main.Agent._collect(agent, "find flats", order) is None  # type: ignore[arg-type]
    assert asked == ["How many rooms? Or say go, and I take all sizes."]
    assert expected in planned[0]


def test_finished_files_have_a_fixed_place() -> None:
    assert main.documents_folder().name == "Douglas"
    assert config.ABOUT_ME.parent == config.WORKSPACE_DIR
