"""Reading files and knowing what they are about: every kind, proofs, privacy, and order by meaning."""

import json
import re
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import config
from core import filemind, filetext, filework, skillask, skillbook
from core.build.office import write_docx, write_xlsx
from core.filemind import Answer, Library, Mind, Point, _reckoned
from core.skillbook import BOOK, Ask, Hand, NotInFile, Trouble
from core.talk import Conversation, Facts

LEASE = "Mietvertrag zwischen Helga Brunner und Paolo Testa. Der Mietzins beträgt CHF 1'640.– pro Monat, Nebenkosten CHF 210.–. Kündigungsfrist: drei Monate."


# --- Every kind of file -------------------------------------------------------------------
def test_common_files_are_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")  # the writer keeps notes where it runs
    write_docx(tmp_path / "a.docx", "# Offer\n\nNew shower CHF 3,480")
    write_xlsx(tmp_path / "b.xlsx", {"2026": {"A1": "Month", "B1": "Rent", "A2": "May", "B2": 1850}})
    (tmp_path / "c.csv").write_text("city;people\nBasel;178000\nBern;134000\n", "utf-8")
    (tmp_path / "d.html").write_text("<style>x{}</style><h1>Hello</h1><p>Zürich &amp; Basel</p><script>evil()</script>", "utf-8")
    (tmp_path / "e.txt").write_bytes("Größe Wörter".encode("cp1252"))
    (tmp_path / "f.eml").write_bytes(b"From: a@b.ch\nSubject: Boat\nContent-Type: text/plain; charset=utf-8\n\nIn August")
    (tmp_path / "g.ipynb").write_text(json.dumps({"cells": [{"source": ["import x\n", "y"]}]}))
    with zipfile.ZipFile(tmp_path / "h.zip", "w") as archive:
        archive.writestr("photo.jpg", "x")
    read = {p.suffix: filetext.text_of(p) for p in tmp_path.iterdir() if p.is_file()}
    assert "New shower CHF 3,480" in read[".docx"] and "May | 1850" in read[".xlsx"] and "city, people" in read[".csv"] and "Basel | 178000" in read[".csv"]
    assert "Zürich & Basel" in read[".html"] and "evil" not in read[".html"] and read[".txt"] == "Größe Wörter"
    assert "Subject: Boat" in read[".eml"] and "In August" in read[".eml"] and "import x" in read[".ipynb"] and "photo.jpg" in read[".zip"]


def test_a_broken_file_harms_nobody(tmp_path: Path) -> None:
    (tmp_path / "bad.pdf").write_bytes(b"%PDF-1.7 broken")
    (tmp_path / "bad.docx").write_bytes(b"no zip")
    (tmp_path / "good.txt").write_text("fine")
    reader = filetext.Reader()
    try:
        assert [reader.read(tmp_path / n) for n in ("bad.pdf", "bad.docx", "good.txt")] == ["", "", "fine"]
        reader._helper.kill()  # as if a file had brought it down
        assert reader.read(tmp_path / "good.txt") == "fine"
    finally:
        reader.close()


def test_scanned_pages_are_taken_out_of_a_pdf(tmp_path: Path) -> None:
    picture = b"\xff\xd8" + b"x" * 20_000
    (tmp_path / "scan.pdf").write_bytes(b"%PDF\n1 0 obj\n<</Filter /DCTDecode>>\nstream\n" + picture + b"\nendstream\n2 0 obj\n<</Filter /FlateDecode>>\nstream\nabc\nendstream")
    assert len(filetext.scans(tmp_path / "scan.pdf")) == 1


