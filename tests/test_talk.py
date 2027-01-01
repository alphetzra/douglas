"""Conversation, reminders, memory and voices."""

import json
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import numpy as np
import pytest

import config
import main
from audio import voices
from audio.duplex_voice import DuplexVoice, Engines
from audio.voice_mode import VoiceMode
from core import scout, services
from core.build import jobs
from core.memory import EpisodicMemory
from core.reminders import (
    Reminder, Reminders, When, announcement, listed, seconds_until, spoken_time, understand_reminder,
)
from core.safety import INTERRUPT_EVENT
from core.talk import (
    Conversation, Fact, Facts, Remark, Request, greeting, is_short_reply, sentences, speakable, topic_of,
)
from core import lookup
from core.browser import Page
from core.inquiry import Approach, Found, Judgement, Reading
from core.feeling import Feeling
from core.understand import Tie, Wish
from core.talk import Known, Meant, is_question, names_in
from core.vlm_client import VLMClient
from tests.conftest import MONITORS, FakeDesktop, FakeInput, FakeOverlay, make_frame

NOW = datetime(2027, 3, 5, 14, 30)  # a Friday


# --- What a sentence is about ------------------------------------------------------
@pytest.mark.parametrize("said, topic", [
    ("Remind me to call mum at five", "remind"), ("Douglas, set a timer for ten minutes", "remind"),
    ("Don't let me forget the milk", "remind"), ("What reminders do I have?", "reminders"),
    ("Cancel the reminder about the dentist", "unremind"), ("Remember that my sister's birthday is on May 3rd", "remember"),
    ("What do you know about me?", "recall"), ("Forget what I said", "forget"), ("Why is the sky blue?", "talk"),
    ("Good evening Douglas", "talk"), ("What do you think, should I take the job?", "talk"), ("Tell me a joke", "talk"),
    ("Open Excel", "task"), ("Make a timesheet from hours.csv", "task"), ("Can you turn on the night light", "task"),
    ("What is the weather tomorrow?", "unsure"), ("What does this button do?", "unsure"), ("Hello", "talk"),
    ("Which files are in my downloads folder?", "unsure"), ("Forget about the garden", "forget")])
def test_topics(said: str, topic: str) -> None:
    assert topic_of(said) == topic


@pytest.mark.parametrize("text, short", [("Yes please", True), ("no thanks", True), ("the second one", True), ("sure, do it", True),
                                         ("Open Excel", False), ("yes but make it a table with colours please", False)])
def test_short_replies(text: str, short: bool) -> None:
    assert is_short_reply(text) is short


# --- Speaking ------------------------------------------------------------------------
def test_sentences_come_as_soon_as_they_are_complete() -> None:
    assert sentences("Hello there. How are") == (["Hello there."], " How are")
    assert sentences("Dr. Miller costs 3.5 francs. Yes") == (["Dr. Miller costs 3.5 francs."], " Yes")
    assert sentences("No end yet") == ([], "No end yet")


def test_nothing_unspeakable_is_said() -> None:
    assert speakable("**Hi** `x` [link](http://a.b) 😀\n- one\n2. two") == "Hi x link one two"
    assert speakable("Before ```python\nx=1\n``` after") == "Before after"


def test_greeting() -> None:
    assert greeting(NOW, 1) == "Good afternoon. You have one reminder left for today."
    assert greeting(NOW.replace(hour=8), 0) == "Good morning." and greeting(NOW.replace(hour=2), 0) == "Good evening."


# --- Reminders -------------------------------------------------------------------------
@pytest.mark.parametrize("said, seconds", [
    ("in ten minutes", 600), ("for 1.5 hours", 5400), ("in half an hour", 1800), ("in an hour", 3600), ("in 20 seconds", 20),
    ("in two hours and a half", 9000), ("in forty five minutes", 2700), ("at five", None), ("in the evening", None)])
def test_spans_are_counted_by_code(said: str, seconds: float | None) -> None:
    assert seconds_until(f"remind me {said} to eat") == seconds


