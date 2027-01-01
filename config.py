"""Central configuration. Importing this module enforces offline mode."""

import os
import platform
from pathlib import Path
from typing import Final, Literal

# --- Offline enforcement (runs at import time) -----------------------------
OFFLINE_ENV: Final[dict[str, str]] = {
    "HF_HUB_OFFLINE": "1",
    "TRANSFORMERS_OFFLINE": "1",
    "HF_HUB_DISABLE_TELEMETRY": "1",
    "DO_NOT_TRACK": "1",
}
os.environ.update(OFFLINE_ENV)

# --- Host OS ----------------------------------------------------------------
OSName = Literal["Windows", "Linux"]


def detect_os() -> OSName:
    name = platform.system()
    if name == "Windows":
        return "Windows"
    if name == "Linux":
        return "Linux"
    raise RuntimeError(f"Unsupported operating system: {name}")


HOST_OS: Final[OSName] = detect_os()
IS_WINDOWS: Final[bool] = HOST_OS == "Windows"

# --- Paths ------------------------------------------------------------------
ROOT: Final[Path] = Path(__file__).resolve().parent
MODELS_DIR: Final[Path] = ROOT / "models"
WORKSPACE_DIR: Final[Path] = ROOT / "workspace"
GUIDES_DIR: Final[Path] = ROOT / "guides"
ABOUT_ME: Final[Path] = WORKSPACE_DIR / "about me.txt"  # facts about you for letters, if you like
MEMORY_DB: Final[Path] = ROOT / "memory.db"
WHISPER_DIR: Final[Path] = MODELS_DIR / "faster-whisper-small.en"
KOKORO_MODEL: Final[Path] = MODELS_DIR / "kokoro-v1.0.onnx"
KOKORO_VOICES: Final[Path] = MODELS_DIR / "voices-v1.0.bin"

# --- Vision-language model (GPU) --------------------------------------------
OLLAMA_URL: Final[str] = "http://127.0.0.1:11434"
# Who thinks: "muse" (BUILD_MODEL below) does everything. "holo4" (VLM_MODEL below) is the Douglas of before.
BRAIN: Final[str] = "muse"
THINK_TOKENS: Final[int] = 500  # Muse only: longest thinking before a step on the screen
# The smaller alternative is "qwen3-vl:8b-instruct-q8_0": it leaves 4 GB of the graphics memory
# free, but plans and judges less well.
VLM_MODEL: Final[str] = "holo4:35b-a3b-q4"  # 21.3 GB, partly in normal memory by design
VLM_PARTLY_ON_CPU: Final[bool] = True  # expected for this model, so not worth a warning
# Models that can think first, such as Holo4, answer three times slower when they do.
VLM_THINK: Final[bool | None] = False  # None leaves it to the model
VLM_CAN_THINK: Final[bool] = False  # writing got better and six times faster without it
NUM_CTX: Final[int] = 8192  # about 0.6 GB of KV cache at q8_0
TEXT_TOKENS: Final[int] = 4200  # longest text written in one go, about six pages
MAX_OUTPUT_TOKENS: Final[int] = 2400  # a detailed plan or drawing needs them
KEEP_ALIVE: Final[str] = "30m"
KEEP_ALIVE_S: Final[float] = 30 * 60.0
VRAM_LIMIT_GB: Final[float] = 14.5
VLM_TIMEOUT_S: Final[float] = 120.0  # first call includes loading the model
HISTORY_LIMIT: Final[int] = 10
MEMORY_TOP_K: Final[int] = 2
GUIDE_LIMIT: Final[int] = 2
GUIDE_MAX_CHARS: Final[int] = 1500

# --- Building things ----------------------------------------------------------
# Files, tables, documents and small programs are made by a program that this model writes. It is loaded
# only for such a job, because it does not fit on the graphics card together with the one above.
BUILD_MODE: Final[bool] = True  # False brings back the Douglas of before
BUILD_MODEL: Final[str] = "hf.co/ISTA-DASLab/Muse-Glimmer-1.5-30B-GSQ-RCO-GGUF:IQ3_XXS"
BUILD_THINKING: Final[int] = 8  # 8 little, 32 medium, 256 much; more was slower and not better
BUILD_CTX: Final[int] = 16384
BUILD_TOKENS: Final[int] = 9000
BUILD_KEEP_ALIVE: Final[str] = "5m"
BUILD_FIRST: Final[int] = 2  # programs written independently; if their results agree, that is enough ...
BUILD_MOST: Final[int] = 3  # ... otherwise up to so many
BUILD_RUN_S: Final[float] = 20.0  # longest run of such a program
BUILD_FILES: Final[int] = 400  # input files copied for one job at most
BUILD_BYTES: Final[int] = 300_000_000
JOBS_DIR: Final[Path] = ROOT / "jobs"  # programs that worked, used again for the same job

