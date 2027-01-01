"""Keeps sensitive windows, metadata and secrets away from the VLM and disk."""

import re
from collections.abc import Iterable, Sequence

from PIL import Image, ImageDraw

import config

Rect = tuple[int, int, int, int]  # left, top, right, bottom


class PrivacyBlocked(RuntimeError):
    """The active window is on the blocklist; nothing may be captured."""

    def __init__(self, keyword: str) -> None:
        super().__init__(f"Paused: the active window matches blocked keyword '{keyword}'")
        self.keyword = keyword


def blocked_keyword(title: str, keywords: Iterable[str] | None = None) -> str | None:
    """Return the first blocklist keyword found in ``title``, if any."""
    folded = title.casefold()
    for keyword in config.BLOCKED_WINDOW_TITLES if keywords is None else keywords:
        if keyword.casefold() in folded:
            return keyword
    return None


def assert_window_allowed(title: str) -> None:
    keyword = blocked_keyword(title)
    if keyword is not None:
        raise PrivacyBlocked(keyword)


def strip_metadata(image: Image.Image) -> Image.Image:
    """Rebuild the image from raw pixels so no EXIF, ICC or text chunk survives."""
    rgb = image.convert("RGB")
    return Image.frombytes("RGB", rgb.size, rgb.tobytes())


def redact(image: Image.Image, rects: Sequence[Rect]) -> Image.Image:
    """Black out rectangles given in the image's own pixel space."""
    if rects:
        draw = ImageDraw.Draw(image)
        for left, top, right, bottom in rects:
            if right > left and bottom > top:
                draw.rectangle((left, top, right - 1, bottom - 1), fill=(0, 0, 0))
    return image


REDACTED = "[REDACTED]"

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?"
        r"(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S),
    re.compile(r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]*"),
    re.compile(r"\b(?:sk|pk|rk)[-_][A-Za-z0-9_-]{16,}"),
    re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|glpat-[\w-]{16,})"),
    re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    re.compile(r"\bAIza[\w-]{30,}"),
    re.compile(r"\bhf_[A-Za-z0-9]{20,}"),
    re.compile(r"\bxox[abprs]-[\w-]{10,}"),
    re.compile(r"(?i)\bbearer\s+[\w.~+/=-]{8,}"),
    re.compile(r"(?<=://)[^/\s:@]+:[^/\s@]+(?=@)"),
)
_LABELLED_SECRET = re.compile(
    r"(?i)\b((?:[\w-]*(?:password|passwd|passwort|kennwort|passphrase|secret|"
    r"api[ _-]?key|access[ _-]?key|token)|pwd|pin|cvv|cvc)\b"
    r"[\"']?\s*(?:[:=]|\bis\b|\bist\b|\s)\s*)"
    r"(\"[^\"]*\"|'[^']*'|\S+)"
)
_CARD = re.compile(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,3})?\b")
_LONG_TOKEN = re.compile(
    r"\b(?=[A-Za-z0-9_+-]*\d)(?=[A-Za-z0-9_+-]*[A-Za-z])[A-Za-z0-9_+-]{32,}\b")


def _luhn_valid(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2:
            value = value * 2 - 9 if value > 4 else value * 2
        total += value
    return total % 10 == 0


def _scrub_card(match: re.Match[str]) -> str:
    digits = re.sub(r"\D", "", match.group())
    return REDACTED if _luhn_valid(digits) else match.group()


def scrub(text: str) -> str:
    """Replace credentials, card numbers and key-like strings."""
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub(REDACTED, text)
    text = _LABELLED_SECRET.sub(lambda m: m.group(1) + REDACTED, text)
    text = _CARD.sub(_scrub_card, text)
    text = _IBAN.sub(REDACTED, text)
    return _LONG_TOKEN.sub(REDACTED, text)
