"""From a sentence to steps of the skill book. The model only chooses; code makes sure that nothing is invented."""

import re
from collections.abc import Callable
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from core.skillbook import BOOK, CHAPTERS, PLACES, SCREENS, Ask, Hand, NotInFile, Told, Trouble
from core.vlm_client import VLMClient

Names = Literal[(*BOOK, "nothing")]  # type: ignore[valid-type]


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid")

    skill: Names
    programs: list[Annotated[str, Field(max_length=40)]] = Field(max_length=6)
    where: Literal[("", *PLACES)]  # type: ignore[valid-type]
    screen: Literal[SCREENS]  # type: ignore[valid-type]
    number: int = Field(ge=-1, le=1440)
    text: str = Field(max_length=80)
    folder: Literal["", "downloads", "documents", "desktop", "pictures", "music", "videos"]
    place: str = Field(max_length=100)
    to: str = Field(max_length=100)


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    steps: list[Step] = Field(max_length=10)
    whole_request: bool


_PROMPT = """You turn a request into steps of a fixed book of Windows skills. Choose only skills from the book, in the order of the request; one step for each thing that is asked.
steps: skill: its exact name. programs: the programs meant, as the user names them, in the order they are named; [] for the window in front ("this", "it"). where and screen: only if the user says a place. number: only if the user says one (half is 50, full or maximum 100, never 0; hours in minutes; a week is 7 days), otherwise -1. text: what the skill needs as text, in the user's words, otherwise "". folder: only if the user names it for files. place and to: only where the skill says so, in the user's words, such as "downloads", "Holiday", "Bills in documents" or "usb stick"; otherwise "". For copying and moving, text never holds the folders. "Make a folder X and put Y into it" is new_folder, then move_files with to X.
whole_request: true ONLY if these steps do everything that is asked. false if any part is something else: writing, typing, clicking, drawing or changing something INSIDE a program or document, sorting files into groups by date or kind, changing what is IN files, opening a website, making tables, programs or texts, searching the web, weather, reminders, or plain talk. Then steps may be [].
Questions about what stands in the user's own papers and files (my contract, my insurance, my bill, this PDF, my notes), or about personal facts that a paper of theirs says (my salary, my policy number, when my lease ends), are ask_file; place stays "" if no paper is named. Questions about the world, prices in shops, news or opinions are not.
If JUST READ names a file and the request goes on about it, it is ask_file with place "". A file is found by find_files if words of its NAME are given, by find_by_meaning if it is described.
Nothing is asked that is not said: no extra steps, no better ideas.

THE BOOK:
""" + "\n".join(f"{chapter}\n" + "\n".join(f"- {s.name}: {s.what}. \"{s.say}\"" for s in BOOK.values() if s.chapter == chapter) for chapter in CHAPTERS)

# Words that a request for one of the skills has. Anything else is not even looked at.
_HINT = re.compile(
    r"(?i)\b(?:windows?|screens?|monitors?|side by side|next to|left|right|half|third|corner|arrange|tidy|tile|fan|cascade|maximi[sz]e|minimi[sz]e|full ?(?:size|screen)|fill|restore|put\b.*\b(?:away|back|on|to|in)|"
    r"bring|swap|switch|go to|on top|focus|only leave|desktops?|volume|loud\w*|quiet\w*|turn (?:it |the \w+ )?(?:up|down|off|on)|(?:un)?mute\w*|sound|silence|music|song|track|play|pause|bright\w*|dim\w*|dark\w*|light mode|"
    r"taskbar|folder|downloads?|recycle bin|trash|files?|pictures?|photos?|pdfs?|videos?|screenshot|extensions?|endings?|hidden|duplicates?|copy|copies|move|rename|call(?:ed)?|delete|remove|zip\w*|unzip|unpack|pack|usb|create|make|new folder|open|close|quit|kill|force|end|frozen|freez\w*|hangs?|stuck|slow\w*|laggy|"
    r"processor|cpu|memory|ram|startup|starts?|installed|do i have|space|disk|drive|storage|full|clean\w*|temporary|internet|online|wi-?fi|network|connected|ip|dns|printers?|print with|battery|lock|sleep|shut|restart|reboot|"
    r"sign (?:me )?out|log (?:me )?(?:off|out)|cancel the|what pc|my pc|this pc|computer|graphics card|windows version|been on|update|crash\w*|problems?|wrong with|healthy|check|shortcuts?|keys? for|settings?|device manager|"
    r"control panel|clipboard|emoji|scene|setup|layout|remember this|put it back|undo that|as it was|show me|use(?:s|d|ing)?|eats?|takes?|biggest|largest|newest|last|sum(?:mari[sz]e| up)|summary|differ\w*|where (?:is|are|did|do i have)|compare|offers?|letters?|reports?|contracts?|invoices?|bills?|receipts?|notes?|papers?|scans?|by topic)\b")