# --- A made-up home and a model that fills in forms ---------------------------------------------
class Muse:
    def __init__(self) -> None:
        self.seen: list[str] = []
        self.answers: dict[type, Any] = {}

    def ask(self, reply: type, system: str, user: str, stop: Any = None, think: bool = False) -> Any:
        self.seen.append(user)
        given = self.answers.get(reply)
        if callable(given):
            return given(user)
        if given is not None:
            return given
        if reply is filemind.Words:
            return filemind.Words(words=["Mietvertrag", "Miete", "contract"], pictures=False)
        if reply is filemind.Fits:
            cards = re.findall(r"(?m)^(\d+)\. (.+?) \(in ", user)
            return filemind.Fits(files=[filemind.Fit(number=int(n), about=f"about {name}", fits="surely") for n, name in cards if name.startswith("scan")])
        raise AssertionError(reply)

    def look(self, reply: type, system: str, user: str, image: str, stop: Any = None) -> Any:
        return filemind.Seen(shows="a mountain", written="")


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    real = filework.off_limits
    allowed = lambda path: "" if tmp_path in Path(path).parents else real(path)  # noqa: E731  the test folder lies in AppData
    monkeypatch.setattr(filework, "off_limits", allowed)
    monkeypatch.setattr(filemind, "off_limits", allowed)
    monkeypatch.setitem(config.__dict__, "READ_FILES_OK", tmp_path / "ok.txt")
    folders = {n: tmp_path / n.capitalize() for n in ("downloads", "documents", "desktop")}
    for place in folders.values():
        place.mkdir()
    (folders["downloads"] / "scan_0012.txt").write_text(LEASE, "utf-8")
    (folders["downloads"] / "notes.txt").write_text("Call Marco about the boat", "utf-8")
    (folders["downloads"] / "my passwords.txt").write_text("Miete secret", "utf-8")
    muse, asked, answers, shown = Muse(), [], [], []  # type: ignore[var-annotated]
    mind = Mind(muse, Library(lambda: list(folders.values()), 1))  # type: ignore[arg-type]
    hand = Hand(SimpleNamespace(explorer=lambda: shown, windows=lambda: []), SimpleNamespace(), lambda q: True, lambda: folders)
    hand.mind, hand.ask = mind, lambda q: asked.append(q) or (answers.pop(0) if answers else "yes")  # type: ignore[func-returns-value]
    yield SimpleNamespace(hand=hand, mind=mind, muse=muse, asked=asked, answers=answers, shown=shown, **folders)
    mind.library.close()


def said(answer: str, *points: tuple[str, str], there: bool = True) -> Answer:
    return Answer(in_the_file=there, answer=answer, points=[Point(text=t, quote=q) for t, q in points])


# --- Privacy -------------------------------------------------------------------------------------
def test_reading_everything_needs_one_yes(home: Any) -> None:
    home.answers.append("no")
    with pytest.raises(Trouble, match="leave your files unread"):
        BOOK["find_by_meaning"].do(home.hand, Ask(text="rental contract"))
    assert len(home.mind.library) == 0 and not home.muse.seen
    assert "scan_0012.txt" in BOOK["find_by_meaning"].do(home.hand, Ask(text="rental contract")).text
    BOOK["find_by_meaning"].do(home.hand, Ask(text="rental contract"))
    assert sum("have to read the documents" in q for q in home.asked) == 2  # the no and the yes, then never again


def test_files_with_secrets_are_not_read(home: Any) -> None:
    home.mind.library.refresh()
    assert "my passwords.txt" not in {p.name for p in home.mind.library._docs}
    assert home.mind.read(home.downloads / "my passwords.txt") == ""


def test_nothing_that_was_read_is_written_down(home: Any, tmp_path: Path) -> None:
    before = {p for p in tmp_path.rglob("*")}
    home.mind.library.refresh()
    assert {p for p in tmp_path.rglob("*")} == before


