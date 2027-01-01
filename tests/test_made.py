"""Douglas knows what it has made, also after a restart, and changes it without touching what was not meant."""

import zipfile
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import config
from core import design, doer, filework, readback, rework
from core.away import next_program, note_try
from core.build import office
from core.build.engine import patched
from core.doer import Aim, Doer, MadeUp, Material, Move, Tools, Verdict
from core.filetext import text_of
from core.learner import KnowledgeStore
from core.made import MadeBook
from core.understand import Understood
from tests.test_best_way import made_of


@pytest.fixture(autouse=True)
def own_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "WORKSPACE_DIR", tmp_path / "ws")
    monkeypatch.setattr(filework, "off_limits", lambda path: "")


@pytest.fixture
def home(tmp_path: Path) -> Path:
    folder = tmp_path / "Douglas" / "Dinner Bill Splitter"
    folder.mkdir(parents=True)
    (folder / "Dinner Bill Splitter.py").write_text("import tkinter as tk\nprint('hello')\n", "utf-8")
    (folder / "Start Dinner Bill Splitter.cmd").write_text("x")
    look = design.read_style("page { font-family: Georgia } title { color: #7a1f1f; font-size: 30pt } side { sections: Wines; background: #7a1f1f }")
    assert look is not None
    design.to_word("# Menu\n\nFor **eight** guests\n\n## Dolci\n\n- Tiramisù\n\n## Wines\n\n| Wine | CHF |\n| Barolo | 40 |", look, tmp_path / "Douglas" / "Italian Menu.docx")
    (tmp_path / "Desktop").mkdir()
    return tmp_path


def book(home: Path) -> MadeBook:
    return MadeBook(lambda: [home / "Douglas", home / "Apex"], home / "m.db")


# --- Knowing it -------------------------------------------------------------------------------------
def test_everything_in_its_folder_counts_also_after_a_restart(home: Path) -> None:
    (home / "Desktop" / "Letter.docx").write_text("x")
    book(home).note(home / "Desktop" / "Letter.docx", "a letter to the landlord")
    book(home).note(home / "Douglas" / "Dinner Bill Splitter", "split a bill")
    made = book(home)  # as after a restart
    assert {(t.name, t.kind) for t in made.all()} == {("Dinner Bill Splitter", "program"), ("Italian Menu", "Word file"), ("Letter", "Word file")}
    for words, name in (("the bill splitter", "Dinner Bill Splitter"), ("my Italian menu.docx", "Italian Menu"), ("dinner bill splitter program", "Dinner Bill Splitter"), ("tax table", "")):
        thing = made.find(words)
        assert (thing.name if thing else "") == name
    assert "split a bill" in made.listed("the splitter").split("\n")[0]
    made.note(home / "Douglas" / "Dinner Bill Splitter", "add a reset button")
    assert "split a bill; then: add a reset button" in made.listed()
    (home / "Desktop" / "Letter.docx").unlink()
    assert made.find("letter") is None


def test_earlier_versions_come_back_days_later(home: Path) -> None:
    path = home / "Douglas" / "Dinner Bill Splitter" / "Dinner Bill Splitter.py"
    first = path.read_text()
    assert not book(home).bring_back(path)
    for n in range(7):
        book(home).keep_before(path)
        path.write_text(f"version {n}")
    made = book(home)  # as after a restart
    assert made.bring_back(path) and path.read_text() == "version 5" and made.bring_back(path) and path.read_text() == "version 6" and first
    assert len(list((home / "versions").rglob("*.py"))) == 5


# --- Programs ---------------------------------------------------------------------------------------
def test_only_the_named_places_of_a_program_change() -> None:
    source = "class A:\n    def go(self):\n        x = 1\n        return x\n\n    def stop(self):\n        return 0"
    answer = "I add it.\n<<<<\n        x = 1\n====\n        x = 2\n        y = 3\n>>>>\n<<<<\ndef stop(self):\n    return 0\n====\ndef stop(self):\n    return 9\n>>>>"
    assert patched(source, answer) == "class A:\n    def go(self):\n        x = 2\n        y = 3\n        return x\n\n    def stop(self):\n        return 9"
    assert patched(source, "<<<<\nnot there\n====\nx\n>>>>") is None and patched("a\na", "<<<<\na\n====\nb\n>>>>") is None and patched(source, "no places") is None


