"""What the user hands over: dropped, pasted, chosen, and used as an example."""

import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

import config
from core import doer, filemind, shown
from core.likeword import Example
from core.safety import ABORT_EVENT
from main import _CLIPBOARD, _STUDY, _WITH_FILES, Agent
from tests.conftest import MONITORS
from ui.island import Island
from ui.stage import SceneMaker

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:w14="http://x/w14" xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" mc:Ignorable="w14"'


def word_file(path: Path) -> Path:
    def run(text: str, look: str = "") -> str:
        return f'<w:r><w:rPr>{look}</w:rPr><w:t xml:space="preserve">{text}</w:t></w:r>'

    def row(*cells: str) -> str:
        return "<w:tr>" + "".join(f"<w:tc><w:p>{run(c)}</w:p></w:tc>" for c in cells) + "</w:tr>"
    body = (f'<w:p>{run("Invoice 41", "<w:b/>")}</w:p><w:p>{run("Date: ", "<w:b/>")}{run("3 May 2026")}</w:p><w:tbl>{row("Item", "Price")}{row("Vase", "120")}</w:tbl>'
            f'<w:p>{run("Pay to CH93 0076 2011 6238 5295 7.")}</w:p>')
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", f'<?xml version="1.0"?><w:document {W}><w:body>{body}</w:body></w:document>')
        archive.writestr("word/media/logo.png", b"logo")
    return path