# --- Skilled work ------------------------------------------------------------
GOOD_SCORE: Final[int] = 5  # of 10, from a strict reviewer; good examples got 5 to 10, bad ones 1 to 3
PRACTICE_STEPS: Final[int] = 12  # steps per attempt when Douglas teaches itself something
PRACTICE_TRIES: Final[int] = 3
PAINT_COLOURS_MIXED: Final[int] = 16  # for a painting, if Douglas knows how to mix them
GOOD_LIKENESS: Final[float] = 0.6  # how well a painting must match the picture it was made from
GOOD_TEXT: Final[int] = 7  # a text is inserted without a warning from this mark on
DRAFTS: Final[int] = 4  # how often a text is written anew before the best version is taken
REVIEW_ROUNDS: Final[int] = 3  # how often the work is judged and improved before Douglas gives up
SKILLED_STEPS: Final[int] = 60  # steps allowed for such a task instead of MAX_STEPS

# --- Learning about apps ----------------------------------------------------
APP_MAP_SIZE: Final[int] = 600  # commands kept per program, read from its menus and ribbon
APP_MAP_DAYS: Final[int] = 60  # then they are read again, as programs get updated
# The only feature that causes internet traffic, always through a Chrome guest
# window and only after the user approves the exact search words. False = never.
ALLOW_WEB_LEARNING: Final[bool] = True
# When Douglas is stuck it looks up by itself how to do the missing step. True: it shows the search words
# and waits for your yes. False: it searches at once and only shows the words.
ASK_BEFORE_SEARCH: Final[bool] = False
SEARCH_URL: Final[str] = "https://duckduckgo.com/?q="
REFERENCE_URL: Final[str] = "https://en.wikipedia.org/wiki/"  # pictures to draw from, by Chrome
PAGES_PER_SEARCH: Final[int] = 3
PARTS_PER_PAGE: Final[int] = 2  # of a long page, those that fit the topic best
STUDY_TOPICS: Final[int] = 6  # searched when you say "study <program>"
PAGE_TIMEOUT_S: Final[float] = 12.0
PAGE_MAX_CHARS: Final[int] = 60_000
PAGE_PART_CHARS: Final[int] = 9000  # what fits in the model's context
MAX_NEW_FACTS: Final[int] = 60
NOTES_DIR: Final[Path] = ROOT / "knowledge"  # learned notes as text, for you to read
KNOWLEDGE_LIMIT: Final[int] = 14
REVIEW_TIMEOUT_S: Final[float] = 180.0

# Complete manuals, downloaded by an invisible Chrome with an empty profile after your approval.
MANUALS_DB: Final[Path] = ROOT / "manuals.db"
MANUALS_DIR: Final[Path] = ROOT / "manuals"  # put manuals you saved yourself in here
MANUAL_PAGES: Final[int] = 600
MANUAL_TIME_S: Final[float] = 900.0
MANUAL_PARALLEL: Final[int] = 4  # pages at the same time; more would be impolite to the site
MANUAL_PAGE_BYTES: Final[int] = 3_000_000

# Collecting current items from the web, such as postings, products or events.
RESEARCH_PARALLEL: Final[int] = 8
RESEARCH_LISTS: Final[int] = 10  # list pages read
RESEARCH_PER_LIST: Final[int] = 25
RESEARCH_ITEMS: Final[int] = 60
RESEARCH_ENOUGH: Final[int] = 15  # with fewer results Douglas reads a second round of sites
RESEARCH_BATCH: Final[int] = 5  # items judged in one answer

# --- Screen -----------------------------------------------------------------
VLM_MAX_SIZE: Final[tuple[int, int]] = (1280, 720)
MAX_TAGS: Final[int] = 80
MAX_TEXTS: Final[int] = 20  # plain texts of the window listed for the model
DONE_CHECKS: Final[int] = 2  # how often a claimed "done" may be questioned per task
MAX_CHANGES: Final[int] = 6  # changes reported after each step