class Notes:
    def __init__(self, **note: Any) -> None:
        self.note = {"event": "", "what": "call your mother", "date": "", "time": "", "repeat": "once"} | note

    def ask(self, reply: type, system: str, user: str, cancelled: Any = None) -> Any:
        return When(**self.note)


@pytest.mark.parametrize("note, expected", [
    ({"time": "17:00"}, "2027-03-05T17:00:00"), ({"time": "09:00"}, "2027-03-06T09:00:00"),
    ({"date": "2027-03-08"}, "2027-03-08T09:00:00"), ({"date": "2027-03-08", "time": "18:15"}, "2027-03-08T18:15:00"),
    ({"time": "08:00", "repeat": "weekdays"}, "2027-03-08T08:00:00")])
def test_times_are_worked_out(note: dict[str, str], expected: str) -> None:
    found = understand_reminder(Notes(**note), "remind me", NOW, lambda: False)  # type: ignore[arg-type]
    assert isinstance(found, Reminder) and found.at == expected


def test_a_missing_or_past_time_is_asked_for() -> None:
    for note in ({}, {"date": "2027-03-01", "time": "10:00"}, {"time": "25:99"}):
        assert str(understand_reminder(Notes(**note), "remind me", NOW, lambda: False)).endswith("?")  # type: ignore[arg-type]


def test_a_timer_needs_no_model() -> None:
    timer = understand_reminder(None, "set a timer for 10 minutes", NOW, lambda: False)  # type: ignore[arg-type]
    assert timer == Reminder("Your timer of 10 minutes is up", "2027-03-05T14:40:00")


def test_reminders_survive_a_restart_and_repeat(tmp_path: Path) -> None:
    now = [NOW]
    path = tmp_path / "r.json"
    first = Reminders(path, lambda: now[0])
    first.add(Reminder("water the plants", "2027-03-05T15:00:00", "every day"))
    first.add(Reminder("call your mother", "2027-03-05T15:00:00"))
    assert not first.take_due()
    again = Reminders(path, lambda: now[0])
    now[0] = NOW + timedelta(days=2)
    assert {r.text for r in again.take_due()} == {"water the plants", "call your mother"}
    assert [r.at for r in again.upcoming()] == ["2027-03-07T15:00:00"] and not again.take_due()


def test_a_damaged_file_is_kept_aside(tmp_path: Path) -> None:
    path = tmp_path / "r.json"
    path.write_text("{oops")
    assert Reminders(path).upcoming() == [] and path.with_suffix(".unreadable").read_text() == "{oops"


def test_how_reminders_are_said() -> None:
    assert spoken_time(NOW + timedelta(minutes=10, seconds=1), NOW) == "in 10 minutes"
    assert spoken_time(datetime(2027, 3, 6, 9), NOW) == "tomorrow at 09:00"
    assert spoken_time(datetime(2027, 3, 8, 9), NOW) == "on Monday at 09:00"
    late = announcement([Reminder("call your mother", "2027-03-05T12:00:00")], NOW)
    assert late == "Reminder: call your mother. That was for 12:00."
    assert listed([], NOW) == "You have no reminders." and "one reminder: at 17:00, x." in listed(
        [Reminder("x", "2027-03-05T17:00:00")], NOW)


# --- Memory ---------------------------------------------------------------------------------
def test_facts_are_kept_found_and_forgotten_but_never_secrets(tmp_path: Path) -> None:
    facts = Facts(tmp_path / "about me.txt")
    assert facts.add("The user's sister Ann has her birthday on 3 May.") and facts.add("The user likes tea")
    assert not facts.add("The user's password is hunter2") and not facts.add("My card is 4111 1111 1111 1111")
    assert facts.matching("forget about my sister") == ["- The user's sister Ann has her birthday on 3 May"]
    facts.remove(facts.matching("sister"))
    assert facts.text() == "- The user likes tea" and "hunter2" not in facts.text()


# --- The whole way ---------------------------------------------------------------------------
def judged(answer: str, *choices: tuple[str, str]) -> Judgement:
    return Judgement(weighed="", enough=True, missing="", searches=[], choices=[Found(name=n, why=w, sources=[1]) for n, w in choices], answer=answer)


