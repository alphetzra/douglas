"""Metadata stripping, blocked windows, redaction, scrubbing and the database."""

import base64
import io
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from tests.conftest import FakeDesktop, make_frame
from PIL import Image

import config
from core import privacy_guard as guard
from core.memory import EpisodicMemory, describe_step
from core.screen_som import Control, ScreenEngine, WindowInfo
from core.vlm_client import ClickTag, ClipboardSet, RunShell, TypeText, WriteFile


def test_metadata_is_stripped() -> None:
    source = io.BytesIO()
    image = Image.new("RGB", (8, 8), "red")
    exif = Image.Exif()
    exif[0x010E] = "secret location"
    image.save(source, "JPEG", exif=exif, comment=b"hidden")
    loaded = Image.open(io.BytesIO(source.getvalue()))
    assert loaded.getexif()
    clean = guard.strip_metadata(loaded)
    assert not clean.getexif() and not clean.info


def test_encoded_frame_has_no_metadata(desktop: FakeDesktop) -> None:
    frame = make_frame(desktop)
    frame.image.info["note"] = "secret"
    decoded = Image.open(io.BytesIO(base64.b64decode(frame.encode())))
    assert decoded.info == {} and decoded.size == (1280, 720)


@pytest.mark.parametrize("title", [
    "1Password", "Vault - bitwarden", "KeePassXC", "Deutsche Bank - Login", "My Wallet",
    "Mozilla Firefox (Private Browsing)", "New Incognito tab", "Neuer Inkognito-Tab",
    ".env - project - Visual Studio Code"])
def test_blocked_titles(title: str) -> None:
    with pytest.raises(guard.PrivacyBlocked):
        guard.assert_window_allowed(title)


def test_allowed_title_and_custom_list() -> None:
    guard.assert_window_allowed("Notes - Obsidian")
    assert guard.blocked_keyword("Payroll 2026", ["payroll"]) == "payroll"


def test_blocked_window_is_never_captured(desktop: FakeDesktop,
                                          monkeypatch: pytest.MonkeyPatch) -> None:
    desktop.window = WindowInfo(1, "Bitwarden", "x", (0, 0, 9, 9))
    engine = ScreenEngine(desktop)
    monkeypatch.setattr(engine, "_grab", lambda monitor: pytest.fail("captured"))
    with pytest.raises(guard.PrivacyBlocked):
        engine.capture()


def test_background_sensitive_window_is_blacked_out(
        desktop: FakeDesktop, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("core.screen_som.list_monitors", lambda: [(-1920, 0, 1920, 1080)])
    desktop.window = WindowInfo(1, "Editor", "editor", (-1920, 0, 0, 1080))
    desktop.items = [Control("Copy password", "Button", (-1800, 200, -1700, 240))]
    monkeypatch.setattr(desktop, "sensitive_rects", lambda: [(-1920, 0, -960, 540)])
    engine = ScreenEngine(desktop)
    monkeypatch.setattr(engine, "_grab", lambda m: Image.new("RGB", (m[2], m[3]), "white"))
    frame = engine.capture()
    assert frame.image.getpixel((300, 150)) == (0, 0, 0)
    assert frame.image.getpixel((900, 500)) == (255, 255, 255)
    assert frame.tags == {}


@pytest.mark.parametrize("text,secret", [
    ("password: hunter2", "hunter2"), ("Passwort ist geheim99", "geheim99"),
    ("api_key=abc123def", "abc123def"), ("key sk-" "proj-abcdefghijklmnop12", "sk-proj"),
    ("ghp_" "abcdefghijklmnopqrstuvwxyz0123456789", "ghp_"), ("AKIA" "IOSFODNN7EXAMPLE", "AKIA"),
    ("pay with 4111 1111 1111 1111", "4111"), ("IBAN DE89 3704 0044 0532 0130 00", "3704"),
    ("Authorization: Bearer abcdef123456", "abcdef123456"),
    ("https://user:pw123@host/x", "pw123"),
    ("0123456789abcdef0123456789abcdef", "0123456789abcdef")])
def test_scrubbing(text: str, secret: str) -> None:
    assert secret not in guard.scrub(text)


def test_scrubbing_keeps_ordinary_text() -> None:
    for text in ("open notepad and write a poem", "order number 1234567890123", "call at 14:30"):
        assert guard.scrub(text) == text


def test_memory_never_contains_content(desktop: FakeDesktop, tmp_path: Path) -> None:
    desktop.items.append(Control("Mail from Dr. Example", "ListItem", (100, 500, 400, 540)))
    frame = make_frame(desktop)
    steps = [
        ClickTag(type="click_tag", tag=3), ClickTag(type="click_tag", tag=4),
        TypeText(type="type_text", text="my private diary"),
        ClipboardSet(type="clipboard_set", text="clip content"),
        WriteFile(type="write_file", path="a.txt", content="file content"),
        RunShell(type="run_shell", command="tool --password hunter2"),
    ]
    path = tmp_path / "memory.db"
    memory = EpisodicMemory(path)
    memory.store("editor", "log in with password hunter2", [describe_step(s, frame) for s in steps])
    raw = path.read_bytes()
    for secret in (b"diary", b"clip content", b"file content", b"hunter2", b"Dr. Example"):
        assert secret not in raw
    assert b"Open" in raw


def test_memory_schema_ranking_and_replacement(tmp_path: Path) -> None:
    memory = EpisodicMemory(tmp_path / "memory.db")
    step = [{"type": "wait", "seconds": 1}]
    memory.store("browser", "search weather berlin", step)
    memory.store("editor", "search weather berlin", step)
    memory.store("editor", "search weather berlin", [{"type": "scroll"}])
    memory.store("editor", "rename a file", step)
    found = memory.retrieve("editor", "weather search in Berlin")
    assert len(found) == 2 and found[0].startswith("- [editor]") and "scroll" in found[0]
    assert memory.retrieve("editor", "play music") == []
    with closing(sqlite3.connect(tmp_path / "memory.db")) as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(episodes)")}
    assert {"app_name", "goal", "action_sequence_json", "timestamp"} <= columns


def test_default_blocklist_contains_the_required_entries() -> None:
    assert {"1Password", "Bitwarden", "KeePass", "Bank", "Wallet", "Private", "Incognito",
            ".env"} <= set(config.BLOCKED_WINDOW_TITLES)
