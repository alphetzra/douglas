"""Working with real files: checked, never overwriting, undoable, and only where Douglas may be."""

import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import config
from core import filework, skillask
from core.filework import FileTrouble
from core.skillbook import BOOK, Ask, Hand, Trouble

pytestmark = pytest.mark.skipif(not config.IS_WINDOWS, reason="Windows' own file function")


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """A made-up home. The folder for tests lies in AppData, which is off limits, so it is allowed here only."""
    real = filework.off_limits
    monkeypatch.setattr(filework, "off_limits", lambda path: "" if tmp_path in Path(path).parents else real(path))
    folders = {name: tmp_path / name.capitalize() for name in ("downloads", "documents", "desktop")}
    for place in folders.values():
        place.mkdir()
    for name in ("a.pdf", "b.pdf", "cat.jpg"):
        (folders["downloads"] / name).write_bytes(name.encode() * 100)
    shown: list[Any] = []
    asked: list[str] = []
    answers: list[bool] = []
    hand = Hand(SimpleNamespace(explorer=lambda: shown, windows=lambda: []), SimpleNamespace(), lambda q: asked.append(q) or answers.pop(0), lambda: folders)
    return SimpleNamespace(hand=hand, shown=shown, asked=asked, answers=answers, **folders)


def do(home: Any, name: str, **ask: Any) -> str:
    return BOOK[name].do(home.hand, Ask(**ask)).text


def names(place: Path) -> list[str]:
    return sorted(p.name for p in place.iterdir())


def test_a_new_folder_and_files_into_it_and_all_back(home: Any) -> None:
    assert do(home, "new_folder", text="Holiday", place="my desktop") == "Holiday is in Desktop"
    assert do(home, "move_files", text="all pdf files", place="downloads", to="the Holiday folder") == "2 files moved to Holiday"
    assert names(home.desktop / "Holiday") == ["a.pdf", "b.pdf"] and names(home.downloads) == ["cat.jpg"]
    do(home, "put_it_back")
    assert names(home.downloads) == ["a.pdf", "b.pdf", "cat.jpg"]
    do(home, "put_it_back")
    assert names(home.desktop) == []


def test_nothing_is_ever_overwritten(home: Any) -> None:
    (home.documents / "a.pdf").write_text("mine")
    assert "got a number" in do(home, "copy_files", text="a.pdf", place="downloads", to="documents")
    assert (home.documents / "a.pdf").read_text() == "mine" and names(home.documents) == ["a (2).pdf", "a.pdf"]
    with pytest.raises(Trouble, match="already something called"):
        do(home, "rename_file", text="a.pdf", place="downloads", to="b")
    with pytest.raises(Trouble, match="already something called"):
        do(home, "new_folder", text="Downloads", place=str("documents")) if (home.documents / "Downloads").mkdir() is None else None


def test_these_are_the_selected_ones(home: Any) -> None:
    with pytest.raises(Trouble, match="Select the files"):
        do(home, "copy_files", text="these", to="desktop")
    home.shown.append((home.downloads, [home.downloads / "cat.jpg"]))
    assert do(home, "copy_files", text="these files", to="desktop") == "cat.jpg copied to Desktop"
    assert do(home, "new_folder", text="Animals", place="here") == "Animals is in Downloads"


def test_if_it_is_not_clear_it_asks(home: Any) -> None:
    (home.documents / "Invoice March.docx").write_text("1")
    (home.documents / "Invoice April.docx").write_text("2")
    with pytest.raises(Trouble, match="Tell me which one"):
        do(home, "delete_files", text="the invoice", place="documents")
    with pytest.raises(Trouble, match="From which folder"):
        do(home, "delete_files", text="everything")
    with pytest.raises(Trouble, match="do not find contract"):
        do(home, "copy_files", text="contract", to="desktop")
    with pytest.raises(Trouble, match="folder called nowhere"):
        do(home, "copy_files", text="a.pdf", to="nowhere")