# Questions and wishes about something of one's own can mean a file; "I like my job" cannot.
_OWN = re.compile(r"(?i)^\W*(?:(?:and|so|ok|douglas|please|hey)\W+)*(?:what|how|when|where|which|who|why|does|do|did|is|are|was|can|could|am|may|must|until|tell me|show|find|open|explain|sum|compare|copy|move|give)\b.*\b(?:my|this|these|our|do i|did i|am i|have i|must i|may i|can i|i have to)\b")
_ANY = re.compile(r"(?i)\b(?:this|it|that|here|window|current|active)\b")
_NUMBERS = {"half": 50, "full": 100, "maximum": 100, "max": 100, "never": 0, "zero": 0, "off": 0, "five": 5, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
            "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100, "one": 1, "two": 2, "three": 3, "four": 4, "six": 6, "seven": 7, "eight": 8, "nine": 9, "quarter": 25,
            "today": 1, "week": 7, "month": 31, "year": 366, "hour": 60, "yesterday": 2}
_READING = ("ask_file", "summarize_file", "compare_files", "find_by_meaning", "open_document", "tidy_folder", "name_files")
_FILES = ("new_folder", "copy_files", "move_files", "rename_file", "delete_files", "zip_files", "unzip", "folder_size")
_SMALL = frozenset("the and all files file folder folders selected these this here usb stick from into called".split())
# What cannot be undone needs its own clear word, whatever the model thinks.
_CLEAR = {"shut_down": r"shut\b.*\bdown|(?:turn|switch|power)\b.*\boff\b.*\b(?:pc|computer|machine)|power off", "restart": r"restart|reboot", "sign_out": r"sign\b.*\bout|log\b.*\b(?:off|out)",
          "empty_bin": r"(?:empty|clear|clean)\b.*\b(?:bin|trash)", "force_close": r"force|kill|frozen|froze|freez|hang|hung|not respond|doesn'?t (?:respond|react)|stuck|end\b", "sleep": r"sleep|standby|suspend",
          "clean_temporary": r"clean|temp|junk|rubbish|free up", "restart_taskbar": r"taskbar|explorer|start menu", "show_thoughts": r"thought|think|thinking|reason|step|why|how did you", "lock": r"\block\b", "close_program": r"close|quit|exit|shut", "forget_scene": r"forget|delete|remove",
          "close_desktop": r"close|remove|delete", "delete_files": r"delete|remove|throw|bin|trash|get rid", "open_newest": r"(?=.*\b(?:open|show|start)\b).*\b(?:last|latest|newest|recent\w*|just|download\w*)\b", "hungriest_programs": r"\b(?:eat|us|tak|need|hog|full|fill)\w*\b.*\b(?:memory|ram)|(?:memory|ram)\b.*\b(?:used?|full|usage|eaten)", "newest_files": r"file|download|document|picture|photo"}


def steps_for(vlm: VLMClient, goal: str, stop: Callable[[], bool], just_read: str = "") -> list[tuple[str, Ask]] | None:
    """The steps for a request, or None if the book does not cover all of it for certain."""
    if not (_HINT.search(goal) or _OWN.search(goal) or just_read) or len(goal) > 400:
        return None
    plan = vlm.ask(Plan, _PROMPT, (f"JUST READ: {just_read}\n" if just_read else "") + f"REQUEST: {goal}", stop)
    if plan is None or not plan.whole_request or not plan.steps:
        return None
    found = []
    for step in plan.steps:
        step = mended(step, goal)
        if just_read and step.place and step.place.lower() in just_read.lower() and step.place.lower() not in goal.lower():
            step = step.model_copy(update={"place": ""})  # the file that is being talked about needs no name
        if just_read and step.skill == "compare_files" and step.to and all(name.lower() in just_read.lower() for name in (step.text, step.to)) and not re.match(r"(?i)\W*compare", goal):
            step = step.model_copy(update={"skill": "ask_file", "place": "", "to": ""})  # a question about both, just read
        if step.skill == "ask_file" and len(plan.steps) == 1:
            step = step.model_copy(update={"text": goal[:80]})
        if step.skill == "nothing" or doubt(step, goal):
            return None
        if step.skill == "ask_file" and len(plan.steps) == 1:
            step = step.model_copy(update={"text": goal})  # the user's own words are the best question
        found.append((step.skill, Ask([p for p in step.programs if p.strip()], step.where, step.screen, step.number, step.text, step.folder, step.place, step.to)))
    return found