# --- Agent loop -------------------------------------------------------------
MAX_STEPS: Final[int] = 25
MAX_ACTIONS_PER_CHUNK: Final[int] = 24
MAX_NEXT_STEPS: Final[int] = 6  # planned for a dialog or page that is about to open
NEXT_PATIENCE_S: Final[float] = 0.4  # longest wait for each of these steps to be written
PASTE_FROM: Final[int] = 200  # longer texts go in as one piece instead of key by key
SHOW_MARKS: Final[bool] = False  # draw boxes around controls and a ring around clicks, to find errors
PRESS_S: Final[float] = 0.008  # how long the mouse button stays down
TASKBAR_CACHE_S: Final[float] = 10.0
DRAWN_PIXELS: Final[int] = 60  # smaller changes are a blinking cursor
RECENT_TASKS: Final[int] = 3  # remembered while Douglas runs, never written to disk
RECENT_S: Final[float] = 1800.0
GIVEN_S: Final[float] = 900.0  # how long "it" can still mean a file or picture that was handed over
STRUGGLE_TURNS: Final[int] = 5  # after so many looks Douglas asks itself how an expert would do it
LEARN_WHILE_AWAY: Final[bool] = True  # study the programs you use while nobody is at the PC
AWAY_S: Final[float] = 240.0
AWAY_TRIES: Final[int] = 2  # so often a program is begun by itself; after that only if the user says "learn ..."
AWAY_PAUSE_H: Final[float] = 20.0  # at most one program in this time, whatever came of it
NO_MANUAL_DAYS: Final[int] = 60  # so long it is remembered that a program has no official manual online
AWAY_TOPICS: Final[int] = 14
DEEP_PAGES: Final[int] = 4  # pages read per topic when a program has no official manual
DEEP_VIDEOS: Final[int] = 12  # videos whose every word is read then; with a manual only DEEP_VIDEOS_BESIDE
DEEP_VIDEOS_BESIDE: Final[int] = 3
DEEP_FACTS: Final[int] = 200  # notes kept from one thorough study
PRACTICE_PAGE: Final[str] = "https://en.wikipedia.org/wiki/Bicycle"  # shown while helpers for a browser are tried out
SETTLE_S: Final[float] = 0.25  # longest wait for the screen to come to rest; usually far less
EFFECT_TIMEOUT_S: Final[float] = 0.8  # how long a step may take to show a result
LAUNCH_TIMEOUT_S: Final[float] = 5.0  # the same for a taskbar click, as apps open slowly
APP_START_TIMEOUT_S: Final[float] = 12.0  # until the window of a started app shows
LOOP_REPEATS: Final[int] = 2  # stop at the third identical try on an identical screen
LOOP_SEEN_SCREENS: Final[int] = 6  # stop after this many turns without a new screen
LOOP_WINDOW: Final[int] = 8  # of this many recent turns ...
LOOP_FAILURES: Final[int] = 4  # ... this many without effect also mean it is stuck
UNCHANGED_WAIT_S: Final[float] = 10.0  # wait for a screen change before asking again
UNCHANGED_CELLS: Final[int] = 6  # ignores a blinking caret (of 320x180 cells)
CORRECTION_WAIT_S: Final[float] = 12.0

# --- Audio (CPU) ------------------------------------------------------------
MIC_RATE: Final[int] = 16_000
FRAME_SAMPLES: Final[int] = 512  # 32 ms at 16 kHz
STT_THREADS: Final[int] = 4  # of 8 physical cores; a draft and the final text may overlap
# Calm British voices: bm_george, bm_lewis, bm_daniel, bm_fable, bf_emma. American: af_heart, am_michael.
TTS_VOICE: Final[str] = "bm_george"
TTS_LANG: Final[str] = "en-gb"  # "en-us" for the American voices
TTS_SPEED: Final[float] = 1.05

# Conversation
TALK: Final[bool] = True  # answers questions, chats, reminds and remembers. False: only does tasks
ASSISTANT_NAME: Final[str] = "Douglas"
TALK_TURNS: Final[int] = 16  # sentences of the conversation it still knows, in memory only
TALK_TOKENS: Final[int] = 400
SPEAK_WHEN_CLOSED: Final[bool] = True  # answers and reminders are spoken also while the microphone is off
REMARKS: Final[bool] = True  # after finished work, sometimes a thought or a suggestion of its own
GREET_AFTER_S: Final[float] = 4 * 3600.0  # a greeting when you first talk to it, and after such a break
VOICE_FILE: Final[Path] = ROOT / "voice.txt"  # the voice you chose by saying so
REMINDERS_FILE: Final[Path] = ROOT / "reminders.json"
MISHAPS_FILE: Final[Path] = ROOT / "problems.txt"  # what went wrong and where in the program, without your words
READ_FILES_OK: Final[Path] = ROOT / "may_read_files.txt"  # exists once you have allowed Douglas to read your documents
SCENES_FILE: Final[Path] = ROOT / "scenes.json"  # which programs belong together and where; no window titles
SERVICES_FILE: Final[Path] = ROOT / "services.json"  # which of the four data services you have allowed
SCOUTED_FILE: Final[Path] = ROOT / "services_found.json"  # services Douglas found itself, which passed its rules and your yes
WATCHES_FILE: Final[Path] = ROOT / "watches.json"  # searches that Douglas repeats because you asked for it
WATCH_AWAY_S: Final[float] = 120.0  # they need the browser, so they run while nobody uses the PC ...
WATCH_RETRY_H: Final[float] = 2.0  # ... and are tried again after this time if it did not work