# --- Tables -----------------------------------------------------------------------------------------
PAGES = [rework.Page("Entries", "Costs", "", ["Date", "Kind", "Amount"], [["2027-01-02", "Food", 80], ["2027-01-05", "Rent", 1200], ["2027-01-09", "Food", "=C2*2"]], ["Amount"]),
         rework.Page("Summary", "", "", ["Kind", "Spent"], [["Food", "=SUMIFS(Entries!C:C,Entries!B:B,A{r})"], ["Rent", "=SUMIFS(Entries!C:C,Entries!B:B,A{r})"]], [])]


def test_rows_and_formulas_follow_and_nothing_else_moves() -> None:
    new = rework.changed(PAGES, "SHEET Entries\n2+: 2027-01-03 | Books | 20\n3: -\nCOLUMN VAT: =C{r}*0.081\nTOTALS: Amount | VAT\nSHEET Summary\n+: Books | =SUMIFS(Entries!C:C,Entries!B:B,A{r})")
    assert [row[:3] for row in new[0].rows] == [["2027-01-02", "Food", 80], ["2027-01-03", "Books", 20], ["2027-01-09", "Food", "=C2*2"]] and new[0].columns[-1] == "VAT" and new[0].totals == ["Amount", "VAT"]
    assert new[1].rows[-1][0] == "Books" and len(PAGES[0].rows) == 3 and PAGES[0].columns == ["Date", "Kind", "Amount"]
    gone = rework.changed(PAGES, "SHEET Entries\nCOLUMN Date: -")
    assert gone[1].rows[0][1] == "=SUMIFS(Entries!B:B,Entries!A:A,A{r})" and gone[0].rows[2][1] == "=B2*2"
    assert rework.changed(PAGES, "SHEET Entries\n2: -")[0].rows[1][2] == "=C2*2"  # its row is gone, so the nearest one


@pytest.mark.parametrize(("answer", "why"), [("SHEET Entries\n9: -", "no row 9"), ("SHEET Nothing\n2: -", "no sheet"), ("SHEET Entries\nCOLUMN Amount: -", "still needs"), ("Sure!", "no line"), ("SHEET Entries\n2: 1 | 2 | 3 | 4", "4 values"),
                                             ("SHEET Entries\n+: Total | | =SUM(C2:C4)", "counted twice")])
def test_wrong_changes_are_explained(answer: str, why: str) -> None:
    with pytest.raises(rework.CannotChange, match=why):
        rework.changed(PAGES, answer)


def workbook(path: Path) -> None:
    rows = [["Lamp", 40, "=50-B{r}", "open"], ["Desk", 210, "=50-B{r}", "done"], ["Bed", 300, "=B3-B2", "open"]]
    shown = [["Lamp", 40, 10, "open"], ["Desk", 210, -160, "done"], ["Bed", 300, 170, "open"]]
    made = made_of(marks=[design.Mark(column="State", word="done", tone="good")])
    design.to_excel(path, [(design.Sheet("My list", ["Item", "Price", "Left", "State"], rows, shown, ["Price"]), made)])


def test_a_workbook_is_read_back_with_formulas_and_look(tmp_path: Path) -> None:
    workbook(tmp_path / "a.xlsx")
    pages = rework.read_pages(tmp_path / "a.xlsx")
    assert pages[0].title == "Shopping" and pages[0].rows == [["Lamp", 40, "=50-B{r}", "open"], ["Desk", 210, "=50-B{r}", "done"], ["Bed", 300, "=B3-B2", "open"]] and pages[0].totals == ["Price"]
    found = readback.book_design(tmp_path / "a.xlsx", pages)
    assert found is not None and "#1f4e79" in found.style and found.plans[0]["chart"]["labels"] == "Item" and found.plans[0]["columns"][1]["number"] == '#,##0.00"CHF"' and found.plans[0]["columns"][3]["choices"] == ["open", "done"]


