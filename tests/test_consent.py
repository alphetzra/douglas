"""A yes is a yes, however it is said; and what nobody understands is neither yes nor no."""

from typing import Any

import pytest

from core import consent
from core.consent import Meaning


class Muse:
    def __init__(self, reply: Any) -> None:
        self.reply, self.asked = reply, 0

    def ask(self, form: type, system: str, user: str, stop: Any = None, think: bool = False) -> Any:
        self.asked += 1
        return self.reply


@pytest.mark.parametrize("answer", ["ok", "That's ok.", "that is okay", "Yes, that is fine", "I confirm", "confirmed", "perfect", "ok, go ahead", "Yes please, do it!"])
def test_plain_yes_needs_no_thinking(answer: str) -> None:
    muse = Muse(None)
    assert consent.judge(muse, "Shall I?", answer).means == "yes" and not muse.asked  # type: ignore[arg-type]


@pytest.mark.parametrize("answer", ["yes but put photos in finance", "ok only the first", "no, by year", "that is ok for the photos"])
def test_anything_more_is_judged(answer: str) -> None:
    assert consent.plain(answer) is None


def test_what_cannot_be_judged_is_no_refusal() -> None:
    assert consent.judge(Muse(None), "Shall I?", "blah").means == "unclear"  # type: ignore[arg-type]
    assert consent.judge(Muse(Meaning(means="change", wish="", reply="")), "Shall I?", "blah").means == "unclear"  # type: ignore[arg-type]


def test_it_asks_again_until_it_is_clear() -> None:
    answers, asked = ["hm", "what for?", "yes"], []  # type: list[str], list[str]
    seen = {"hm": Meaning(means="unclear", wish="", reply=""), "what for?": Meaning(means="question", wish="", reply="To find it again.")}
    assert consent.agreed(lambda q: (asked.append(q), answers.pop(0))[1], lambda q, a, p: consent.plain(a) or seen[a], "Shall I?")
    assert asked[1].startswith("I did not understand") and asked[2] == "To find it again. So, yes or no?"
    assert not consent.agreed(lambda q: "", lambda q, a, p: seen["hm"], "Shall I?")
