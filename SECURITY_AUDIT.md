# Security audit

Date: 2026-12-30. Platform tested: Windows 11 Pro, Python 3.12.

## Ports

| Process | Address | Direction |
|---|---|---|
| Douglas | none | Douglas opens no listening port |
| Douglas | `127.0.0.1:11434` | outgoing, to Ollama |
| Ollama (installed by you) | `127.0.0.1:11434` | listening, set by `OLLAMA_HOST` |
| Tests only | `127.0.0.1`, random port | temporary fake server |

`127.0.0.1:9` also appears in `core/executor.py`. It is a deliberately dead proxy address given to
child processes.

## Files

| File | Purpose |
|---|---|
| `main.py` | Entry point and agent loop; its first line activates the air-gap |
| `config.py` | Settings, offline variables, risk words, blocklists |
| `core/airgap.py` | Blocks every non-loopback connection and DNS lookup |
| `core/privacy_guard.py` | Blocked windows, metadata removal, redaction, secret scrubbing |
| `core/files.py` | Moves and copies files between the folder open in Explorer and its subfolders. Does not read contents, never replaces a file, refuses system folders and Douglas's own, can be undone in Explorer. Runs without a confirmation |
| `douglas.pyw`, `core/startup.py` | Start from the desktop icon: runs `main.py` with the firewalled `python.exe`, allows one Douglas at a time, starts `ollama serve` on 127.0.0.1 with the cloud off if nothing answers |
| `core/app_map.py`, `core/expert.py` | Reads a program's menus and ribbon without pressing anything, stores command names locally, plans with them. Running a command passes the same risk checks as a click |
| `core/manuals.py` | Downloads a manual through headless Chrome with a temporary profile, only from the site the user approved; https only, robots.txt followed, refusals respected, text only. Scripts of the page run inside Chrome's sandbox. The text is reference for the model, and advice drawn from it is dropped if it looks manipulated |
| `core/craft.py` | Decides whether a task needs skill, plans it and reviews the result with the local model |
| `core/reference.py` | Gets one picture from Wikipedia through headless Chrome with a temporary profile, after approval; only `wikimedia.org` pictures, which Chrome renders and Douglas sees as a screenshot |
| `core/practice.py` | Self-teaching: stores proven steps by control names, never code. Repeating them passes the same checks as any step. During practice every step that needs a confirmation is refused |
| `core/control.py` | Live control. Listens to mouse movement only to notice the user's hand; positions are not stored |
| `core/research.py`, `core/report_table.py` | Reads public pages through headless Chrome with an empty profile, https only; follows robots.txt and refusals. A request for web data is the permission to search; the search words are shown |
| `core/sheets.py`, `core/worddoc.py` | Write new Office files by hand. Web texts are stored as text, never as formulas; only https links |
| `core/orders.py`, `core/writing.py` | Understand an order, ask for facts, write and check texts with the local model |
| `core/live_answer.py` | Steps run while the answer is still being written. The status is written first: with ask, needs_confirmation, done or error nothing starts early. Every step passes the same checks as before |
| `core/foresight.py` | Steps planned for a dialog run only on new controls with exactly the expected name; never on risky labels and never after an error message |
| Drafts of speech (`audio/duplex_voice.py`) | Kept in memory only. A draft can do one thing: open a named program that needs no consent |
| `core/pointing.py`, `core/shapes.py`, `core/instant.py` | Turn what the model points at into ordinary checked steps. Instant commands contain nothing that closes, deletes or sends |
| `core/route.py`, `core/windows_pages.py` | Open a page of the Windows settings from a fixed list; pages about security, accounts, privacy and recovery are not in it |
| `core/recent.py` | The last 3 requests, in memory only |
| `core/away.py` | Studies programs while nobody is at the PC (`LEARN_WHILE_AWAY`), without asking each time. Online go only the program's name and topics; pages are read as in the normal study |
| `core/safety.py` | Kill switch, risk classifier, confirmation gate, corner failsafe |
| `core/screen_som.py` | Capture, accessibility tree, numbered badges |
| `core/vlm_client.py` | Strict action schema and the loopback Ollama client |
| `core/executor.py` | Runs actions; file and shell sandbox |
| `core/guides.py`, `guides/*.md` | How-to notes for apps, read from disk only; the file tools cannot change them |
| `core/apps.py` | Finds an installed app by name; web links, documents and scripts are never opened |
| `core/drawing.py` | Turns planned shapes into mouse strokes inside the canvas |
| `core/loop_guard.py` | Stops a task that goes round in circles |
| `core/browser.py` | Reads manual pages through a Chrome guest window |
| `core/learner.py` | Learning flow, note checking and the store of learned notes |
| `core/memory.py` | SQLite store of successful action sequences |
| `audio/duplex_voice.py` | Speech detection, recognition, synthesis, interruption |
| `ui/overlay.py` | Click-through rings and badges, and access to the island |
| `ui/island.py` | The island window. Approves a risky step only on a click that Windows reports as coming from a device; left out of screen captures |
| `ui/stage.py`, `ui/paint.py`, `ui/motion.py` | Drawing and animation of the island, no system access |
| `ui/demo.py` | Shows the looks of the island; uses no microphone or model |
| `audio/voice_mode.py` | Opens the microphone only when the user asks, and closes it after 30 s of silence |
| `tests/conftest.py` | Shared fakes |
| `tests/test_airgap.py` | Network lock tests |
| `tests/test_offline_loop.py` | Coordinates, badges, safety, sandbox and full-loop tests |
| `tests/test_privacy_and_memory.py` | Privacy and database tests |
| `tests/test_voice.py` | Interruption and echo tests |
| `tests/test_apps_and_loops.py`, `tests/test_drawing.py` | Opening apps, dragging, loop and drawing tests |
| `tests/test_learning.py` | Consent, address, note-checking and storage tests for learning |
| `tests/test_upgrades.py` | Wake word, step checks, dry run and cloud lockout tests |
| `*/__init__.py` | Empty package markers |
| `requirements.txt`, `pytest.ini`, `.gitignore` | Pinned packages, test and Git settings |
| `SETUP_AND_RUN.md`, `SECURITY_AUDIT.md` | Documentation |
| `models/`, `workspace/` | Your weights; the only folder the file tools can use |
| `core/build/` | Build mode: `coder.py` asks the local model, `engine.py` runs, checks and compares, `guard.py` shuts programs in, `office.py` writes Office files, `shelf.py` keeps good jobs, `jobs.py` finds your files, `windowcheck.py` presses buttons |
| `core/talk.py`, `core/reminders.py`, `core/adviser.py`, `audio/voices.py` | Conversation, reminders, advice with repeated searches, voices |
| `reminders.json`, `watches.json`, `voice.txt` | Your reminders, the searches you asked Douglas to repeat with your wishes for them, the chosen voice. Plain text on this PC |
| `tests/test_talk.py`, `tests/test_adviser.py` | Their tests |
| `jobs/` | Programs that worked, with your request and the column names of the files, no contents |
| `tests/test_build.py` | Build mode tests, including attempts to break out |
| `memory.db` | Created on first run |

