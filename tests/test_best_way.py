"""Finding out how the best do a kind of work, and making each file look right for what it is."""

import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any
from xml.dom.minidom import parseString

import pytest

import config
from core import bestway, design, inspire
from core.bestway import Craft, CraftStore, Work, best_way, impersonal
from core.browser import Page
from core.inquiry import Reading

@pytest.fixture(autouse=True)
def own_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "WORKSPACE_DIR", tmp_path / "ws")


PAGE = "<html><body><article>" + "<p>The flow timer beats the fixed timer, because it rings only when your attention drops; tests with 200 students show it.</p>" * 12 + "</article></body></html>"
CRAFT = Craft(weighed="Fixed or flexible", best_way="Let the timer follow the attention.", do=["Count up and let the break be a fifth of the work"], advanced=["Ask after each round how deep it was"], avoid=["A sound every minute"])


class Muse:
    def __init__(self, work: Work) -> None:
        self.work, self.seen, self.same = work, [], "none of them"

    def ask(self, form: type, system: str, user: str, stop: Callable[[], bool], think: bool = False) -> Any:
        self.seen.append((form, user))
        return self.work if form is Work else form(same_as=self.same) if form.__name__ == "Same" else Reading(numbers=[1]) if form is Reading else CRAFT


def search(words: Any) -> list[Page]:
    return [Page(url="https://www.google.com/search?q=x", text="results", links=(("Flow timer against Pomodoro, tested", "https://study.example.org/flow"),))]


def test_the_strongest_way_is_found_once_and_remembered(tmp_path: Path) -> None:
    store, asked = CraftStore(tmp_path / "m.db"), []

    def look(words: Any) -> list[Page]:
        asked.append(list(words))
        return search(words)
    muse = Muse(Work(kind="focus timer program", worth_it=True, searches=["best focus timer method compared", "focus timer for Nina Blume"]))
    how = best_way(muse, "Make a focus timer for Nina Blume", store, look, lambda url: PAGE, lambda: False)  # type: ignore[arg-type]
    assert "follow the attention" in how and "WHAT ONLY THE BEST DO" in how and asked == [["best focus timer method compared"]]
    assert "200 students" in muse.seen[-1][1]  # it read the page itself and not only the results
    muse.work = Work(kind="study timer", worth_it=True, searches=[])
    assert best_way(muse, "Make a study timer", store, look, lambda url: PAGE, lambda: False) == ""  # type: ignore[arg-type]
    muse.same = "focus timer program"
    again = best_way(muse, "Make a timer", store, look, lambda url: PAGE, lambda: False)  # type: ignore[arg-type]
    assert again == how and len(asked) == 1 and store.forget("Focus timer program") == 1 and not store.kinds()


def test_small_things_are_just_done(tmp_path: Path) -> None:
    muse = Muse(Work(kind="short note", worth_it=False, searches=[]))
    assert best_way(muse, "Note that I need milk", CraftStore(tmp_path / "m.db"), search, lambda url: PAGE, lambda: False) == ""  # type: ignore[arg-type]
    assert len(muse.seen) == 1


@pytest.mark.parametrize(("text", "fine"), [("best resignation letter examples 2027", True), ("letter for Blume", False), ("rent 1640 letter", False), ("write to a@b.ch", False)])
def test_searches_say_nothing_about_the_user(text: str, fine: bool) -> None:
    assert impersonal(text, "Write a letter for Blume about the rent of 1640") is fine


TEXT = ("# Offer\n\n@right Basel, 3 May\n\n@fact Price: 1200\n@fact Length: 2 h\n\nWe offer **this**\nin two parts, *by hand*, 3 * 4 * 5.\n\n## Parts\n- one\n- two\n\n1. first\n2. second\n\n- [ ] sign\n\n| Item | CHF |\n|---|---|\n| Lamp | 40 |\n| Desk | 210 |\n\n"
        "> Only until Friday\n\n---\n\n@small Without tax\n\n@sign Nina & Co")


STYLE = """page { margin: 16mm 14mm; begin: top; font-family: Georgia; font-size: 10.5pt } top { background: #16324f; padding: 14mm } title { font-size: 30pt; text-transform: uppercase; letter-spacing: 1pt }
side { position: right; width: 60mm; background: #0f766e; sections: Parts } box { background: #e07a5f; border-left: 3pt solid #222 } table-head { background: #16324f; color: #16324f } number { content: yes } shape { left: 150mm; top: -20mm; width: 90mm; height: 90mm; background: #f0b429; border-radius: 50% }"""