# Voice mode, opened by a click on the island or the hotkey. The microphone is off otherwise.
VOICE_HOTKEY: Final[tuple[int, int]] = (0x4002, 0x20)  # Ctrl (no repeat) + Space
LISTEN_WHEN_ASKING: Final[bool] = True  # once you have talked to Douglas, the microphone opens when it asks you something
VOICE_IDLE_S: Final[float] = 45.0  # voice mode closes after this long without speech
ISLAND_SCALE: Final[float] = 1.0  # size of the island on top of the Windows scaling

# Whisper sometimes splits or misspells the name, hence the alternatives.
WAKE_WORDS: Final[tuple[str, ...]] = ("douglas", "douglass", "duglas", "dougless")
WAKE_FOLLOW_UP_S: Final[float] = 8.0  # time to state the goal after a bare "Douglas"

# --- Live control -----------------------------------------------------------
HANDS_ON_PIXELS: Final[int] = 60  # a real movement of your mouse pauses Douglas ...
HANDS_OFF_S: Final[float] = 2.5  # ... which goes on after this long without your hand
HEAD_START_S: Final[float] = 8.0  # longest wait for a program opened while you were talking
SPEECH_HOLD_S: Final[float] = 12.0  # longest pause for something that turns out to be no speech

# --- Safety -----------------------------------------------------------------
DOUBLE_ESC_WINDOW_S: Final[float] = 0.4
MAX_QUESTIONS: Final[int] = 3  # how often Douglas may ask you something per task
QUICK_ANSWER_S: Final[float] = 25.0  # then Douglas starts with its own suggestion
BOARD_WAIT_S: Final[float] = 600.0  # how long it waits after the last touch of a plan in the window
ANSWER_TIMEOUT_S: Final[float] = 60.0  # how long it listens for a spoken answer
CONFIRM_TIMEOUT_S: Final[float] = 30.0
CONFIRM_ARM_DELAY_S: Final[float] = 0.6
CONFIRM_PHRASE: Final[str] = "confirm action"
CORNER_MARGIN_PX: Final[int] = 2
SHELL_TIMEOUT_S: Final[float] = 30.0
MAX_FILE_BYTES: Final[int] = 64 * 1024
MAX_TOOL_OUTPUT_CHARS: Final[int] = 2000
READ_ENTRIES: Final[int] = 24  # list entries read before a whole list is sorted ...
READ_CHARS: Final[int] = 3600  # ... and how much of their text the model gets in total

# English terms from the spec plus the German labels a German Windows shows.
HIGH_RISK_PATTERNS: Final[tuple[str, ...]] = (
    r"delet(?:e|es|ed|ing)", r"remov(?:e|es|ed|ing)", r"eras(?:e|es|ing)",
    r"unlink", r"wipe", r"shred",
    r"empty (?:recycle bin|trash)", r"(?:un)?install",
    r"pay(?:ment|ing)?", r"purchas(?:e|es|ing)", r"buy",
    r"checkout", r"place order", r"order now",
    r"send(?:s|ing)?", r"transfer(?:s|ring)?", r"submit(?:s|ting)?",
    r"format(?:s|ting)?",
    r"\w*lösch(?:en|e|t|ung)", r"entfern(?:en|e|t|ung)",
    r"(?:de)?installier(?:en|e|t)", r"papierkorb leeren",
    r"\w*senden", r"sende", r"abschicken",
    r"\w*zahlen", r"zahlung(?:en)?", r"kauf(?:en)?", r"bestellen",
    r"überweis(?:en|e|ung)", r"übertragen", r"formatier(?:en|e|t|ung)",
)

# Commands that are also ordinary words, such as the Italian "del": risky only on their own or
# followed by a file or option.
HIGH_RISK_COMMANDS: Final[tuple[str, ...]] = (r"rm", r"rmdir", r"rd", r"del")