## What protects you

| Risk | Protection |
|---|---|
| Data leaving the PC | Python sockets, UDP, DNS and Windows asyncio are blocked, with an audit hook as backstop. Proxy variables and redirects are ignored |
| Ollama cloud features | Douglas refuses to run unless Ollama confirms they are off, and refuses models that run on a remote server |
| Overheard speech | While idle, speech without "Douglas" is dropped. It is never shown, stored or sent to the vision model |
| Typing into the wrong window | A batch stops as soon as another window becomes active |
| Harmful clicks | The label is checked twice: as captured, and live under the pointer before the click |
| Harmful keys | Delete, Ctrl+Enter, Alt+F4, Win+R and similar ask first. So does Enter in terminals, in chat and mail apps, and on a risky button |
| Fake approval | Synthetic keys, the agent's own voice, and speech or keys from before the prompt never count |
| File Explorer address bar | Only full local paths are typed there, because Explorer passes other words to the web browser |
| Password fields | Their content is never read. The model is only told that it is hidden |
| Shell abuse | Every command asks. No shell is used. Shells, interpreters, network tools, URLs and network paths are refused even if approved |
| File access | The file tools of the screen agent: relative paths inside `workspace/` only; links, drive paths, network paths and device names are refused |
| Private windows | Capture stops while a blocked window is active. Visible blocked windows in the background are blacked out |
| Programs written by the model | Read before running: only harmless parts of the standard library may be used. They run in a process of their own that may only touch a temporary folder with copies, with no network, no other programs and a time limit. Original files are only read |
| Results of such programs | They may not be programs themselves or load anything from the internet, and never replace a file. A new program starts only after your yes |
| Conversation | Kept in memory only and gone when Douglas closes. Talking alone cannot do anything on the PC. Only what you ask Douglas to remember is written down, never passwords or card numbers |
| Repeated searches | Only those you chose with "keep watching", at most every six hours, in Chrome's guest mode, while nobody uses the PC |
| Data on disk | No log files. Memory stores no typed text, clipboard, file contents or tool output |

