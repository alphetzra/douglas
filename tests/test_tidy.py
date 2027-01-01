"""Putting a whole folder in order: every file gets a place, nothing is lost, and all of it can be taken back."""

import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from core import consent, tidy
from core.board import Tree
from core.skillbook import BOOK, Ask, Hand, Trouble
from core.tidy import Changes, Folder, Spot, Spots, Step, Structure


class Muse:
    """Sorts by the first word of a name; ``forgets`` leaves those files out the first time."""

    def __init__(self, folders: dict[str, str]) -> None:
        self.folders, self.forgets, self.asked = folders, set[str](), list[str]()
        self.changes = Changes(another_order=True, steps=[])

    def ask(self, form: type, system: str, user: str, stop: Any = None, think: bool = False) -> Any:
        self.asked.append(user)
        if form is Changes:
            return self.changes
        if form is Structure:
            return Structure(folders=[Folder(path=path, holds=word) for word, path in self.folders.items()])
        shown, cards = user.split("\n\nFILES:\n")
        numbers = {m[2]: int(m[1]) for m in re.finditer(r"(?m)^(\d+)\. .*: (\w+)$", shown)}
        spots = []
        for number, name in re.findall(r"(?m)^(\d+)\. ([^\s(]+)", cards):
            if name in self.forgets:
                self.forgets.discard(name)
                continue
            spots.append(Spot(file=int(number), folder=numbers.get(name.split("_")[0], 0)))
        return Spots(files=spots)


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    place = tmp_path / "Downloads"
    place.mkdir()
    monkeypatch.setattr(tidy.filework, "off_limits", lambda path: "")
    for i in range(130):
        (place / f"{('law', 'bill', 'song')[i % 3]}_{i}.txt").write_text(f"text {i}")
    muse = Muse({"law": "Study/Law", "bill": "Money", "song": "Music"})
    hand = Hand(SimpleNamespace(explorer=lambda: [], windows=lambda: []), SimpleNamespace(), lambda q: True, lambda: {"downloads": place})
    hand.mind = SimpleNamespace(in_order=lambda folder, files, stop, say, wish, know_how, before: tidy.plan(
        muse, folder, files, lambda p: p.read_text(), lambda p: "", stop, say, wish, know_how, before), changes=lambda made, wish, stop: tidy.changed(muse, made, wish, stop))  # type: ignore[arg-type]
    hand.judge = lambda q, a, p: consent.plain(a) or consent.Meaning(means="question", wish="", reply="There are 43.") if a.endswith("?") else consent.plain(a) or consent.Meaning(
        means="change" if "Guitar" in a else "yes" if "ok" in a or "move them" in a else "unclear", wish=a if "Guitar" in a else "", reply="")
    boards = list[Any]()
    hand.show = lambda board: (boards.append(board), True)[1]
    answers, asked = ["yes"], list[str]()
    hand.ask = lambda q: (asked.append(q), answers.pop(0) if answers else "")[1]
    return SimpleNamespace(place=place, muse=muse, hand=hand, answers=answers, asked=asked, boards=boards, do=lambda text="": BOOK["tidy_folder"].do(hand, Ask(place="downloads", text=text)))


def _all(place: Path) -> list[str]:
    return sorted(str(p.relative_to(place)) for p in place.rglob("*"))


def test_every_file_of_a_large_folder_gets_a_place_and_back(home: Any) -> None:
    before = _all(home.place)
    home.muse.forgets = {"law_0.txt", "song_2.txt"}
    told = home.do()
    assert told.text == "130 files are in order now, in 3 main folders" and ("Study", "44 files: Law 44") in told.rows
    assert not [p for p in home.place.iterdir() if p.is_file()] and len(list((home.place / "Study" / "Law").iterdir())) == 44
    BOOK["put_it_back"].do(home.hand, Ask())
    assert _all(home.place) == before


@pytest.mark.parametrize("answer", ["no", "No, thanks.", "stop"])
def test_without_a_yes_nothing_moves(home: Any, answer: str) -> None:
    home.answers[:] = [answer]
    before = _all(home.place)
    assert home.do().text == "Okay, I leave everything where it is" and _all(home.place) == before


def test_no_answer_keeps_the_plan_for_later(home: Any) -> None:
    home.answers[:] = [""]
    assert "nothing was moved" in home.do().text and [p for p in home.place.iterdir() if p.is_file()]
    thought = len(home.muse.asked)
    home.answers[:] = ["that's okay"]
    assert home.do().text.startswith("130 files are in order now") and len(home.muse.asked) == thought  # nothing had to be thought again


def test_a_question_or_a_noise_is_no_answer(home: Any) -> None:
    home.answers[:] = ["How many songs are there?", "hrmpf", "that is ok with me"]
    assert home.do().text.startswith("130 files are in order now")
    assert home.asked[1].startswith("There are 43. Shall I move") and "did not understand" in home.asked[2]