def test_file_talk_never_reaches_a_web_search(tmp_path: Path) -> None:
    talk = Conversation(Facts(tmp_path / "me.txt"))
    talk.add("user", "What is my rent?", private=True)
    talk.add("assistant", "CHF 1640 to Helga Brunner", private=True)
    talk.add("user", "Nice weather")
    assert "Brunner" in talk.context() and "Brunner" not in talk.context(for_web=True) and "Nice weather" in talk.context(for_web=True)
    source = (config.ROOT / "main.py").read_text("utf-8")
    for call in ("services.wanted(", "self._gather(goal, "):
        assert "context(for_web=True)" in source[source.index(call):source.index(call) + 160], call
    # A request that was made complete can hold a name out of a file. Then the user sees it before it goes online.
    assert talk.only_in_files("Is Helga Brunner a good landlord, rent 1640?", "is she a good landlord?") == ["Helga", "Brunner", "1640"]
    assert talk.only_in_files("Is Brunner a good landlord?", "is Brunner a good landlord?") == [] and talk.only_in_files("Weather in Basel", "") == []
    for way in ("def _find_out(", "def _gather(", "def web("):  # every way to the web asks that
        assert "_may_go_online(" in source[source.index(way):source.index(way) + 900], way


# --- Finding and answering ----------------------------------------------------------------------------
def test_words_of_a_file_find_it_whatever_it_is_called(home: Any) -> None:
    library = home.mind.library
    library.refresh()
    assert [d.path.name for d in library.search(["Mietvertrag"])] == ["scan_0012.txt"]
    assert [d.path.name for d in library.search(["Kundigungsfristen"])] == ["scan_0012.txt"]  # without the dots, and another ending
    (home.downloads / "notes.txt").write_text("Now about the Mietvertrag as well, and longer", "utf-8")
    library.refresh()
    assert len(library.search(["Mietvertrag"])) == 2
    (home.downloads / "notes.txt").unlink()
    library.refresh()
    assert len(library.search(["Mietvertrag"])) == 1


def test_an_answer_needs_its_proof(home: Any) -> None:
    file = [home.downloads / "scan_0012.txt"]
    home.muse.answers[Answer] = said("The rent is CHF 1640. The landlord is 77 years old.", ("The rent is CHF 1640.", "Der Mietzins beträgt CHF 1'640"), ("Pets cost 50 francs.", "Haustiere 50"))
    told = home.mind.answer("How much?", file, lambda: False)
    assert told.points == [("The rent is CHF 1640.", "Der Mietzins beträgt CHF 1'640")]  # the invented point is gone
    assert told.said.startswith("The rent is CHF 1640.") and "check it" in told.said  # 77 stands nowhere
    home.muse.answers[Answer] = said("It costs 99 francs.")
    assert not home.mind.answer("How much?", file, lambda: False).found


def test_sums_of_proven_numbers_are_fair() -> None:
    proofs = [("", "CHF 1'640.– pro Monat"), ("", "CHF 210.–")]
    assert _reckoned("Together CHF 1,850 per month", proofs) and not _reckoned("Together CHF 1,900", proofs) and not _reckoned("1,850", [])


def test_questions_go_on_about_the_same_file(home: Any) -> None:
    home.muse.answers[Answer] = said("Three months.", ("Three months", "Kündigungsfrist: drei Monate"))
    told = BOOK["ask_file"].do(home.hand, Ask(text="How much notice in my contract?", place="rental contract"))
    assert told.text == "Three months. That is from scan_0012.txt." and home.hand.reading[0].name == "scan_0012.txt"
    assert BOOK["ask_file"].do(home.hand, Ask(text="And a cat?")).text == "Three months."  # no search, the same file
    home.muse.answers[Answer] = said("", there=False)
    with pytest.raises(NotInFile):
        BOOK["ask_file"].do(home.hand, Ask(text="And the garden?"))


def test_the_selected_file_is_this_one(home: Any) -> None:
    home.shown.append((home.downloads, [home.downloads / "notes.txt"]))
    home.muse.answers[Answer] = said("A note to call Marco.", ("Call Marco", "Call Marco about the boat"))
    assert BOOK["summarize_file"].do(home.hand, Ask()).text == "A note to call Marco." and not home.asked