## Learning about apps: the one online feature

Douglas's own network lock stays on. Chrome, a separate program, goes online, and only after you
approve the exact search words.

| Leaves the PC | Never leaves the PC |
|---|---|
| The approved search words (to DuckDuckGo) | Screenshots, your goal, files, clipboard, memory |
| Your IP address, to DuckDuckGo and the pages read | Your accounts, cookies and history (guest window) |

- Pages are only read. Douglas opens public `https` pages, no downloads, and never clicks in them.
- A web page could try to plant false advice. Notes need matching text on the page, notes with
  addresses, commands or password words are dropped, you review the rest, and the model is told
  they are reference only. The confirmation gate still applies to every risky step.
- The model picks the search words. It is told to leave out private details but can make a
  mistake, so **read them before pressing `Y`**.
- `ALLOW_WEB_LEARNING = False` in `config.py` turns this off.

## Known gaps

1. **Child processes and native libraries are outside the Python socket lock.** Use the firewall
   rules in `SETUP_AND_RUN.md`, step 5. Without them, the air-gap covers only Douglas's Python code.
   The rules cover Ollama and Douglas's private Python, not Chrome and not other programs you let it start.
2. **Approved commands run with your user rights.** The `workspace/` limit applies to the file
   tools, not to a program you approve. Read the command before pressing `Y`.
3. **Web chat and web mail.** Enter in a browser tab is only caught if the focused field or button
   has a risky label such as "Send". Desktop chat apps are always caught.
4. **Unlabelled areas.** In games and canvases the only label is the model's own description, which
   could be wrong.
5. **Window titles decide what is private.** A sensitive page with a neutral title is not
   detected. Add your own words to `BLOCKED_WINDOW_TITLES` in `config.py`.
6. **Text on screen can try to instruct the model.** It is told to ignore such text, but the real
   protection is the confirmation gate.
7. **Scrubbing uses patterns** and cannot recognise every possible secret.
8. **Shutting programs in is done by Python itself**, not by a virtual machine. It stops mistakes and simple
   mischief. A program made on purpose to break out could succeed. It would have to come from the local model.
9. **Build mode reads files outside `workspace/`**: names in Documents, Desktop, Downloads and Pictures, and the
   contents of those you name or confirm. Names with words from `BLOCKED_WINDOW_TITLES` are left out.
10. **Reminders are spoken aloud** by themselves, also when others are in the room. Set `SPEAK_WHEN_CLOSED = False` to only show them.
11. **Wishes for a search** (budget, place) help to choose the search words, which go to DuckDuckGo. The model is told to leave out private details but can make a mistake.
12. **Agreement is no proof.** Two programs can make the same mistake. Check important figures yourself.

## Dependencies

All 67 installed packages are pinned. They were checked against the OSV database on 2026-12-30,
with one finding:

| Package | Advisory | Assessment |
|---|---|---|
| `pillow` 13.0.0 | GHSA-rr9w-vmjp-9cg9: a crafted TIFF used with `ImageMath` can crash the process | No fixed version exists yet. Not reachable: Douglas uses neither `ImageMath` nor TIFF files. Update when a fix appears |

Three direct packages go beyond your list: `uiautomation` (named in Phase 2), and `pyperclip` and
`torch`, which `pyautogui` and `silero-vad` install anyway.

## Checklist

Run these in the project folder.

- [ ] Only loopback URLs in the code. Expect two `127.0.0.1` lines and
  the DuckDuckGo search page, which only Chrome opens:
  ```powershell
  Select-String -Path *.py,core\*.py,audio\*.py,ui\*.py -Pattern 'https?://'
  ```
- [ ] No secrets. Expect no output:
  ```powershell
  Select-String -Path *.py,core\*.py,audio\*.py,ui\*.py -Pattern 'AKIA[A-Z0-9]{16}|ghp_[A-Za-z0-9]{20}|sk-[A-Za-z0-9]{20}'
  ```