def mended(step: Step, goal: str) -> Step:
    """Two things the model mixes up, put right from the words themselves."""
    change: dict[str, str] = {}
    if step.where in ("left", "right") and not step.screen and step.programs:  # "on the left screen" is no half
        near = re.search(rf"(?i){re.escape(step.programs[0])}\b[^,.;]*?\b(left|right)(?:[- ]hand)?(?: (?:screen|monitor))?\b", goal)
        if near and re.search(rf"(?i)\b{step.where}(?:[- ]hand)? (?:screen|monitor)\b", goal):
            change = {"where": "whole screen", "screen": f"{step.where} screen"}
    if not step.text.strip() and step.skill in BOOK and BOOK[step.skill].needs == "text":
        change["text"] = step.folder or (step.place if step.skill == "open_folder" else "") or (goal if step.skill in ("windows_tool", "settings_page", "quick_panel", "shortcut", "default_printer") else "")
    if step.skill == "compare_files" and not step.text.strip():
        change["text"] = goal
    if step.skill == "tidy_folder":  # how it shall be sorted stands in the user's own words
        change["text"] = goal
    return step.model_copy(update=change) if change else step


def doubt(step: Step, goal: str) -> str:
    """Why a step must not be done: something in it was never said."""
    said, needs = goal.lower(), BOOK[step.skill].needs
    if step.skill == "tidy_folder" and not re.search(r"\b(?:in|into|make|create|with)\b[^.]*\b(?:sub)?folders\b|\borgani[sz]e\b", said) and re.search(r"\bby (?:the |file |their )*(?:date|day|month|year|size|name|type|ending|extension|kind)\b", said):
        return "that is an order by facts, not by meaning"
    clear = _CLEAR.get(step.skill)
    if clear and not re.search(clear, said):
        return "it is not clearly asked for"
    for program in step.programs:
        words = re.findall(r"\w{2,}", program.lower())
        if words and not _ANY.fullmatch(program) and not any(word in said for word in words):
            return f"{program} was not named"
    if needs == "program" and not step.programs and step.skill in ("put", "one_big_rest_small", "switch_to", "force_close", "is_it_installed", "startup_off", "startup_on") and not _ANY.search(goal):
        return "no program was named"
    if needs == "number" and step.number < 0:
        return "no number was said"
    if step.number >= 0:
        digits = {int(n) for n in re.findall(r"\d+", said)} | {value for word, value in _NUMBERS.items() if re.search(rf"\b{word}s?\b", said)}
        if step.number not in digits | {d * 60 for d in digits} | {d * 7 for d in digits} | {d * 30 for d in digits} | {d * 31 for d in digits}:
            return f"{step.number} was not said"
    for told in (step.place, step.to, step.text if step.skill in _FILES or step.skill in ("find_by_meaning", "open_document") else ""):
        lost = [word for word in re.findall(r"\w+", told.lower()) if len(word) > 2 and word not in said and word.rstrip("s") not in said and word not in _SMALL]
        if lost:
            return f"{lost[0]} was not said"
    if step.skill in ("copy_files", "move_files", "rename_file") and not step.to.strip():
        return "it was not said where to"
    if needs == "text" and not step.text.strip() and step.skill not in ("find_files", "save_scene", "start_scene", "tidy_folder"):
        return "the text is missing"
    return ""


def do_all(hand: Hand, steps: list[tuple[str, Ask]], say: Callable[[str], None] = lambda text: None) -> tuple[Told, str]:
    """One step after the other. What was done, and what did not work; the rest is still done."""
    done: list[Told] = []
    problems: list[str] = []
    broken = False  # what follows with files could rest on what has just failed
    for name, ask in steps:
        if hand.stop():
            break
        if broken and name in _FILES:
            problems.append(f"So I did not go on with: {BOOK[name].what.split(' (')[0]}")
            continue
        if len(steps) > 1:
            say(BOOK[name].what.split(" (")[0].split(":")[0].capitalize())
        try:
            done.append(BOOK[name].do(hand, ask))
        except NotInFile:
            if len(steps) == 1:
                raise
            problems.append("The file does not say that")
        except Trouble as error:
            problems.append(str(error))
            broken = broken or name in _FILES and "There is already something called" not in str(error)
        except OSError:
            broken = broken or name in _FILES
            problems.append(f"Windows did not allow that: {BOOK[name].what.split(' (')[0].split(':')[0]}")
    texts = [told.text.rstrip(".") for told in done if told.text]
    rows = [row for told in done for row in told.rows][:7]
    return Told(". ".join(texts), rows, any(told.aloud for told in done)), ". ".join(problems)