class Mind:
    """Answers like a model."""

    def __init__(self) -> None:
        self.pieces = ["The sky is blue. ", "Blue light scat", "ters most. Shall I ", "make you a table of it?"]
        self.way = "answer"
        self.known, self.meant = True, ""
        self.reply = judged("I would start with Negozio Bella, rated 4.7. Invented Shop is nice too.", ("Negozio Bella", "Bahnhofstrasse 12, rated 4.7"), ("Coop Italia", "rated 9.9"), ("Invented Shop", ""))
        self.told: list[str] = []  # what the researcher and the understanding got to see
        self.screen = main.ScreenAnswer(visible=True, answer="It is twelve degrees.")
        self.request = Request(accepted=False, request="")
        self.systems: list[str] = []
        self.messages: list[Any] = []
        self.asked: list[type] = []
        self.on_piece = lambda: None
        self.last_stats = None

    def converse(self, messages: Any, cancelled: Any, on_text: Any) -> str | None:
        self.systems.append(messages[0]["content"])
        self.messages.append(messages)
        for piece in self.pieces:
            if cancelled():
                return None
            on_text(piece)
            self.on_piece()
        return "".join(self.pieces)

    def ask(self, reply: type, system: str, user: str, cancelled: Any = None) -> Any:
        self.asked.append(reply)
        if reply is jobs.Way:
            return jobs.Way(way=self.way, ask="")
        if reply is When:
            return When(event="", what="call your mother", date="", time="17:00" if "five" in user.split("THE USER SAID NOW")[-1] else "", repeat="once")
        if reply is Fact:
            return Fact(fact="The user's sister has her birthday on 3 May")
        if reply is Request:
            return self.request
        if reply is Known:
            return Known(known=self.known)
        if reply is Meant:
            return Meant(odd_words="", meant=self.meant)
        if reply is Tie:
            return Tie(leans_on="", goes_on=" it" in user.split("NEW:")[1] or "one" in user.split("NEW:")[1] or "they" in user.split("NEW:")[1])
        if reply is Wish:
            self.told.append(user)
            return Wish(request=user.split("THEY SAY: ")[1], perfect="", files=[], first={"answer": "talk", "web": "web", "job": "make"}.get(self.way, "screen"), target="", does_everything=True)
        if reply is Approach:
            self.told.append(user)
            return Approach(who_knows="people who live there", searches=["supermercato Rheinfelden"], pages=[])
        if reply is Reading:
            return Reading(numbers=[])
        if reply is Judgement:
            return self.reply
        if reply is Feeling:
            return Feeling(face="calm", pose="speak")
        if reply is services.Call:
            return services.Call(service="none", place="", country="", to="", when="", arrive=False, amount=0, from_currency="", to_currency="", kind="")
        if reply is scout.Proposal:
            return scout.Proposal(exists=False, name="", address="")
        if reply is Remark:
            return Remark(remark="Basel leads. Shall I chart it?")
        raise AssertionError(reply)

    def look(self, reply: type, system: str, user: str, image: str, cancelled: Any = None) -> Any:
        return self.screen

    def warm_up(self) -> None: ...


@pytest.fixture
def douglas(tmp_path: Path, desktop: FakeDesktop, driver: FakeInput, monkeypatch: pytest.MonkeyPatch) -> Any:
    mind = Mind()
    agent = main.Agent(mind, desktop, EpisodicMemory(tmp_path / "m.db"), driver, MONITORS,  # type: ignore[arg-type]
                       FakeOverlay(), lambda: make_frame(desktop), lambda: ())  # type: ignore[arg-type]
    reminders = Reminders(tmp_path / "r.json", lambda: NOW)
    monkeypatch.setattr(reminders, "watch", lambda *a: None)
    agent.enable_talk(Conversation(Facts(tmp_path / "me.txt"), lambda: NOW), reminders)
    spoken: list[str] = []
    agent.speaker = spoken.append
    worked: list[str] = []
    monkeypatch.setattr(agent, "_work", lambda goal, *a: worked.append(goal) or "done")
    answers: list[str] = []
    monkeypatch.setattr(agent, "_ask_user", lambda question: answers.pop(0) if answers else "")
    return SimpleNamespace(agent=agent, mind=mind, spoken=spoken, worked=worked, reminders=reminders, answers=answers,
                           tmp=tmp_path)


