"""Understands a request before anything is decided: does it go on with something, what would the perfect result be, and what is the first step.

Everything that was said before is only used if the new request cannot be understood without it. What does not belong
to it is not passed on to anybody, so an earlier subject cannot creep into a new one.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from core.vlm_client import VLMClient

First = Literal["talk", "web", "offers", "their files", "screen", "make", "ask"]
Kind = Literal["", "txt", "md", "docx", "pdf", "xlsx", "csv", "html"]


class _Form(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Tie(_Form):
    leans_on: str = Field(max_length=90)
    goes_on: bool


class WantedFile(_Form):
    kind: Kind
    place: str = Field(max_length=80)
    name: str = Field(max_length=70)


class Wish(_Form):
    request: str = Field(min_length=2, max_length=500)
    perfect: str = Field(max_length=300)
    files: list[WantedFile] = Field(max_length=6)
    first: First
    target: str = Field(max_length=300)
    does_everything: bool
    language: str = Field(default="English", max_length=20)


@dataclass(frozen=True)
class Understood:
    """What somebody wants, before anything is done. It names a first step and no category: what comes next is decided after it."""

    request: str  # complete in itself
    perfect: str  # how the result would have to be to please them
    first: First
    goes_on: bool = False  # with what was said before
    target: str = ""
    files: tuple[WantedFile, ...] = ()
    does_everything: bool = False  # whether the first step is all there is to do
    said: str = ""  # their own words
    language: str = ""  # of the result


_TIE = """Somebody talks with their assistant. Does their NEW sentence need what was said BEFORE, or does it stand on its own?
leans_on: the word or gap in the NEW sentence that only BEFORE can explain, such as "it", "the second one", "cheaper ones", "and in Bern?", "make it shorter". "" if there is none.
goes_on: true only if without BEFORE one would not know what is meant, or if it plainly answers or corrects what was just said. false if the NEW sentence names its own subject. People change the subject all the time, and two sentences that share a word or a field are still two different wishes: after "find me a red dress", the sentence "find the best washing machine" has nothing to do with red or dresses. If in doubt, false."""

_WISH = """You are the mind of an assistant on somebody's Windows PC. Before anything is done, you make clear what they want.
request: their wish as one clear sentence that is complete in itself, in English. {scope} Correct only obvious slips of speech recognition. Add no wish, limit, brand, taste or place that they did not say. Take words about time the way a sensible person means them TODAY: in the first weeks of January "the best film of this year" means the year that has just ended, and "this weekend" on a Sunday evening means the next one. Write such a time out.
perfect: picture the result that makes them say "even better than I hoped": what they are really after behind the words, what a professional would take for granted without being told, and the one thing they will probably need next. One sentence, at most 35 words; for small things three words are enough.
files: ONLY new files whose content has to be made, one entry each. kind: txt, md, docx, pdf, xlsx, csv or html as they say it or as it fits (letter, contract, CV: docx; anything with figures in columns: xlsx), "" for a program. place: in their words, "" if not said. name: only if they give one. [] if they want no file.
first: the first thing you would do for THIS wish. Every wish is different and may need several things one after the other; after this step you decide again.
- talk: simply talk with them or tell them: conversation, opinion, advice, an explanation, common knowledge, or something that was just said or found. Also every question about you, the assistant: who you are, what you can do or change, what you have made. Never for laws, rules, figures, dates, records or rankings: those are looked up. Never if they want to be SHOWN something as a list, steps, a table, a graph or a chart: that is make.
- web: look something up: facts of the world, news, weather, what is good or best, what people think, how something is done today, places, results. Also if it is needed for something you will make afterwards.
- offers: collect things one can buy, rent, book or apply for with their current prices or dates from several sellers. Not for the question which one is good.
- their files: look into their own files and papers.
- screen: use this PC, for everything that is not MADE BY YOU: open, play, close or show a program, website, video, folder or window, change a setting, click, draw or fill in something in an open program, or look at what is on the screen.
- make: begin to make or change something at once, because everything needed for it is known. To show them something in your window, such as a graph, a diagram, a chart, a table or a list they want to SEE, is this too, unless it has to be looked up or found in their files first. Whatever shall be different, added, repaired or removed in something that stands under MADE BY YOU BEFORE, a program or a file, is this, and so is opening or starting it: you have it, you need not look for it, and it is never done on the screen.
- ask: only if without an answer that nobody but they can give the result would be useless.
target: what exactly to look up, collect, find, open or ask, in one line that is complete in itself. For the web never with private details.
does_everything: true if their whole wish is fulfilled when this one step is done.
language: of the result, in English words. It is the language THEY write in, here and now, whoever the result is for and wherever it goes; another one only if they name it, as in "write it in German" or "translate it to French"."""


def understand(vlm: VLMClient, said: str, before: str, stop: Callable[[], bool], now: datetime | None = None, made: str = "") -> Understood | None:
    """None if it was stopped. ``before``: what was said so far, newest last, or nothing. ``made``: what Douglas has made before."""
    now = now or datetime.now()
    goes_on = False
    if before.strip() and len(said.split()) < 60:
        tie = vlm.ask(Tie, _TIE, f"BEFORE:\n{before}\n\nNEW: {said}", stop)
        if tie is None:
            return None
        goes_on = tie.goes_on
    scope = ("The sentence goes on with what was said before: put in exactly those names and things that its words stand for, and nothing else from before."
             if goes_on else "It stands on its own.")
    wish = vlm.ask(Wish, _WISH.format(scope=scope), (f"SAID BEFORE:\n{before}\n\n" if goes_on else "") + (f"MADE BY YOU BEFORE:\n{made}\n\n" if made else "") + f"NOW: {now:%A %d %B %Y, %H:%M}\nTHEY SAY: {said}", stop)
    if wish is None:
        return None
    request = wish.request.strip()
    if not goes_on and _added(said, request, f"{now:%Y} {now.year - 1} {now.year + 1} {now:%A %B %d} {now.day} {made}"):  # their own words are safer than words nobody said
        request = said
    return Understood(request, wish.perfect.strip(), wish.first, goes_on, wish.target.strip() or request, tuple(wish.files), wish.does_everything, said, wish.language.strip())


def _added(said: str, request: str, allowed: str = "") -> bool:
    """Whether names or numbers came in that were not said."""
    known = f"{said} {allowed}".lower()
    return any(word.lower() not in known and word.lower().rstrip("s") not in known for word in re.findall(r"(?<!^)(?<![.!?] )\b[A-Z][\w-]{2,}|\d[\d.,]*", request))