# --- The tray -----------------------------------------------------------------
def test_the_tray_keeps_each_thing_once_and_gives_it_away_once(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("x")
    tray, calls = shown.Tray(), []
    tray.on_change = lambda: calls.append(1)
    assert tray.add(shown.of_paths([tmp_path / "a.txt", tmp_path / "gone.txt", "relative.txt"])) == 1
    assert tray.add(shown.of_paths([tmp_path / "a.txt"])) == 0
    link, text = shown.of_text("https://www.shop.example/chair?x=1"), shown.of_text("Dear Tom\nsee you")
    assert link is not None and link.link and link.name == "shop.example" and text is not None and not text.link
    assert tray.add([link, text]) == 2
    tray.remove(1)
    tray.remove(9)
    assert [i.name for i in tray.items] == ["a.txt", "Text, 16 letters"] and len(calls) == 3
    assert len(tray.take()) == 2 and len(tray) == 0 and shown.of_text(" \x00 ") is None


def test_a_picture_is_kept_without_hidden_data_and_only_in_memory(tmp_path: Path) -> None:
    photo = tmp_path / "p.jpg"
    exif = Image.Exif()
    exif[0x010F] = "secret camera"
    Image.new("RGB", (80, 40), "red").save(photo, exif=exif)
    item = shown.of_paths([photo])[0]
    picture = item.picture()
    assert item.small is not None and picture is not None and picture.size == (80, 40) and not picture.getexif() and not picture.info
    pasted = shown.of_image(Image.new("RGBA", (10, 10), (9, 9, 9, 0)))
    assert pasted.path is None and pasted.picture().getpixel((1, 1)) == (9, 9, 9)  # type: ignore[union-attr]  # Windows often leaves the transparency empty
    half = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
    half.putpixel((0, 0), (200, 0, 0, 255))
    assert shown.of_image(half).picture().getpixel((5, 5)) == (255, 255, 255)  # type: ignore[union-attr]
    assert filemind.colours(Image.new("RGB", (50, 50), "#7b2cbf")) == "#7b2cbf 100%"


def test_names_from_the_window_for_choosing_files() -> None:
    assert shown.chosen_names("C:\\a\\one.txt\0\0junk") == [Path("C:/a/one.txt")]
    assert shown.chosen_names("C:\\a\0one.txt\0two.txt\0\0") == [Path("C:/a/one.txt"), Path("C:/a/two.txt")]


# --- The island -----------------------------------------------------------------
def island_with(*names: str) -> Island:
    island = Island(MONITORS)
    island._user32 = SimpleNamespace(GetForegroundWindow=lambda: 0, SetForegroundWindow=lambda w: 1, SetFocus=lambda w: 0, IsWindow=lambda w: 0)
    island.tray.add([shown.Shown(name, text=name) for name in names])
    return island


def test_everything_given_is_shown_and_can_be_put_away() -> None:
    island = island_with("one", "two")
    for look in ("idle", "listen", "say", "ask"):
        island._look = (look, "Something?")  # type: ignore[assignment]
        buttons = [b.name for b in island._scene().buttons]
        assert {"remove:0", "remove:1", "add", "type"} <= set(buttons), look
    island._clicked("remove:0", True)
    assert [i.name for i in island.tray.items] == ["two"]
    sent: list[str] = []
    island.on_event = lambda kind, text: sent.append(text)
    island._look, island.typing = ("idle", ""), True
    island._submit()  # giving something without a word is a question as well
    island._look, island.typing = ("ask", "Which one?"), True
    island._submit()
    assert sent == ["What is this?", "Here it is."]


def test_while_something_is_dragged_the_island_is_small() -> None:
    island = Island(MONITORS)
    island._look = ("say", "A long answer. " * 60)
    large = island._scene()
    island._held_above(True)
    small = island._scene()
    assert small.key == ("drop", True) and small.h < 60 and large.h > 200
    island._held_above(False)
    assert island._scene().key == ("drop", False)  # until the button is let go
    island._held, island._carried_until = (lambda: False), 0.0  # type: ignore[method-assign]
    island._watch_dragging()
    assert island._scene().key[0] == "say"
    island._look = ("idle", "")
    island._held_above(True)
    island._held_above(False)
    assert island._scene().key[0] == "idle"  # it only passed by


@pytest.mark.parametrize("scale", [1.0, 1.5])
def test_the_new_looks_fit(scale: float) -> None:
    make, long = SceneMaker(scale), "A very long name of a document that goes on and on.docx"
    given = [(long, "file", Image.new("RGB", (48, 48))), (long, "folder", None), (long, "link", None), ("x", "file", None)]
    lines = "word " * 900 + "".join(f"\n• {long}\t{long * 4}" for _ in range(9))
    for scene in (make.dropping(True), make.sharing(given, long * 3, True), make.sharing(given[:1], None, False, long), make.asking(lines[:4000], True, None, True, given),
                  make.saying(lines, True, None, given), make.saying(lines[:4400], True, long, given)):
        assert scene.w <= 500 and scene.h <= 560 and scene.sheet[:, -int(6 * scale):, 3].max() == 0, scene.key[0]
        assert all(0 <= b.x and b.x + b.w <= scene.w and 0 <= b.y and b.y + b.h <= scene.h for b in scene.buttons)


@pytest.mark.skipif(not config.IS_WINDOWS, reason="Windows")
def test_a_dropped_file_is_never_moved() -> None:
    from ui.dropping import Dropping, _bitmap_file, _of_raw
    target = Dropping.__new__(Dropping)
    for usable, allowed, answer in ((True, 7, 1), (True, 2, 0), (True, 4, 4), (False, 7, 0)):
        target._usable = usable
        effect = [allowed]
        assert target._answer(effect) == answer == effect[0]
    import io
    buffer = io.BytesIO()
    Image.new("RGB", (20, 10), "blue").save(buffer, "BMP")
    item = _of_raw("Picture.png", _bitmap_file(buffer.getvalue()[14:]))
    assert item is not None and item.image is not None and item.image.getpixel((3, 3)) == (0, 0, 255)
    assert _of_raw("tool.exe", b"MZ") is None


# --- Words that tell what is meant ------------------------------------------------
def test_the_clipboard_is_only_read_if_it_is_named() -> None:
    for yes in ("What does the screenshot I just took say?", "Translate what I copied", "summarise my last screenshot", "use the text in the clipboard", "look at this screenshot"):
        assert _CLIPBOARD.search(yes), yes
    for no in ("Take a screenshot", "open the screenshot folder", "copy the file", "what is the weather", "make a copy of this"):
        assert not _CLIPBOARD.search(no), no
    assert _WITH_FILES.search("Please copy this to documents") and not _WITH_FILES.search("What is this?")


def test_learning_understands_how_people_say_it() -> None:
    for said, name in (('learn the application called "google chrome"', "google chrome"), ("Learn the app Obsidian.", "Obsidian"), ("learn how to use Excel", "Excel"),
                       ("learn everything about the program called Paint", "Paint"), ("study “OBS Studio”", "OBS Studio"), ("learn the Notion app", "Notion")):
        found = _STUDY.match(said)
        assert found and found[1] == name, (said, found and found[1])


# --- Word files that look like the example ------------------------------------------
def test_a_new_word_file_keeps_the_look_of_the_example(tmp_path: Path) -> None:
    source = word_file(tmp_path / "old.docx")
    before = source.read_bytes()
    example = Example(source)
    assert example.lines().splitlines()[1:4] == ["2: Date: 3 May 2026", "3: Item | Price", "4: Vase | 120"]
    assert example.put("1: Invoice 42\n2: Date: 9 June 2027\n4+: Rose | 9\n4+: Bowl | 30\n5: Bitte an [REDACTED] zahlen.\n77: nothing") == 5
    example.save(tmp_path / "new.docx")
    with zipfile.ZipFile(tmp_path / "new.docx") as archive:
        raw = archive.read("word/document.xml").decode()
        assert archive.read("word/media/logo.png") == b"logo" and "w14" in raw[:raw.index("<w:body")]
    lines = Example(tmp_path / "new.docx").lines()
    assert lines == "1: Invoice 42\n2: Date: 9 June 2027\n3: Item | Price\n4: Vase | 120\n5: Rose | 9\n6: Bowl | 30\n7: Bitte an CH93 0076 2011 6238 5295 7 zahlen."
    assert raw.count("<w:b") == 3 and source.read_bytes() == before  # body, title and "Date:" in bold as before
    gone = Example(source)
    gone.put("4: -")
    assert "Vase" not in gone.lines() and "Price" in gone.lines()


# --- The agent ----------------------------------------------------------------------
class Muse:
    def __init__(self, kind: str) -> None:
        self.kind, self.asked = kind, []  # type: str, list[object]

    def ask(self, form, system, user, stop, think=False):  # type: ignore[no-untyped-def]
        return form(kind=self.kind)

    def converse(self, messages, stop, take):  # type: ignore[no-untyped-def]
        self.asked.append(messages)
        take("Rossi owes 942. He is from Lugano.")
        return "x"


def agent_with(muse: Muse, tray: shown.Tray) -> Agent:
    agent = Agent.__new__(Agent)
    told: list[str] = []
    agent.__dict__.update(
        _vlm=muse, tray=tray, _given=[], _given_read={}, _given_at=-1e9, _handed=[], _about_given=False, _dry_run=False, _task="", told=told, _heard=("", 0.0),
        hand=SimpleNamespace(given=[], touched=[], copied=False, reading=[], mind=SimpleNamespace(look_at=lambda p, s: "WHAT IT IS: a list", read=lambda p, s: p.read_text())),
        talk=SimpleNamespace(context=lambda: "", add=lambda *a, **k: None), recent=SimpleNamespace(add=lambda *a: None), report=lambda text, **k: told.append(text), _speak=lambda text: None,
        _understood=lambda goal: goal, _windows_skill=lambda goal: None, _do=lambda goal: told.append(f"DO {[m.title for m in agent._given_known]}") or "done")
    return agent


def test_a_question_about_a_screenshot_and_what_follows() -> None:
    ABORT_EVENT.clear()
    tray, muse = shown.Tray(), Muse("tell")
    agent = agent_with(muse, tray)
    assert agent._with_given("What is the weather?") is None  # nothing was given, so nothing changes
    tray.add([shown.of_image(Image.new("RGB", (30, 30)))])
    assert agent._with_given("Who has to pay?") == "done"
    assert agent.told[-1] == "Rossi owes 942. He is from Lugano." and len(tray) == 0  # type: ignore[attr-defined]
    assert len(muse.asked[0][1]["images"]) == 1 and not agent._about_given and agent.hand.given == []  # type: ignore[index,union-attr]
    assert agent._with_given("And in which city?") == "done"  # it is still about the same
    muse.kind = "other"
    assert agent._with_given("Open Paint") is None
    muse.kind = "do"
    assert agent._with_given("Put it into Excel") == "done" and agent.told[-1] == "DO ['given by the user: Screenshot']"  # type: ignore[attr-defined]
    agent._given_at = time.monotonic() - config.GIVEN_S - 1
    assert agent._with_given("Put it into Excel") is None  # too long ago


def test_secret_files_are_not_opened_even_if_dropped(tmp_path: Path) -> None:
    ABORT_EVENT.clear()
    secret = tmp_path / "my passwords.txt"
    secret.write_text("hunter2")
    tray = shown.Tray()
    agent = agent_with(Muse("do"), tray)
    agent._answer = lambda text: agent.told.append(text) or "done"  # type: ignore[attr-defined,method-assign]
    tray.add(shown.of_paths([secret]))
    assert agent._with_given("summarise this") == "done" and "I do not open" in agent.told[-1]  # type: ignore[attr-defined]
    assert not any("hunter2" in t for t in agent.told)  # type: ignore[attr-defined]


def test_words_of_something_given_go_online_only_after_a_yes() -> None:
    asked: list[str] = []
    worker = doer.Doer.__new__(doer.Doer)
    worker._goal, worker._t = "find this cheaper", SimpleNamespace(ask=lambda q: asked.append(q) or "yes")  # type: ignore[assignment]
    worker.materials = [doer.Material("given by the user: Screenshot", "Aeris chair", private=True, given=True)]
    assert worker._private_words("price of Aeris chair") == "Aeris" and worker._may_go_out("price of Aeris chair", "Aeris") and "price of Aeris chair" in asked[0]
    worker.materials.append(doer.Material("contract", "Aeris AG", private=True))
    assert not worker._may_go_out("price of Aeris chair", "Aeris") and len(asked) == 1  # it also stands in a file nobody handed over