def test_a_question_is_answered_aloud_sentence_by_sentence(douglas: Any) -> None:
    assert douglas.agent.run_task("Why is the sky blue?") == "done"
    assert douglas.spoken == ["The sky is blue.", "Blue light scatters most.", "Shall I make you a table of it?"]
    assert not douglas.worked and "Friday, 5 March 2027, 14:30" in douglas.mind.systems[0]


def test_the_conversation_goes_on(douglas: Any) -> None:
    douglas.agent.run_task("Why is the sky blue?")
    douglas.agent.run_task("Why not violet?")
    assert [m["role"] for m in douglas.mind.messages[1]] == ["system", "user", "assistant", "user"]


def test_yes_to_an_offer_becomes_a_task(douglas: Any) -> None:
    douglas.agent.run_task("Why is the sky blue?")
    douglas.mind.request, douglas.mind.way = Request(accepted=True, request="Open the colour table"), "screen"
    douglas.agent.run_task("Yes please")
    assert douglas.worked == ["Open the colour table"]


def test_only_a_choice_is_taken_as_one(douglas: Any) -> None:
    douglas.agent.run_task("Why is the sky blue?")
    douglas.mind.request = Request(accepted=True, request="Research electric cars")
    douglas.agent.run_task("I live in a flat without a charger and drive ten kilometres a day")
    assert not douglas.worked and Request not in douglas.mind.asked


PAGE = Page("https://duckduckgo.com", "Negozio Bella, Bahnhofstrasse 12, Rheinfelden. Rated 4.7 by guests. Coop Italia, Rheinfelden.",
            [("Negozio", "https://negozio.example/x")])