# In a list these are risky anywhere. The other terms count only where they begin the entry, so
# that "Send now" asks first, but selecting an email called "Bank: unusual payment" does not.
ALWAYS_RISKY_PATTERNS: Final[tuple[str, ...]] = (
    r"delet(?:e|es|ed|ing)", r"remov(?:e|es|ed|ing)", r"eras(?:e|es|ing)", r"wipe", r"shred",
    r"empty (?:recycle bin|trash)", r"(?:un)install", r"\w*lösch(?:en|e|t|ung)",
    r"entfern(?:en|e|t|ung)", r"papierkorb leeren",
)

# Buttons that order or book something: pressing one twice could do it twice.
ONCE_ONLY_BUTTONS: Final[str] = (
    r"^(?:reserve|book|order|place|buy|purchase|pay|check ?out|submit|send|donate|transfer|"
    r"complete (?:order|booking|purchase))\b")

# Key combinations that delete, send, close or launch without a visible label.
HIGH_RISK_KEYS: Final[frozenset[frozenset[str]]] = frozenset({
    frozenset({"delete"}),
    frozenset({"shift", "delete"}), frozenset({"ctrl", "delete"}),
    frozenset({"ctrl", "d"}), frozenset({"ctrl", "enter"}),
    frozenset({"alt", "s"}), frozenset({"alt", "f4"}),
    frozenset({"win", "r"}), frozenset({"win", "x"}),
})

# In these programs Enter sends a message, or typed text is a command.
MESSAGING_PROCESSES: Final[frozenset[str]] = frozenset({
    "slack", "discord", "teams", "ms-teams", "whatsapp", "whatsapp.root",
    "telegram", "signal", "outlook", "olk", "thunderbird", "skype",
})
TERMINAL_PROCESSES: Final[frozenset[str]] = frozenset({
    "cmd", "powershell", "pwsh", "windowsterminal", "conhost", "openconsole",
    "wezterm-gui", "alacritty", "mintty", "gnome-terminal-server", "konsole",
    "xterm", "kitty",
})

# Starting one of these asks first: they run commands or change the system.
SENSITIVE_APPS: Final[str] = (
    r"powershell|terminal|command|prompt|eingabeaufforderung|\bcmd\b|\bwsl\b|ubuntu|debian|bash|"
    r"registry|registrierung|regedit|python|\bidle\b|\bgit\b")

# --- Privacy ----------------------------------------------------------------
BLOCKED_WINDOW_TITLES: list[str] = [
    "1Password", "Bitwarden", "KeePass", "Bank", "Wallet", "Private",
    "Incognito", ".env",
    "Inkognito", "Privater Modus",  # German browser titles
]

# --- Shell sandbox ----------------------------------------------------------
# Refused outright, even with confirmation. Interpreters would sidestep every
# other check; network tools would sidestep the air-gap (child processes are
# not covered by core/airgap.py).
DENIED_EXECUTABLES: Final[frozenset[str]] = frozenset({
    "cmd", "command", "powershell", "pwsh", "powershell_ise", "bash", "sh",
    "zsh", "dash", "fish", "wsl", "wt", "wscript", "cscript", "mshta",
    "rundll32", "regsvr32", "msbuild", "installutil", "wmic", "forfiles",
    "env", "sudo", "runas", "python", "python3", "pythonw", "py", "pyw",
    "node", "deno", "bun", "perl", "ruby", "php", "java", "javaw", "curl",
    "wget", "ssh", "scp", "sftp", "ftp", "tftp", "telnet", "nc", "ncat",
    "netcat", "socat", "ping", "nslookup", "tracert", "traceroute",
    "certutil", "bitsadmin", "git", "gh", "pip", "npm", "npx", "winget",
    "choco", "scoop", "apt", "msiexec", "net", "net1", "netsh", "reg",
    "regedit", "schtasks", "at", "sc", "chrome", "msedge", "firefox",
    "brave", "opera", "vivaldi", "ollama", "xargs", "awk", "busybox", "dig",
    "host", "rsync",
})
# write_file may not create anything the OS would execute on double-click.
DENIED_EXTENSIONS: Final[frozenset[str]] = frozenset({
    ".bat", ".cmd", ".com", ".exe", ".ps1", ".psm1", ".vbs", ".vbe", ".js",
    ".jse", ".wsf", ".wsh", ".hta", ".msi", ".scr", ".lnk", ".url", ".reg",
    ".dll", ".cpl", ".sh", ".desktop", ".py", ".pyw",
})