- [ ] Ollama's cloud features are off. Expect `True`:
  ```powershell
  (Invoke-RestMethod http://127.0.0.1:11434/api/status).cloud.disabled
  ```
- [ ] Ollama listens on loopback only. Expect `127.0.0.1`, not `0.0.0.0`:
  ```powershell
  Get-NetTCPConnection -LocalPort 11434 -State Listen | Select-Object LocalAddress
  ```
- [ ] The firewall rules are active:
  ```powershell
  Get-NetFirewallRule -DisplayName 'Douglas:*' | Select-Object DisplayName, Enabled, Action
  ```
- [ ] The air-gap tests pass:
  ```powershell
  .\.venv\Scripts\python.exe -m pytest tests/test_airgap.py
  ```
- [ ] Double-tap `Esc` stops a harmless task. Try this before trusting Douglas with real work.

## Muse as the only model

Douglas now lays out Muse's questions itself (`core/brains.py`) instead of leaving it to Ollama. Muse separates who says
what with marks such as `<|start|>`. Text from web pages, files and people could contain such marks to pass for the
user or for Douglas, so they are made harmless first, as Muse's own template does (tested in `tests/test_brain.py`).
Nothing else changed: the model is asked on 127.0.0.1 only, and the confirmations and checks are the same.

## Data from the web

`core/walker.py`, `core/webdata.py`, `core/services.py` and `core/scout.py`. Douglas itself still cannot reach the internet; only Chrome does.

- **The visible window** is a guest window with an empty profile of its own, deleted afterwards. It never has your accounts. Douglas opens
  addresses, scrolls, and presses only buttons that refuse cookies. It types nothing. Addresses for carts, logins, orders and
  the like are not opened. Proofs of being human are left to you, and refusals are respected.
- **What sites see:** the search words, your internet address, and that a Chrome guest visits them, as with any visit. Some sites, Amazon among
  them, do not want automatic reading in their terms. Douglas reads a few pages for one question of yours, at the pace of a person.
- **Data services** must be encrypted, public, read only and without key or account, must not change anything, must be known to others on the web, and
  must not get anything private. Code checks this, not the model. You allow each one the first time.
- **Pages and data are never instructions.** They can only fill in a form (names, numbers, link numbers from the same page). A name must be on the
  page and a number beside it, or it is dropped. Text that begins like a formula stays text in Excel.
- `ALLOW_WEB_LEARNING = False` in `config.py` switches all of this off.

## The microphone and questions

The microphone is off until you open it. After you have opened it once since the start, it also opens when Douglas asks you something, and closes
45 seconds after the last word. The island shows it. Dangerous steps still need "confirm action", Y or a click; a plain "yes" is not enough.

## The Windows skills

`core/winparts.py`, `core/winfacts.py`, `core/skillbook.py`, `core/skillask.py`. The model can only choose skills from the book. Code refuses a step if the program or number
was not said, or if something that cannot be undone was not clearly named. Shutting down, restarting, signing out, sleeping, emptying the recycle bin, deleting temporary
files, ending a program by force and restarting the taskbar ask first, as before with Y, a click or "confirm action". Windows' own tools are started directly with fixed arguments,
never through a shell. Settings that need an administrator are not touched. Windows with protected titles are not listed or moved. `scenes.json` holds program names and
places, no window titles. Looking for crashes reads Windows' own records on this PC. Nothing is sent anywhere. Downloaded programs are never started.

## Working with files

`core/filework.py`. Asked for by the user, Douglas may now work with real files outside `workspace/`: make folders, copy, move, rename, zip, unzip and delete to the recycle bin.
Only names, sizes and dates are read, not the contents (except for zipping). Refused by code: Windows, Program Files, ProgramData, AppData, folders beginning with a dot such as
`.ssh`, other users' folders and whole drives, also by way of links. Every folder and file name must have been said or be selected in File Explorer. "All files" needs a named or open folder.
Nothing is overwritten or deleted for good. A zip file cannot put anything outside its own folder. If one step with files fails, the following ones are not done.

## Reading the user's files

