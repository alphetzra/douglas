"""What an answer to a question of Douglas means. People agree in a thousand ways, so Muse judges it, never a list of words.

A list is used only for answers that consist of nothing but a plain yes or no, because those need no thinking. An answer
that nobody can make sense of is neither a yes nor a no: Douglas asks again.
"""

import re
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from core.vlm_client import VLMClient, VLMError

_YES_WORDS = r"yes|yeah|yep|yup|sure|ok(?:ay)?|do it|go ahead|of course|correct|right|exactly|agreed|confirm(?:ed)?|i confirm|perfect|that(?:'?s| is) (?:ok(?:ay)?|right|fine|it)"
_NO_WORDS = r"no|nope|cancel|stop|never ?mind|leave it"
_POLITE = r"please|thanks?|thank you"
_PLAIN_YES = re.compile(rf"(?i)^\W*(?:(?:{_POLITE})\W+)*(?:{_YES_WORDS})\b\W*(?:(?:{_YES_WORDS}|{_POLITE})\b\W*)*$")
_PLAIN_NO = re.compile(rf"(?i)^\W*(?:{_NO_WORDS})\b\W*(?:(?:{_NO_WORDS}|{_POLITE})\b\W*)*$")


class Meaning(BaseModel):
    model_config = ConfigDict(extra="forbid")
    means: Literal["yes", "no", "change", "question", "unclear"]
    wish: str = Field(max_length=400)
    reply: str = Field(max_length=400)


Judge = Callable[[str, str, str], Meaning]

_JUDGE = """An assistant asked its user a QUESTION and got an ANSWER, often spoken, so words may be misheard. Say what the answer means.
means: "yes" if they agree, in whatever words or language, however short, long, annoyed or repeated: that the proposal is fine, good, right or confirmed, or an order to go on with it. "change" if they want something about it different, whether they begin with yes or with no. "no" only if they clearly do not want it at all. "question" if they want to know something before they decide. "unclear" if it does not answer the question or cannot be understood.
Agreeing and naming what was proposed once more is a yes, not a change.
wish: for "change" everything they want different, complete and in their sense; otherwise "".
reply: for "question" the answer in one or two short spoken sentences, only from WHAT IS PROPOSED; say so if it is not known. Otherwise ""."""


def plain(answer: str) -> Meaning | None:
    """The meaning of an answer that is nothing but a yes or a no."""
    if _PLAIN_YES.match(answer):
        return Meaning(means="yes", wish="", reply="")
    if _PLAIN_NO.match(answer):
        return Meaning(means="no", wish="", reply="")
    return None


def judge(vlm: VLMClient, question: str, answer: str, proposed: str = "", stop: Callable[[], bool] = lambda: False) -> Meaning:
    known = plain(answer)
    if known is not None:
        return known
    try:
        seen = vlm.ask(Meaning, _JUDGE, f"QUESTION: {question}\n\nWHAT IS PROPOSED:\n{proposed[:6000] or 'what the question says'}\n\nANSWER: {answer}", stop)
    except VLMError:
        seen = None
    if seen is None or seen.means == "change" and not seen.wish.strip():
        return Meaning(means="unclear", wish="", reply="")
    return seen


def agreed(ask: Callable[[str], str], judged: Judge, question: str, proposed: str = "") -> bool:
    """Asks until there is a clear yes or no. Silence and a wish for something else are no yes."""
    again = question
    for _ in range(3):
        answer = ask(again).strip()
        if not answer:
            return False
        seen = judged(question, answer, proposed)
        if seen.means in ("yes", "no", "change"):
            return seen.means == "yes"
        again = f"{seen.reply} So, yes or no?" if seen.reply else f"I did not understand whether that is a yes or a no. {question}"
    return False