# --- Doing something with files by meaning -------------------------------------------------------------
def test_a_file_is_copied_by_what_it_is_after_a_yes(home: Any) -> None:
    home.answers += ["yes", "no"]
    with pytest.raises(Trouble, match="a little more"):
        BOOK["copy_files"].do(home.hand, Ask(text="my rental contract", to="desktop"))
    assert not list(home.desktop.iterdir())
    assert BOOK["copy_files"].do(home.hand, Ask(text="my rental contract", to="desktop")).text == "scan_0012.txt copied to Desktop"
    assert "You mean scan_0012.txt" in home.asked[-1]


def test_all_of_a_kind_are_shown_before_they_move(home: Any) -> None:
    assert BOOK["move_files"].do(home.hand, Ask(text="all contracts", place="downloads", to="documents")).text == "scan_0012.txt moved to Documents"
    assert "Only one fits: scan_0012.txt" in home.asked[-1]


def test_sorting_by_topic_and_back(home: Any) -> None:
    home.muse.answers[filemind.Topics] = filemind.Topics(folders=["Flat", "Private"], where=[2, 2, 1])
    before = sorted(p.name for p in home.downloads.iterdir())
    home.answers.append("no")
    assert BOOK["tidy_folder"].do(home.hand, Ask(place="downloads")).text == "I leave everything where it is"
    assert sorted(p.name for p in home.downloads.iterdir()) == before
    assert BOOK["tidy_folder"].do(home.hand, Ask(place="downloads")).text == "3 files are in 2 folders"
    assert (home.downloads / "Flat" / "scan_0012.txt").exists()
    BOOK["put_it_back"].do(home.hand, Ask())
    assert sorted(p.name for p in home.downloads.iterdir()) == before


def test_names_are_made_only_of_what_is_written(home: Any) -> None:
    home.muse.answers[filemind.Names] = filemind.Names(names=["Boat trip 2031", "Mietvertrag Brunner"])
    names = home.mind.names([home.downloads / "notes.txt", home.downloads / "scan_0012.txt"], lambda: False)
    assert {p.name: n for p, n in names.items()} == {"scan_0012.txt": "Mietvertrag Brunner"}  # 2031 stands nowhere


# --- Understanding the request -----------------------------------------------------------------------------
def step(**change: Any) -> dict[str, Any]:
    return {"skill": "ask_file", "programs": [], "where": "", "screen": "", "number": -1, "text": "", "folder": "", "place": "", "to": ""} | change


def understood(goal: str, read: str = "", **change: Any) -> Any:
    model = SimpleNamespace(ask=lambda *a: skillask.Plan(steps=[skillask.Step(**step(**change))], whole_request=True))
    return skillask.steps_for(model, goal, lambda: False, read)  # type: ignore[arg-type]


def test_the_file_that_is_talked_about_needs_no_name() -> None:
    assert understood("And am I allowed to have a cat?", "scan_0012.pdf", text="cat", place="scan_0012.pdf")[0][1].place == ""
    found = understood("And am I allowed to have a cat?", "scan_0012.pdf", text="cat")
    assert found[0][1].text == "And am I allowed to have a cat?"  # the user's own words
    assert understood("What does my insurance cover?", text="x", place="scan_0012.pdf") is None  # nobody said that


def test_a_question_about_two_files_just_read() -> None:
    found = understood("Which of them is cheaper?", "a.docx, b.docx", skill="compare_files", text="a.docx", to="b.docx")
    assert [(n, a.place, a.text) for n, a in found] == [("ask_file", "", "Which of them is cheaper?")]


def test_order_by_date_is_no_order_by_meaning() -> None:
    assert understood("Sort my downloads by date", skill="tidy_folder", place="downloads") is None
    assert understood("Sort my downloads by topic", skill="tidy_folder", place="downloads") is not None


@pytest.mark.parametrize("text,yes", [("all pdf files", False), ("these pictures", False), ("all invoices", True), ("my rental contract", True), ("the last download", False)])
def test_words_that_say_what_a_file_is_about(text: str, yes: bool) -> None:
    assert skillbook._describes(text) is yes