def test_a_text_becomes_building_blocks_and_every_word_arrives(tmp_path: Path) -> None:
    assert [b.kind for b in design.blocks(TEXT)] == ["title", "text", "facts", "text", "head", "points", "steps", "ticks", "table", "box", "rule", "text", "sign"]
    assert [(b.kind, b.text or b.items[0]) for b in design.blocks("@center # Menu\n@center ### Primo\n@center - Risotto\n@center Enjoy")] == [("title", "Menu"), ("sub", "Primo"), ("points", "Risotto"), ("text", "Enjoy")]
    from core.filetext import text_of
    long = TEXT + "\n\n## Price\nFair"
    for source in (design.quiet().source, STYLE, STYLE.replace("begin: top", "begin: side").replace("right", "left"), "page { columns: 2; background: #fbf7ef }"):
        look = design.read_style(source)
        assert look is not None
        design.to_word(long, look, tmp_path / "a.docx")
        with zipfile.ZipFile(tmp_path / "a.docx") as archive:
            [parseString(archive.read(name)) for name in archive.namelist()]
        words, page = text_of(tmp_path / "a.docx"), design.to_page(long, look)
        for word in ("Offer", "Basel, 3 May", "1200", "in two parts, by hand, 3 * 4 * 5", "first", "sign", "Desk", "210", "Only until Friday", "Without tax", "Nina & Co", "Fair"):
            assert word in words and word.replace("&", "&amp;") in page.replace("<i>", "").replace("</i>", "")
        assert "**" not in words and "@" not in words


def test_areas_hold_what_the_design_says() -> None:
    text = "# Nina\n\nNurse\n\n## Languages\n- German\n\n## Work\nFive years in Bern\n\n## Skills\n- Care"
    look = design.read_style("page { begin: side } side { sections: Languages | Skills; background: #0f766e }")
    assert look is not None
    where = design.zones(text, look)
    assert [b.text or b.items[0] for b in where.side] == ["Nina", "Nurse", "Languages", "German", "Skills", "Care"] and where.main[0].text == "Work" and not where.top
    assert design.zones("Dear Sir\n\nPlease", look).main and not design.zones("Dear Sir\n\nPlease", look).side  # a letter has no areas to fill


def test_taste_is_free_but_it_stays_readable() -> None:
    look = design.read_style("page { font-family: Comic Nonsense, Arial; color: #eeeeee; font-size: 2pt } head { color: rgb(255, 255, 0); border-bottom: 2px solid #abc } text { background: url(x); margin: 1mm 2mm }")
    assert look is not None and look.get("text", "font-family") == "Arial" and look.raw("head", "border-bottom") == "1.5 solid #aabbcc" and look.points("text", "margin-right") == pytest.approx(5.7)
    assert design._on(look, "text", "#ffffff") == "#1c1c1c" and design._on(look, "head", "#ffffff") == "#1c1c1c" and design._on(look, "head", "#111111") == "#ffff00"
    assert look.points("text", "font-size") >= 8 and design.read_style("no rules at all") is None


@pytest.mark.skipif(not config.IS_WINDOWS, reason="needs Chrome")
def test_what_cannot_be_read_is_measured() -> None:
    bad = design.read_style("page { margin: 14mm } shape { left: 0; top: 0; width: 210mm; height: 60mm; background: #16324f }")
    assert bad is not None and any("cannot be read" in fault for fault in design.faults_in("# Offer\n\nWords", bad)) and design.faults_in("# Offer\n\nWords", design.quiet()) == []


class Studio:
    """Writes two stylesheets; the second only says what changes."""

    def __init__(self) -> None:
        self.asked: list[str] = []
        self.eyes = [design.Eye(seen="flat", good=False, change="Make the title larger"), design.Eye(seen="fine", good=True, change="")]

    def compose(self, system: str, user: str, stop: Any, images: Any = ()) -> str:
        self.asked.append(user)
        return "```css\npage { font-family: Arial }\ntitle { font-size: 20pt; color: #7a1f1f }\n```" if len(self.asked) == 1 else "title { font-size: 44pt; color: #7a1f1f }"

    def look(self, *rest: Any) -> Any:
        return self.eyes.pop(0)