def test_deleting_asks_and_no_means_no(home: Any) -> None:
    home.answers.append(False)
    assert do(home, "delete_files", text="all pdf files", place="downloads") == "I leave them"
    assert len(names(home.downloads)) == 3 and "2 files from Downloads" in home.asked[0] and "a.pdf, b.pdf" in home.asked[0]


def test_after_copying_them_is_not_clear(home: Any) -> None:
    do(home, "copy_files", text="a.pdf", place="downloads", to="desktop")
    with pytest.raises(Trouble, match="originals or the copies"):
        do(home, "delete_files", text="it")


def test_after_a_failure_the_files_are_left_alone(home: Any) -> None:
    home.answers.append(True)
    told, problem = skillask.do_all(home.hand, [("copy_files", Ask(text="all pdf files", place="downloads", to="usb nowhere folder")), ("delete_files", Ask(text="all pdf files", place="downloads"))])
    assert "did not go on" in problem and len(names(home.downloads)) == 3 and not home.asked


@pytest.mark.parametrize("path,word", [(r"C:\Windows\notes.txt", "Windows"), (r"C:\Program Files\x", "Windows"), (r"C:\\", "drive"), (r"C:\Users\Public\x", "somebody else")])
def test_places_that_are_off_limits(path: str, word: str) -> None:
    assert word in filework.off_limits(Path(path))


def test_settings_of_programs_are_off_limits() -> None:
    for place in (".ssh/id", "AppData/Local/x", "Documents/../.ssh/id"):
        assert "settings" in filework.off_limits(Path.home() / place)
    assert filework.off_limits(Path.home() / "Documents" / "x") == ""


@pytest.mark.parametrize("name", ["con", "..", "", "nul.txt", "   "])
def test_names_windows_does_not_allow(name: str) -> None:
    with pytest.raises(FileTrouble):
        filework.good_name(name)


def test_zip_there_and_back(home: Any) -> None:
    (home.desktop / "Holiday").mkdir()
    (home.desktop / "Holiday" / "x.txt").write_text("hello")
    assert "Holiday.zip is in Desktop" in do(home, "zip_files", text="Holiday", place="desktop")
    assert do(home, "folder_size", text="Holiday", place="desktop").startswith("Holiday has")  # the folder, not the zip
    assert do(home, "unzip", text="Holiday.zip", place="desktop") == "Unpacked into the folder Holiday (2) in Desktop"
    assert (home.desktop / "Holiday (2)" / "Holiday" / "x.txt").read_text() == "hello"


def test_a_malicious_zip_cannot_leave_its_folder(home: Any) -> None:
    bad = home.downloads / "bad.zip"
    with zipfile.ZipFile(bad, "w") as archive:
        archive.writestr("../../evil.txt", "x")
    with pytest.raises(FileTrouble, match="somewhere else"):
        filework.unpack(bad, lambda: False)
    assert not (home.downloads.parent / "evil.txt").exists()


def step(**change: Any) -> skillask.Step:
    return skillask.Step(**({"skill": "copy_files", "programs": [], "where": "", "screen": "", "number": -1, "text": "", "folder": "", "place": "", "to": ""} | change))


def test_folders_and_names_must_have_been_said() -> None:
    goal = "Copy the pdf files from downloads to Holiday"
    assert skillask.doubt(step(text="pdf files", place="downloads", to="Holiday"), goal) == ""
    assert "Documents".lower() in skillask.doubt(step(text="pdf files", place="downloads", to="documents"), goal)
    assert "where to" in skillask.doubt(step(text="pdf files", place="downloads"), goal)
    assert skillask.doubt(step(skill="delete_files", text="pdf files"), goal) == "it is not clearly asked for"


def test_a_folder_named_in_any_field_is_opened() -> None:
    mended = skillask.mended(step(skill="open_folder", place="downloads"), "Open my downloads folder")
    assert mended.text == "downloads" and skillask.doubt(mended, "Open my downloads folder") == ""
    assert skillask.doubt(step(skill="open_newest"), "Which one is the last one you found?") != ""