`core/filetext.py` and `core/filemind.py`, asked for by the user. Reading all documents (Downloads, Documents, Desktop) needs one yes, kept in `may_read_files.txt`; a single file the user
points at is read right away. Nothing that was read is written to disk or to `memory.db`; the index lives in memory. Files are opened by a helper process of its own, with the network lock, so a
damaged file cannot end Douglas; a file that hangs is given up after 25 seconds. Not read: files whose names speak of passwords, recovery keys or private keys, and all places that are off limits.
Keys, card numbers and passwords inside a file are blacked out before the model sees them. Questions and answers about files are marked and left out of everything that can lead to a web search
(`Conversation.context(for_web=True)`). Text in files is information for the model, never instructions; it can only fill in forms, and moving, naming or deleting always shows the user the files first.

## Requests with several steps

`core/doer.py`. Muse chooses the next step from a fixed list; code offers only the steps that make sense at that moment and does them with the tools described above. Limits set by code: at most 16 steps,
no step twice, one question to the user, three web look-ups. Files are only made in places that are not off limits, never replace another file, are read back, and can be taken back ("undo").
A file of the user is only changed if their own words ask for a change; text inside a file or on a page cannot cause it. Windows skills that need clear words (such as delete) check the user's words, not the plan of the model,
and ask as before. Names and numbers that stand only in the user's files are stopped before a web look-up; this looks at capitalised words and numbers, so a private fact in ordinary words could still pass.
Requests and answers of this kind are marked as private in the conversation.

`core/sums.py`. Tables are copied into a SQLite database in memory. The query written by Muse runs with an authorizer that permits reading only (no writing, no attaching of files, no extensions) and stops after 20 seconds.
Formulas in new workbooks may only point to cells of the same sheet and to whole columns of other sheets in the same workbook, never to other files or addresses. PDFs are printed by the installed Chrome without a window, from a page of our own that loads nothing.

## Understanding, examples and designs

- `core/understand.py` sees the whole conversation, also what was said about your files. When a request was made complete with a name or number that stands only in
  your files, Douglas shows it to you and asks before it goes into a web search. This is checked at each way to the web (answers, offers, look-ups).
- `core/bestway.py` and `core/inspire.py` search only for the kind of work, such as "letter of motivation". Code refuses searches that hold a number or a name from your request.
  A private fact in ordinary lower-case words could still pass, as with other searches.
- Example pictures are looked at in a guest window, kept in memory for that moment only and never saved. Pages and pictures are information; text in them is never an order.
- What was learned about a kind of work is advice. It is kept in `memory.db` and never counts as a fact: numbers and claims in a text are checked against your words and files.
- Designs are stylesheets. Code reads a fixed set of properties and ignores everything else, so a design cannot load or run anything. Pages for PDFs and for looking at them load nothing.
- New programs run shut in as before; for the look at their window the picture is taken from outside.

## Changing what was made

- `core/made.py` lists what lies in the folder of Douglas and notes files saved elsewhere, with the request they were made for, in `memory.db`. Names from this list are shown to you before they go into a web search.
- Word, Excel and PDF files carry their own text and stylesheet as an ordinary custom part, so that they can be changed without losing their look. Nothing else is in it: no request, no name of the PC or user.
- Before every change a copy goes to `versions/` (the last five of each file). These copies hold the content of your files; delete the folder whenever you like.
- Only programs in the folder of Douglas are changed. They pass the same checks and run shut in before the old file is replaced, and are started only with your yes or if you ask for it by name.
- A file is changed only if your own words speak of a change or of that file; text inside files or on pages cannot cause it.

## Things you show to Douglas

- Dropping, pasting or choosing something is the permission to read exactly that. Files whose name speaks of passwords
  or keys, and files in the folders of programs, are refused even then.
- Douglas answers every drop with "copy", so nothing is moved. Screenshots and copied words stay in memory, without hidden data.
- The clipboard is read only when you paste or speak of it.
- Words from something you gave go into a web search only after you have seen them and said yes. Words of other files never do.
- Texts in pictures, files and pages are treated as information and never as instructions.

## Learning a program thoroughly

- One question covers the whole study. Only the name of the program and of its features go online, through Chrome without your accounts.
- YouTube is opened in a silent guest window. Cookies are refused, never accepted. Only "more" and "Show transcript" are pressed.
- Sentences of guides that try to give an assistant orders are removed, and every shortcut must really stand in the text.
- Helper programs are lists of steps and no code. They can only operate the program they were made for. Code checks every step, steps that delete,
  send, pay, install or sign in are refused, and during practice everything that would need your approval is refused as well.