def test_formulas_that_excel_shares_are_understood() -> None:
    assert office._carried("B2*$C$1+SUM(D2:D3)", 2, 1) == "C4*$C$1+SUM(E4:E5)" and office._carried('"A1"&A1', 1, 0) == '"A1"&A2'


# --- Documents ---------------------------------------------------------------------------------------
def test_a_document_carries_its_design_and_knows_if_it_was_changed(home: Path) -> None:
    path = home / "Douglas" / "Italian Menu.docx"
    kept = design.kept_design(path)
    assert kept is not None and kept.fresh and kept.text.startswith("# Menu") and "Georgia" in kept.style
    assert [b.kind for b in design.blocks(readback.marked_text(path))] == [b.kind for b in design.blocks(kept.text)] and "**eight**" in readback.marked_text(path)
    with zipfile.ZipFile(path) as archive:
        files = {n: archive.read(n) for n in archive.namelist()}
    with zipfile.ZipFile(path, "w") as archive:  # somebody has worked on it in Word
        [archive.writestr(n, c.replace(b"Tiramis", b"Budino") if n == "word/document.xml" else c) for n, c in files.items()]
    kept = design.kept_design(path)
    assert kept is not None and not kept.fresh and "Budino" in readback.marked_text(path)
    assert design.kept_design(home / "Desktop") is None
    assert "sections: Vini" in design.followed("side { sections: Wines }", "# A\n## Wines\nx", "# A\n## Vini\nx")


@pytest.mark.skipif(not config.IS_WINDOWS, reason="the reader of Windows")
def test_reading_a_pdf_never_locks_it(tmp_path: Path) -> None:
    from core import filetext
    path = tmp_path / "a.pdf"
    assert design.to_pdf(design.to_page("# Hello\n\nWorld", design.quiet()), path)
    design.keep_design(path, "# Hello\n\nWorld", design.quiet().source)
    assert "World" in filetext._windows_text(path)
    path.replace(tmp_path / "b.pdf")  # a locked file could not be moved
    kept = design.kept_design(tmp_path / "b.pdf")
    assert kept is not None and kept.fresh and kept.text.startswith("# Hello")


# --- All of it together -------------------------------------------------------------------------------
class Muse:
    def __init__(self, texts: list[str], aim: Aim) -> None:
        self.texts, self.aim, self.moves, self.seen = texts, aim, [], []  # type: ignore[var-annotated]

    def ask(self, form: type, system: str, user: str, stop: Callable[[], bool], think: bool = False) -> Any:
        if form is Aim:
            return self.aim
        if form is MadeUp:
            return MadeUp(language="English", unsaid=[])
        if form is Verdict:
            return Verdict(good=True, missing="")
        self.seen.append(user)
        return self.moves.pop(0) if self.moves else Move(why="", tool="done", target="", place="", name="", kind="", use=[], details="")

    def compose(self, system: str, user: str, stop: Callable[[], bool], images: Any = ()) -> str:
        return self.texts.pop(0) if self.texts else ""


def changing(home: Path, goal: str, target: str, muse: Muse) -> Any:
    muse.moves = [Move(why="", tool="change", target=target, place="", name="", kind="", use=[], details=goal)]
    out = SimpleNamespace(back=[], programs=[])

    def read(name: str) -> Material:
        return Material(Path(name).name, text_of(Path(name)), Path(name), True)
    nothing = [lambda *a: ""] * 5
    tools = Tools(read, *nothing, *nothing[:3], *nothing[:3], lambda place: home / "Desktop", lambda name, back: out.back.append(back), lambda path: None, made=book(home),  # type: ignore[arg-type]
                  change_program=lambda path, what: (out.programs.append((path, what)), "changed and tested")[1])
    out.done = Doer(muse, tools, lambda: False, lambda text: None).do(goal, "", meant=Understood(goal, "", "make", said=goal, language="English"))  # type: ignore[arg-type]
    return out