def test_a_small_change_needs_no_new_plan(home: Any) -> None:
    home.muse.changes = Changes(another_order=False, steps=[Step(folder="Music", files=[], into="Study/Guitar"), Step(folder="Study", files=[], into="School")])
    home.answers[:] = ["Put the songs with Study as Guitar and call it School", "yes"]
    home.do()
    assert sum("FILES IN" in q for q in home.muse.asked) == 1
    assert {p.name for p in home.place.iterdir()} == {"School", "Money", "Study"} and len(list((home.place / "Study" / "Guitar").iterdir())) == 43


def test_the_plan_in_the_window_can_be_changed_with_the_mouse(home: Any) -> None:
    def answer(question: str) -> str:
        tree = home.boards[-1].parts[0]
        assert isinstance(tree, Tree) and tree.edit is not None and {b.path: len(b.items) for b in tree.branches} == {"Study": 0, "Study/Law": 44, "Money": 43, "Music": 43}
        assert all(b.new for b in tree.branches)
        for step in (("move", "law_0.txt", "Study/Law", "Money"), ("move", "law_3.txt", "Study/Law", ""), ("rename", "Music", "Songs", ""), ("nest", "Songs", "Study", "")):
            assert isinstance(tree.edit(*step), Tree)
        assert isinstance(tree.edit("nest", "Study", "Study/Law", ""), str) and isinstance(tree.edit("rename", "Money", "???", ""), str)
        return "yes"
    home.hand.ask = answer
    home.do()
    assert (home.place / "Money" / "law_0.txt").exists() and (home.place / "law_3.txt").exists() and (home.place / "Study" / "Songs" / "song_2.txt").exists()
    last = home.boards[-1]
    assert last.title == "Downloads is in order" and last.parts[0].edit is None and last.actions == [("Put everything back", "put it back")]


@pytest.mark.parametrize("answer", ["Yes, but put the songs into a folder called Guitar", "No, put the songs with Guitar", "Call the music folder Guitar"])
def test_the_plan_is_changed_by_talking(home: Any, answer: str) -> None:
    home.answers[:] = [answer, "yes please, move them"]
    home.do()
    again = [q for q in home.muse.asked if "YOUR PLAN SO FAR" in q]
    assert len(home.asked) == 2 and len(again) == 1 and "Guitar" in again[0] and "Study/Law: 44 files" in again[0]


def test_nothing_is_written_over_and_unfinished_or_open_files_stay(home: Any) -> None:
    (home.place / "Money").mkdir()
    (home.place / "Money" / "bill_1.txt").write_text("another one")
    (home.place / "film.mkv.crdownload").write_text("half")
    with (home.place / "law_3.txt").open("rb"):
        told = home.do()
    assert (home.place / "Money" / "bill_1.txt").read_text() == "another one" and (home.place / "Money" / "bill_1 (2).txt").read_text() == "text 1"
    assert (home.place / "film.mkv.crdownload").exists() and (home.place / "law_3.txt").exists()
    assert "1 stayed where they are" in told.text and "1 still loading" in told.text


def test_what_fits_nowhere_stays(home: Any) -> None:
    (home.place / "odd_1.txt").write_text("?")
    assert "130 files" in home.do().text and (home.place / "odd_1.txt").exists()


def test_folders_of_projects_are_left_alone(home: Any) -> None:
    for name, inside in (("game", "main.py"), ("tool", "core.dll"), ("Letters", "a.txt")):
        (home.place / name).mkdir()
        (home.place / name / inside).write_text("x")
    assert list(tidy.there_already(home.place)) == ["Letters"]


def test_names_are_fair_and_folders_that_exist_are_used() -> None:
    fair = tidy._fair([Folder(path=p, holds="x") for p in ("study\\law", "Study/Law", "..\\..\\Windows", "a/b/c/d/e", "Bills: 2026?", "C:/Users")], ["Study"])
    assert [f.path for f in fair] == ["Study/law", "Windows", "a/b/c", "Bills 2026", "C/Users"]


def test_a_subfolder_for_one_file_is_a_detour() -> None:
    a, b, c, d = (Path(x) for x in "abcd")
    assert tidy._no_detours({a: "X/One", b: "X/Two", c: "X/Two", d: "Old/Mine"}, ["Old/Mine"]) == {a: "X", b: "X/Two", c: "X/Two", d: "Old/Mine"}


def test_thousands_of_files_fit_into_one_look(tmp_path: Path) -> None:
    files = []
    for i in range(3000):
        files.append(tmp_path / (f"scan_{i}.pdf" if i % 2 else f"{chr(97 + i % 26)}{chr(97 + i // 26 % 26)}{chr(97 + i // 676)} letter.txt"))
        files[-1].touch()
    shown = tidy.listed(files, lambda p: "words " * 200)
    assert len(shown) < 1.4 * tidy._ROOM and "and 1499 more like it" in shown


def test_stopped_or_nothing_understood_moves_nothing(home: Any) -> None:
    before = _all(home.place)
    home.hand.stop = lambda: True
    with pytest.raises(Trouble, match="nothing was moved"):
        home.do()
    assert _all(home.place) == before