def test_its_own_work_is_looked_at_and_improved(monkeypatch: pytest.MonkeyPatch) -> None:
    from PIL import Image
    monkeypatch.setattr(design, "picture_of", lambda *a: Image.new("RGB", (80, 110), "white"))
    monkeypatch.setattr(design, "faults_in", lambda *a: [])
    studio = Studio()
    look = design.designed(studio, "a poster", "# Hello\n\nWorld", lambda: False, look=lambda purpose: inspire.Examples(["x"], "- a huge word on an empty page"))  # type: ignore[arg-type]
    assert look is not None and look.points("title", "font-size") == 44 and look.get("text", "font-family") == "Arial"
    assert "a huge word on an empty page" in studio.asked[0] and "Make the title larger" in studio.asked[1]


def test_it_looks_at_the_best_until_it_has_seen_enough(tmp_path: Path) -> None:
    from PIL import Image
    seen = [inspire.Seen(best=[inspire.Best(which="first", strong="One huge figure on a calm blue area")], enough=False, search="bold report cover"), inspire.Seen(best=[inspire.Best(which="second", strong="Thin lines and much empty space")], enough=True, search="")]
    searched: list[str] = []

    class Eyes:
        def ask(self, form: type, *rest: Any, **more: Any) -> Any:
            return inspire.Start(kind="sales report", search="beautiful sales report") if form is inspire.Start else form(same_as="sales report")

        def look(self, *rest: Any) -> Any:
            return seen.pop(0)
    store = CraftStore(tmp_path / "m.db")

    def pictures(words: str) -> Any:
        searched.append(words)
        return Image.new("RGB", (50, 40))
    found = inspire.look_around(Eyes(), "a report for my boss", store, pictures, lambda: False)  # type: ignore[arg-type]
    assert searched == ["beautiful sales report", "bold report cover"] and len(found.pictures) == 2 and "huge figure" in found.notes and "empty space" in found.notes
    again = inspire.look_around(Eyes(), "another report", store, None, lambda: False)  # type: ignore[arg-type]  # without the web
    assert len(searched) == 2 and again.notes == found.notes and not again.pictures  # the notes stay, the pictures do not


SHEET_STYLE = "page { font-family: Calibri } title { font-size: 18pt; color: #1f4e79 } head { background: #1f4e79; font-weight: bold; height: 24pt } cell { border-bottom: 0.5pt solid #d5d9df } total { border-top: 1pt solid #1f4e79; font-weight: bold } bar { background: #1f4e79 } good { background: #ddf1e3; color: #1e6b3a }"


def made_of(style: str = SHEET_STYLE, **changes: Any) -> design.SheetDesign:
    columns = [design.ColumnLook(name=n, width=w, number=f, align="", wrap=False, by_value=b, choices=c) for n, w, f, b, c in
               (("Item", 20, "", "", []), ("Price", 10, '#,##0.00"CHF"', "bars", []), ("Left", 10, "nonsense [x", "shades", []), ("State", 10, "", "", ["open", "done"]))]
    base = {"title": "Shopping", "note": "in CHF", "landscape": False, "columns": columns, "marks": [design.Mark(column="state", word="done", tone="good"), design.Mark(column="Price", word="40", tone="bad")],
            "chart": design.SheetChart(kind="bar", labels="Item", values="Price", title="Prices"), "empty_rows": 2}
    look = design.read_style(style, design.SHEET_PARTS)
    assert look is not None
    return design.SheetDesign(design.SheetPlan(**base | changes), look)


def test_a_designed_sheet_still_calculates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from core.build import office
    monkeypatch.setattr(design, "picture_of", lambda *a: None)
    rows = [["Lamp", 40, "=50-B{r}", "open"], ["Desk", 210, "=50-B{r}", "done"], ["Bed", 300, "=B3-B2", "open"]]
    shown = [["Lamp", 40, 10, "open"], ["Desk", 210, -160, "done"], ["Bed", 300, 170, "open"]]
    sheet = design.Sheet("My list", ["Item", "Price", "Left", "State"], rows, shown, ["Price"])

    class Designer:
        def compose(self, *rest: Any, **more: Any) -> str:
            return SHEET_STYLE

        def ask(self, form: type, *rest: Any, **more: Any) -> Any:
            return made_of().plan
    assert design.save_tables(Designer(), tmp_path / "a.xlsx", [sheet], "a shopping list", lambda: False)  # type: ignore[arg-type]
    book = office.read_xlsx(tmp_path / "a.xlsx")["My list"]
    assert book["A1"] == "Shopping" and book["A4"] == "Item" and (book["C5"], book["C6"], book["C7"]) == (10, -160, 170) and book["B10"] == 550 and book["A10"] == "Total"
    with zipfile.ZipFile(tmp_path / "a.xlsx") as archive:
        [parseString(archive.read(name)) for name in archive.namelist()]
        xml, styles, chart = (archive.read(name).decode() for name in ("xl/worksheets/sheet1.xml", "xl/styles.xml", "xl/charts/chart1.xml"))
    assert 'ySplit="4"' in xml and "dataBar" in xml and 'sqref="D5:D9"' in xml and '"done"' in xml.replace("&quot;", '"') and "1F4E79" in chart and '" CHF"' in styles
    assert 'operator="lessThan"' in xml and "nonsense" not in styles  # a wrong number format is left out, and what is below zero turns red
    assert "Shopping" in design.sheet_page(sheet, made_of())


