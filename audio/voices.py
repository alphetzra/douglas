"""Which voice Douglas speaks with. The user can change it by saying so; all of them are on this PC."""

import re
from pathlib import Path

import config

VOICES: dict[str, tuple[str, str, str]] = {  # name: Kokoro's name, language, how to call it
    "george": ("bm_george", "en-gb", "a British man"), "daniel": ("bm_daniel", "en-gb", "a British man"),
    "lewis": ("bm_lewis", "en-gb", "a British man"), "emma": ("bf_emma", "en-gb", "a British woman"),
    "isabella": ("bf_isabella", "en-gb", "a British woman"), "heart": ("af_heart", "en-us", "an American woman"),
    "michael": ("am_michael", "en-us", "an American man")}
_WISH = re.compile(r"(?i)\b(?:voice|sound|speak|talk)\b")
_OTHER = re.compile(r"(?i)\b(?:change|switch|another|different|other|use|want|give|sound like|speak (?:like|as|with)|talk (?:like|as|with))\b")


def wished_voice(text: str, now: str) -> str | None:
    """The voice the user asks for, or None if the sentence is about something else."""
    words = set(re.findall(r"[a-z]+", text.lower()))
    if not _WISH.search(text) or not _OTHER.search(text) or len(words) > 14:
        return None
    named = next((name for name in VOICES if name in words), None)
    if named:
        return named
    american = bool(words & {"american", "us"})
    if words & {"woman", "female", "lady", "girl", "she", "her"}:
        return "heart" if american else "emma" if now != "emma" else "isabella"
    if words & {"man", "male", "guy", "jarvis", "butler", "he", "him"}:
        return "michael" if american else "george" if now != "george" else "daniel"
    if "voice" not in words:
        return None
    names = [n for n in VOICES if not american or VOICES[n][1] == "en-us"]
    return names[(names.index(now) + 1) % len(names)] if now in names else names[0]


def current() -> str:
    return next((name for name, voice in VOICES.items() if voice[0] == config.TTS_VOICE), "")


def use(name: str, path: Path | None = None) -> str:
    """Speak with this voice from now on. Returns how to call it."""
    kokoro, language, title = VOICES[name]
    config.__dict__["TTS_VOICE"], config.__dict__["TTS_LANG"] = kokoro, language
    if path is not None:
        path.write_text(name, encoding="utf-8")
    return title


def load(path: Path = config.VOICE_FILE) -> None:
    try:
        name = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return
    if name in VOICES:
        use(name)