def test_a_program_from_before_is_found_and_changed(home: Path) -> None:
    muse = Muse([], Aim(words=True, look="stays"))
    out = changing(home, "add a reset button to the bill splitter", "bill splitter", muse)
    assert out.programs[0][0].name == "Dinner Bill Splitter.py" and "reset button" in out.programs[0][1] and out.done.sure and out.done.said == "Dinner Bill Splitter is changed."
    assert "MADE BY YOU" in muse.seen[0] and "Dinner Bill Splitter (program" in muse.seen[0]


def test_a_document_keeps_its_look_and_can_be_brought_back(home: Path) -> None:
    path = home / "Douglas" / "Italian Menu.docx"
    before = path.read_bytes()
    out = changing(home, "replace the tiramisu with panna cotta in the menu", "Italian Menu", Muse(["# Menu\n\nFor **eight** guests\n\n## Dolci\n\n- Panna cotta\n\n## Wines\n\n| Wine | CHF |\n| Barolo | 40 |"], Aim(words=True, look="stays")))
    kept = design.kept_design(path)
    assert "Panna cotta" in text_of(path) and kept is not None and "Georgia" in kept.style and len(list(path.parent.glob("*.docx"))) == 1
    out.back[0]()
    assert path.read_bytes() == before


def test_only_the_look_changes_if_only_that_is_wanted(home: Path) -> None:
    path = home / "Douglas" / "Italian Menu.docx"
    changing(home, "make the menu blue", "menu", Muse(["title { color: #0f3d6e; font-size: 30pt }"], Aim(words=False, look="adjusted")))
    kept = design.kept_design(path)
    assert kept is not None and "#0f3d6e" in kept.style and "Georgia" in kept.style and "Tiramisù" in kept.text and "Tiramisù" in text_of(path)


def test_a_table_gets_a_column_and_keeps_everything_else(home: Path) -> None:
    path = home / "Douglas" / "Shopping.xlsx"
    workbook(path)
    changing(home, "add a column tax of 8.1 percent to the shopping table", "Shopping", Muse(["SHEET My list\nCOLUMN Tax: =B{r}*0.081"], Aim(words=True, look="stays")))
    pages, kept = rework.read_pages(path), design.kept_design(path)
    assert pages[0].columns == ["Item", "Price", "Left", "State", "Tax"] and pages[0].rows[1] == ["Desk", 210, "=50-B{r}", "done", "=B{r}*0.081"] and kept is not None and "#1f4e79" in kept.style
    assert office.read_xlsx(path)["My list"]["E6"] == pytest.approx(17.01) and doer.Aim


# --- Learning by itself --------------------------------------------------------------------------------
def test_it_never_studies_the_same_program_again_and_again(tmp_path: Path) -> None:
    import sqlite3
    store = KnowledgeStore(tmp_path / "m.db")
    with sqlite3.connect(tmp_path / "m.db") as db:
        db.execute("CREATE TABLE episodes (app_name TEXT)")
        db.executemany("INSERT INTO episodes VALUES (?)", [("chrome",)] * 5 + [("mspaint",)])
    path, day = tmp_path / "m.db", 86_400.0
    assert next_program(path, 0) == "Google Chrome"
    note_try("Google Chrome", path, 0)  # begun, and then the user came back
    assert next_program(path, 600) is None and next_program(path, day) == "Google Chrome"
    note_try("Google Chrome", path, day)
    assert next_program(path, 2 * day) == "Paint"  # twice is enough
    assert not store.no_manual("Google Chrome") and store.no_manual("Google Chrome", found_none=True) and store.no_manual("Google Chrome")
    store.look_again("Google Chrome")  # the user said: learn Google Chrome
    assert not store.no_manual("Google Chrome")