def test_looks_differ_with_the_subject(tmp_path: Path) -> None:
    """Nothing about the look is fixed in the code."""
    sheet = design.Sheet("T", ["Item"], [["a"]], [["a"]])
    files = []
    for style in ("title { color: #7a1f1f } head { border-bottom: 2pt solid #7a1f1f }", SHEET_STYLE):
        design.to_excel(tmp_path / "x.xlsx", [(sheet, made_of(style, columns=[made_of().plan.columns[0]], marks=[], chart=design.SheetChart(kind="none", labels="", values="", title="")))])
        files.append(zipfile.ZipFile(tmp_path / "x.xlsx").read("xl/styles.xml"))
    assert files[0] != files[1] and b"7A1F1F" in files[0] and b"12355B" not in files[0]


def test_a_workbook_of_several_sheets_counts_by_itself(tmp_path: Path) -> None:
    from core import doer
    from core.build import office
    text = ("SHEET: Entries\nCOLUMNS: Date | Category | Amount\n2027-01-02 | Food | 80\n2027-01-05 | Food | 20\n2027-01-07 | Rent | 1200\nTOTALS: Amount\n"
            "SHEET: Summary\nCOLUMNS: Category | Spent | Average | Largest\nFood | =SUMIFS(Entries!C:C,Entries!B:B,A{r}) | =AVERAGEIFS(Entries!C:C,Entries!B:B,A{r}) | =LARGE(Entries!C:C,1)\nBooks | =SUMIFS(Entries!C:C,Entries!B:B,A{r}) | =IFERROR(AVERAGEIFS(Entries!C:C,Entries!B:B,A{r}),0) | 0\n")
    sheets = doer._sheets(text)
    book = {s.name: [[doer._cell(v) for v in row] for row in s.rows] for s in sheets}
    assert list(book) == ["Entries", "Summary"] and doer._shown("Summary", book) == [["Food", 100, 50, 1200], ["Books", 0, 0, 0]]
    parts = [design.Sheet(s.name, s.columns, doer._worked_out(s, book), doer._shown(s.name, book)) for s in sheets]
    plain = [made_of(columns=[design.ColumnLook(name=c, width=12, number="", align="", wrap=False, by_value="", choices=[]) for c in p.columns], marks=[], empty_rows=3,
                      chart=design.SheetChart(kind="none", labels="", values="", title="")) for p in parts]
    design.to_excel(tmp_path / "a.xlsx", list(zip(parts, plain)))
    read = office.read_xlsx(tmp_path / "a.xlsx")
    assert read["Summary"]["B5"] == 100 and read["Summary"]["C5"] == 50 and read["Entries"]["A5"] == "2027-01-02"  # the title above moves nothing
    with pytest.raises(ValueError, match="no sheet"):
        doer._worked_out(sheets[1], {"Summary": book["Summary"]})


def test_addresses_are_links_and_long_tables_can_be_filtered(tmp_path: Path) -> None:
    rows = [[f"Flat {i}", 1000 + i, f"https://homes.example.org/{i}?a=1&b=2"] for i in range(12)]
    sheet = design.Sheet("Flats", ["Name", "Rent", "Link"], rows, rows)
    columns = [design.ColumnLook(name=c, width=12, number="", align="", wrap=False, by_value="", choices=[]) for c in sheet.columns]
    design.to_excel(tmp_path / "a.xlsx", [(sheet, made_of(columns=columns, marks=[], chart=design.SheetChart(kind="bar", labels="Name", values="Rent", title="Rent")))])
    with zipfile.ZipFile(tmp_path / "a.xlsx") as archive:
        xml, rels = archive.read("xl/worksheets/sheet1.xml").decode(), archive.read("xl/worksheets/_rels/sheet1.xml.rels").decode()
    assert 'autoFilter ref="A4:C18"' in xml and xml.count("<hyperlink ") == 12 and rels.count('TargetMode="External"') == 12 and "a=1&amp;b=2" in rels and "drawing1.xml" in rels
    (tmp_path / "keep").mkdir()