@pytest.fixture
def web(douglas: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    class Fetcher:
        def __enter__(self) -> Any:
            return lambda url: ""
        def __exit__(self, *_: object) -> None: ...
    monkeypatch.setattr(main, "ChromeFetcher", Fetcher)
    monkeypatch.setitem(config.__dict__, "WORKSPACE_DIR", tmp_path / "ws")
    monkeypatch.setattr(douglas.agent, "_visit_all", lambda addresses: ["" for _ in addresses])
    douglas.searches = []
    monkeypatch.setattr(douglas.agent, "_search_all", lambda words: (douglas.searches.append(list(words)), [PAGE])[1])
    douglas.mind.way = "web"
    return douglas


def test_the_users_example_finds_are_told_and_can_be_asked_about(web: Any) -> None:
    assert web.agent.run_task("Find Italian supermarkets near Rheinfelden") == "done" and not web.worked
    said = web.spoken[-1]
    assert said == "I would start with Negozio Bella, rated 4.7."  # only what was really written there
    look, shown = web.agent._overlay.looks[-1]
    assert look == "say" and "• Negozio Bella\tBahnhofstrasse 12, rated 4.7" in shown and "• Coop Italia" in shown and "Invented" not in shown and "9.9" not in shown
    web.mind.pieces = ["Negozio Bella, because guests rate it best."]
    web.agent.run_task("Which one is the best?")
    assert web.spoken[-1] == "Negozio Bella, because guests rate it best." and len(web.searches) == 1
    assert "1. Negozio Bella" in web.mind.systems[-1] and not any(s == "Done." for s in web.spoken)
    web.mind.known = False
    web.agent.run_task("Are they open on Sunday?")
    assert len(web.searches) == 2  # not known, so it looks again


def test_figures_are_never_told_from_memory(web: Any) -> None:
    web.mind.pieces = ["Lake Neuchatel is 21 metres deep."]
    web.mind.way = "answer"
    web.agent.run_task("What is the lake like, just tell me?")  # it slips out in a talk
    assert web.searches and not any("21" in s for s in web.spoken)


def test_a_new_subject_knows_nothing_of_the_old_one(web: Any) -> None:
    web.agent.run_task("Find an anime theme")
    web.mind.told.clear()
    web.agent.run_task("Find the best theme for Google Chrome")
    assert len(web.searches) == 2 and web.mind.told and not any("anime" in text.lower() for text in web.mind.told)
    web.mind.told.clear()
    web.mind.known = False
    web.agent.run_task("Is there one for children?")  # this goes on with it
    assert any("anime" in text.lower() for text in web.mind.told)


def test_an_empty_table_is_never_made(web: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web.agent, "builder", SimpleNamespace(available=lambda: True))
    monkeypatch.setattr(web.agent, "shelf", SimpleNamespace())
    monkeypatch.setattr(web.agent, "_ask_user", lambda question: "no")
    asked: list[str] = []
    monkeypatch.setattr(web.agent, "_ask_first", lambda text, seconds: (asked.append(text), "no")[1])
    assert web.agent._build("Put that into a spreadsheet", main.jobs.Way(way="job", ask="")) == "cancelled"
    assert asked == ["I have nothing to put into it yet. What should be in it?"]


def test_nothing_is_made_up_if_the_pages_do_not_say_it(web: Any) -> None:
    web.mind.reply = judged("It costs 77 francs.")
    web.agent.run_task("Find out what the ticket costs")
    assert "do not say it" in web.spoken[-1] and "77" not in web.spoken[-1]


def test_pages_that_shall_be_opened_are_opened(web: Any) -> None:
    web.mind.way = "open"
    web.agent.run_task("Show me the website of the shop")
    assert web.worked and not web.searches


def test_a_question_is_never_answered_with_done(douglas: Any) -> None:
    douglas.mind.way = "screen"
    douglas.agent.run_task("What is the temperature in this window?")
    assert douglas.spoken == ["It is twelve degrees."]
    douglas.mind.screen = main.ScreenAnswer(visible=False, answer="")
    douglas.agent.run_task("What is the temperature in this window?")
    assert "cannot read an answer" in douglas.spoken[-1] and "Done." not in douglas.spoken


def hear(douglas: Any, text: str, sure: float) -> None:
    douglas.agent._heard = (text, sure)
    douglas.agent.run_task(text)


def test_doubtful_words_are_asked_about(douglas: Any) -> None:
    douglas.mind.way, douglas.mind.meant = "screen", "Press the Italian flag"
    douglas.answers.append("Yes")
    hear(douglas, "Press the retargeting flag", -0.6)
    assert douglas.worked == ["Press the Italian flag"] and "Did you say: Press the Italian flag" in douglas.spoken[0]
    douglas.answers.append("No, I said press the green button now")
    hear(douglas, "Press the retargeting flag", -0.6)
    assert douglas.worked[-1] == "press the green button now"
    hear(douglas, "In the next one you will", -1.1)
    assert "did not catch that" in douglas.spoken[-1] and len(douglas.worked) == 2


def test_certain_words_are_not_questioned(douglas: Any) -> None:
    douglas.mind.way = "screen"
    hear(douglas, "Press the blue flag", -0.1)
    assert douglas.worked == ["Press the blue flag"] and Meant not in douglas.mind.asked


def test_sentences_from_videos_are_no_requests() -> None:
    from audio.duplex_voice import is_phantom
    for text in ("Make sure to subscribe to our channel.", "Make sure to check out the links in the description.",
                 "In the next video, you will see a spreadsheet.", "Thank you very much for watching!"):
        assert is_phantom(text)
    for text in ("Open the video folder", "Play the next video", "Remind me to check the website tomorrow", "Subscriptions list please"):
        assert not is_phantom(text)


def test_names_help_the_recogniser() -> None:
    assert names_in("x I found Negozio Bella in Rheinfelden. Then Basel is near.") == ["Negozio Bella", "Rheinfelden", "Basel"]
    assert is_question("which one is the best") and is_question("Is it open") and not is_question("Open the door")


def test_written_means_written() -> None:
    assert lookup.is_written("Negozio Bella AG", "the negozio bella, rheinfelden") and not lookup.is_written("Casa Rossa", "casa blanca")
    assert lookup.numbers_written("open 9 to 18", "9:00 - 18:00") and not lookup.numbers_written("rated 4.9", "rated 4.7")


def test_a_promise_is_never_only_words(douglas: Any) -> None:
    douglas.mind.pieces = ["Good idea. ", "I will make a table for you. ", "It is ready."]
    douglas.mind.request, douglas.mind.way = Request(accepted=True, request="Make a table of my expenses"), "answer"
    douglas.agent.run_task("I like tables for money, do you think so?")
    assert douglas.spoken == ["Good idea.", "Done."] and douglas.worked == ["Make a table of my expenses"]


def test_empty_phrases_are_left_out(douglas: Any) -> None:
    douglas.mind.pieces = ["Good evening. ", "How can I assist you today? ", "It is late."]
    douglas.agent.run_task("Good evening")
    assert douglas.spoken == ["Good evening.", "It is late."]


def test_an_offer_without_a_question_can_be_accepted(douglas: Any) -> None:
    douglas.mind.pieces = ["I could make you a spreadsheet for that."]
    douglas.agent.run_task("Why do I always lose track of my money?")
    douglas.mind.request, douglas.mind.way = Request(accepted=True, request="Make an expenses spreadsheet"), "screen"
    douglas.agent.run_task("I like the idea with the spreadsheet")
    assert douglas.worked == ["Make an expenses spreadsheet"]


def test_no_to_an_offer_stays_talk(douglas: Any) -> None:
    douglas.agent.run_task("Why is the sky blue?")
    douglas.agent.run_task("No thanks")
    assert not douglas.worked and len(douglas.mind.messages) == 2


def test_tasks_are_still_done_and_known_afterwards(douglas: Any) -> None:
    douglas.mind.way = "screen"
    assert douglas.agent.run_task("Press the blue thing") == "done" and douglas.worked == ["Press the blue thing"]
    assert douglas.spoken == ["Done."] and [t.text for t in douglas.agent.talk.turns()] == ["Press the blue thing", "Done."]


def test_unclear_sentences_are_decided_by_the_model(douglas: Any) -> None:
    douglas.agent.run_task("Is this file format any good?")
    assert Wish in douglas.mind.asked and douglas.spoken and not douglas.worked


def test_speaking_interrupts_the_answer(douglas: Any) -> None:
    def talk_over() -> None:
        if len(douglas.spoken) == 1:
            douglas.agent.on_speech_start()
    douglas.mind.on_piece = talk_over
    douglas.agent.run_task("Why is the sky blue?")
    assert douglas.spoken == ["The sky is blue."] and not INTERRUPT_EVENT.is_set()


def test_reminders_by_voice(douglas: Any) -> None:
    douglas.agent.run_task("Remind me to call mum at five")
    assert douglas.spoken[-1] == "I will remind you at 17:00: call your mother."
    douglas.answers.append("at five")
    douglas.agent.run_task("Remind me to call mum")
    assert len(douglas.reminders.upcoming()) == 2 and "At what time" in douglas.spoken[-2]
    douglas.agent.run_task("What are my reminders?")
    assert "2 reminders" in douglas.spoken[-1]
    douglas.agent.run_task("Cancel all reminders")
    assert not douglas.reminders.upcoming()


def test_a_due_reminder_is_spoken_by_itself(douglas: Any) -> None:
    douglas.agent._remind([Reminder("call your mother", "2027-03-05T14:30:00")])
    assert douglas.spoken == ["Reminder: call your mother."]


def test_memory_by_voice(douglas: Any) -> None:
    douglas.agent.run_task("Remember that my sister's birthday is on May 3rd")
    douglas.agent.run_task("What do you know about me?")
    assert "sister has her birthday" in douglas.mind.systems[-1]
    douglas.agent.run_task("Forget about my sister")
    assert "Forgotten" in douglas.spoken[-1] and "sister" not in douglas.agent.talk.facts.text()


def test_the_voice_can_be_changed(douglas: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("TTS_VOICE", "TTS_LANG"):
        monkeypatch.setattr(config, name, getattr(config, name))
    monkeypatch.setattr(config, "VOICE_FILE", douglas.tmp / "voice.txt")
    douglas.agent.run_task("Please use a female voice")
    assert config.TTS_VOICE == "bf_emma" and "British woman" in douglas.spoken[-1]
    monkeypatch.setattr(config, "TTS_VOICE", "bm_george")
    voices.load(douglas.tmp / "voice.txt")
    assert config.TTS_VOICE == "bf_emma"


@pytest.mark.parametrize("said, voice", [("Use a female voice", "emma"), ("change your voice", "daniel"), ("speak like a man", "daniel"),
                                         ("talk to her about the voice recording in the file", None), ("Open the voice recorder", None),
                                         ("I want an American woman's voice", "heart"), ("Use Lewis as your voice", "lewis")])
def test_wished_voices(said: str, voice: str | None) -> None:
    assert voices.wished_voice(said, "george") == voice


def test_a_thought_after_finished_work(douglas: Any) -> None:
    douglas.agent._add_a_thought("sales per city", "Done.")
    assert douglas.spoken == ["Basel leads. Shall I chart it?"] and douglas.agent.talk.asked()
    douglas.agent._busy = True
    douglas.agent._add_a_thought("sales per city", "Done.")
    assert len(douglas.spoken) == 1


def test_questions_during_a_build_wait(douglas: Any) -> None:
    douglas.agent._busy = douglas.agent._building = True
    douglas.agent.steer("Why is the sky blue?")
    assert douglas.agent._backlog and "as soon as this is done" in douglas.spoken[-1] and not INTERRUPT_EVENT.is_set()
    douglas.agent.steer("make the header green")
    assert INTERRUPT_EVENT.is_set()


def test_it_greets_once(douglas: Any) -> None:
    douglas.agent.greet()
    douglas.agent.greet()
    assert douglas.spoken == ["Good afternoon."]


# --- Real voice code with pretend speech ---------------------------------------------------------
def engines(played: list[str]) -> Engines:
    class Out:
        def write(self, data: Any) -> None: ...
        def start(self) -> None: ...
        def stop(self) -> None: ...
        def abort(self) -> None: ...
        def close(self) -> None: ...

    def synthesize(text: str) -> Any:
        played.append(text)
        return np.zeros(240, dtype=np.float32), 24000
    return Engines(lambda frame: 0.0, lambda audio: "", synthesize, lambda rate: Out())


def wait_for(condition: Any) -> bool:
    end = time.monotonic() + 3
    while time.monotonic() < end and not condition():
        time.sleep(0.01)
    return bool(condition())


def test_sentences_are_spoken_in_order_and_counted() -> None:
    played: list[str] = []
    voice = DuplexVoice(engines(played), lambda: None, lambda heard: None)
    voice.start(None)
    voice.say("One. Two. Three.")
    assert wait_for(lambda: not voice.speaking) and played == ["One.", "Two.", "Three."]
    voice.stop()


def test_it_can_speak_while_the_microphone_stays_off() -> None:
    played: list[str] = []
    opened: list[int] = []
    mode = VoiceMode(lambda: None, lambda heard: None, lambda *a: None, lambda: engines(played),
                     lambda feed: opened.append(1))
    mode.start()
    mode.announce("Reminder: tea.")
    assert wait_for(lambda: played == ["Reminder: tea."]) and not opened and not mode.is_open
    mode.stop()


def test_talk_is_streamed_without_a_form() -> None:
    sent: list[Any] = []

    def server(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, text='{"message":{"content":"Hi. "}}\n{"message":{"content":"You."},"done":true}\n')
    got: list[str] = []
    client = VLMClient(transport=httpx.MockTransport(server))
    assert client.converse([{"role": "user", "content": "x"}], lambda: False, got.append) == "Hi. You."
    assert got == ["Hi. ", "You."] and "format" not in sent[0]
