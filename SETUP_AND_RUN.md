# Douglas: setup and run

Douglas never downloads or installs anything. You run the one-time downloads in steps 2 to 4
yourself, then close the network in step 5. After that everything runs offline, with one exception:
if you approve it, Chrome looks up how to use a new app (see "How it learns a new app"). No step pipes a
script from the internet into a shell.

## The PC it was built on

| Part | Found | Choice |
|---|---|---|
| GPU | RTX 5070 Ti, 16 GB (about 0.9 GB used by Windows) | Muse Glimmer 1.5 30B (`IQ3_XXS`), 10 GB, completely on the card, 16384-token context. It does everything: talks, looks things up, works on the screen and builds |
| CPU | Ryzen 7 9800X3D, 8 cores | 6 threads for speech recognition and synthesis |
| RAM | 47 GB | all audio models, UI tree, memory and overlay stay here |
| Screens | two 1920x1080, the second at x = -1920 | screenshots scaled to 1280x720, negative coordinates supported |
| Language | English | Douglas speaks, listens and writes in English. German button labels are still checked for risk, because this Windows shows them |

Muse leaves about 2 GB of the graphics memory free. Close games and video editing first. Douglas starts
loading it as soon as it opens, and Ollama frees the memory after 30 minutes without use.
Muse answers small questions at once and thinks for a moment only before a step on the screen.

**Back to Holo4:** set `BRAIN = "holo4"` in `config.py` and restart Douglas. This works only as long as Holo4
is installed (step 3 below describes it).

## 1. Put the project in a short path

Use something like `C:\douglas`. PyTorch contains long file names, and installation fails in deeply
nested folders. Run all commands below from that folder.

## 2. Python environment

Douglas gets its own private copy of Python in the folder `python`. The firewall rules in step 5 block only
this copy, so your other Python projects keep their internet access. Nothing is downloaded for this.

```powershell
$base = py -3.12 -c "import sys; print(sys.base_prefix)"; robocopy $base .\python /E /XD "$base\Doc" "$base\Scripts" "$base\Lib\site-packages" __pycache__ /NFL /NDL /NJH /NP
```

```powershell
.\python\python.exe -m venv .venv
```

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## 3. Ollama and the vision model (GPU)

Ollama must already be installed. Douglas **refuses to run while Ollama's cloud features are on**,
and they are on by default.

Save the settings for your user account. Then quit Ollama from the system tray so they take effect.

```powershell
[Environment]::SetEnvironmentVariable('OLLAMA_FLASH_ATTENTION','1','User')
[Environment]::SetEnvironmentVariable('OLLAMA_KV_CACHE_TYPE','q8_0','User')
[Environment]::SetEnvironmentVariable('OLLAMA_HOST','127.0.0.1:11434','User')
[Environment]::SetEnvironmentVariable('OLLAMA_NUM_PARALLEL','1','User')
[Environment]::SetEnvironmentVariable('OLLAMA_MAX_LOADED_MODELS','1','User')
[Environment]::SetEnvironmentVariable('OLLAMA_NO_CLOUD','1','User')
```

`OLLAMA_NO_CLOUD=1` turns off Ollama's remote models and web search.

Start the server in a **new** terminal and leave it open:

```powershell
$env:OLLAMA_FLASH_ATTENTION='1'; $env:OLLAMA_KV_CACHE_TYPE='q8_0'; $env:OLLAMA_HOST='127.0.0.1:11434'; $env:OLLAMA_NO_CLOUD='1'; ollama serve
```

Then load Muse once (about 15 GB):

```powershell
ollama pull hf.co/ISTA-DASLab/Muse-Glimmer-1.5-30B-GSQ-RCO-GGUF:IQ3_XXS
```

**Only if you want the older Holo4 model:** download `q4_k_m.gguf` (21.3 GB) and `mmproj.f16.gguf` (0.9 GB) with your browser from
https://huggingface.co/Hcompany/Holo4-35B-A3B-GGUF. Save this as `Modelfile` in the same folder:

```text
FROM ./q4_k_m.gguf
FROM ./mmproj.f16.gguf
TEMPLATE {{ .Prompt }}
RENDERER qwen3.5
PARSER qwen3.5
```

Then, in that folder:

```powershell
ollama create holo4:35b-a3b-q4 -f Modelfile
```

The smaller alternative is `ollama pull qwen3-vl:8b-instruct-q8_0`. It leaves about 4 GB of graphics
memory free but judges less well. To use it, set `BRAIN = "holo4"`, `VLM_MODEL = "qwen3-vl:8b-instruct-q8_0"` and
`VLM_PARTLY_ON_CPU = False` in `config.py`.

On Linux: `OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0 OLLAMA_HOST=127.0.0.1:11434 OLLAMA_NO_CLOUD=1 ollama serve`

## 4. Voice weights (CPU, optional)

Skip this to use `--text-only`. The files must end up exactly here:

```text
models/
├── faster-whisper-small.en/
│   ├── config.json
│   ├── model.bin          (484 MB)
│   ├── tokenizer.json
│   └── vocabulary.txt
├── kokoro-v1.0.onnx       (326 MB)
└── voices-v1.0.bin        (28 MB)
```

Silero VAD needs no download; its weights come with the Python package.

```powershell
New-Item -ItemType Directory -Force models\faster-whisper-small.en
```

```powershell
foreach ($f in 'config.json','model.bin','tokenizer.json','vocabulary.txt') { curl.exe -L --fail -o "models\faster-whisper-small.en\$f" "https://huggingface.co/Systran/faster-whisper-small.en/resolve/main/$f" }
```

```powershell
foreach ($f in 'kokoro-v1.0.onnx','voices-v1.0.bin') { curl.exe -L --fail -o "models\$f" "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/$f" }
```

Check the Kokoro files against the hashes published on GitHub:

```powershell
Get-FileHash models\kokoro-v1.0.onnx, models\voices-v1.0.bin | Format-List
```

```text
kokoro-v1.0.onnx  beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a
voices-v1.0.bin   bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d
```

## 5. Close the remaining network gap

Douglas blocks its own Python networking, but Ollama and programs it starts are separate processes.
Block them in Windows Firewall (administrator PowerShell; loopback keeps working):

```powershell
Get-ChildItem "$env:LOCALAPPDATA\Programs\Ollama" -Recurse -Filter *.exe | ForEach-Object { New-NetFirewallRule -DisplayName "Douglas: block $($_.Name)" -Direction Outbound -Action Block -Program $_.FullName }
```

```powershell
Get-ChildItem .\python\python.exe, .\python\pythonw.exe | ForEach-Object { New-NetFirewallRule -DisplayName "Douglas: block private $($_.Name)" -Direction Outbound -Action Block -Program $_.FullName }
```

The second command blocks only Douglas's private Python: Douglas itself and the programs it builds. Your installed
Python is not touched. Disable the `Douglas:` rules while you update Douglas's packages or Ollama, and run the first
command again after an Ollama update, because new program files have no rule yet.

Not covered: Chrome, which Douglas uses for the web, and other programs that you let Douglas start.

## 6. Run

```powershell
.\.venv\Scripts\python.exe main.py --check
```

```powershell
.\.venv\Scripts\python.exe main.py --text-only
```

```powershell
.\.venv\Scripts\python.exe main.py
```

For your first real runs, use a dry run. It shows the first batch of steps and what would need your
approval, and does nothing:

```powershell
.\.venv\Scripts\python.exe main.py --text-only --dry-run
```

`--goal "open Notepad"` runs one goal and exits. `--wake-word` keeps the microphone on and waits for
"Douglas", as earlier versions did.

### Start it with an icon

This puts a Douglas icon on your desktop:

```powershell
$s = (New-Object -ComObject WScript.Shell).CreateShortcut("$([Environment]::GetFolderPath('Desktop'))\Douglas.lnk"); $s.TargetPath = 'C:\douglas\.venv\Scripts\pythonw.exe'; $s.Arguments = '"C:\douglas\douglas.pyw"'; $s.WorkingDirectory = 'C:\douglas'; $s.IconLocation = 'C:\douglas\ui\douglas.ico,0'; $s.Save()
```

A double-click opens the island without a terminal. It starts Ollama if it is not running, always with
the cloud switched off. A second double-click does not start Douglas twice; it opens voice mode. To
close Douglas, right-click the island and choose **Quit Douglas**, which also frees the graphics memory.

## The island

A small pill at the top of the screen shows what Douglas is doing and changes its size to fit.

| To do this | Do this |
|---|---|
| Open or close voice mode | Click the island, or press `Ctrl+Space` |
| Type instead | Point at the island and click the keyboard; `Enter` sends, `Esc` cancels |
| Stop a task | Click its stop button |
| Allow or refuse a risky step | Click a button. Only a real mouse click counts, never one made by a program |
| Show Douglas a file, picture, words or a link | Drop it on the island, or copy it and press `Ctrl+V` while you write, or click `+` |
| Show Douglas a part of the screen | Click `+`, then **Part of the screen…** |
| Put something away again | Click its small cross |
| Quit | Right-click the island, then **Quit Douglas** |
| Move it | Drag it; it settles in the middle or in a top corner of either monitor |

- **The microphone is off until you open voice mode.** It turns off again when you close it, say
  "stop" while Douglas waits, or say nothing for 30 s (`VOICE_IDLE_S`). While it is open and no task
  runs, everything it hears counts as a request, without the word "Douglas".
- `Ctrl+Space` is also a shortcut in some code editors, and Douglas takes it over while it runs. Change
  `VOICE_HOTKEY` in `config.py` if you need it there. `ISLAND_SCALE` changes the size.
- The island is left out of screenshots and screen sharing. It draws nothing while it rests, and
  follows the Windows setting for fewer animations.

- **Dragging icons.** As soon as you drag something, a large answer shrinks to a small pill, so the icons
  below stay free, and it comes back when you let go. A file dropped on Douglas is never moved.
- **The figure** turns to your pointer, listens, looks around while it searches and speaks with light. For
  answers and questions the model itself chooses how it holds itself.

See every look without a microphone or model:

```powershell
.\.venv\Scripts\python.exe -m ui.demo
```

## Showing Douglas an example

Drop a file, a screenshot, a text or a link on the island and say what to do with it: "What does this say?",
"Put this into Excel", "Make an invoice like this one for Cafe Rossi", "Build a small app that looks like this".
What you gave can be meant for 15 minutes, so "and who is next to pay?" works as well.

- A **Word file** as an example gives a new Word file with exactly the same look; only the words change. With
  an Excel file, a PDF or a picture as an example, Douglas follows the structure but not the exact design.
- Say "the screenshot I just took" or "what I copied", and Douglas takes it from the clipboard. Otherwise it never looks there.
- Screenshots and copied words stay in memory and are not written to disk, unless you ask for a file.
- If words from what you gave would be needed for a web search, Douglas shows them to you first and asks.

## Controls

| To do this | Do this |
|---|---|
| Give a goal by voice | Open voice mode and say it. With `--wake-word`: "Douglas, open Notepad" |
| Stop everything | Double-tap `Esc`, or push the mouse into any screen corner |
| Allow a risky step | Click Allow, press `Y`, or say "confirm action" after Douglas stops talking |
| Refuse it | Click Don't allow, press `N`, say "cancel", or wait 30 seconds |
| Correct Douglas mid-task | Start talking; it stops speaking and pauses |
| End the task by voice | Say "stop" or "cancel" |

## Teach it an app

Douglas reads a short guide before it acts in an app. The guides are plain text files in `guides/`;
Obsidian, Chrome, Notepad and File Explorer are included. Edit them in Notepad, or add your own:

1. Create `guides/<program>.md`, named after the program file, such as `excel.md` for `excel.exe`.
2. Start with `Names: excel, spreadsheet`, the words you use for it in a goal.
3. Below that, write short rules: what to press for each task and what never to do. Keep it under
   1500 characters.

Changes work from the next step on. Never put passwords in a guide. Douglas cannot change these files
with its own file tools.

## How it learns a new app

**From the app itself, offline.** The first time Douglas works in a program, it opens its menus and
ribbon tabs for a few seconds and notes every command and shortcut. It presses none of them, skips
lists of recent files, and leaves browsers, chat programs, File Explorer and terminals alone. Before
a task it then works out how a professional would do it with exactly these commands, and runs them
directly, even when their menu is closed. Commands that delete, send or pay still ask first.

**Thoroughly, when you ask.** Say `learn the application called Google Chrome`. After one question Douglas then

1. reads every menu, also those behind a menu button as in Chrome, in a window of its own,
2. looks for the official manual and downloads it (up to 600 pages, never logged in, stops if a site refuses),
3. if there is none, reads about 60 pages of guides and every word of up to 12 videos instead. It reads
   their transcript, which takes about ten seconds for a video of 17 minutes. Videos without one are left out,
4. takes notes, and keeps only what really stands on the page or was really said,
5. writes small **helper programs** from that, such as "find {words} on the page", and tries each one in a
   practice window, twice and with other values. Only what worked is kept,
6. writes all of it into a Word file in Documents, Douglas.

This takes about 15 to 40 minutes, and the PC should be left to Douglas meanwhile. Say stop at any time; what it
knows by then stays. Later a request that proven helpers cover completely is done by them at once. Helpers never
delete, send, buy, install or sign in to anything.

You can also save a manual yourself in the folder
`manuals`, with a name that starts with the program, such as `manuals\Excel guide.pdf`, and then say
`study Excel`. Text and HTML files work at once. PDF files need one more package; download
`pypdf` (the `.whl` file) from https://pypi.org/project/pypdf/#files with your browser, then:

```powershell
.\.venv\Scripts\python.exe -m pip install --no-index --no-deps (Get-Item "$HOME\Downloads\pypdf-*.whl").FullName
```

**For a single task.** When a goal needs an app that has no guide and no learned notes, Douglas studies it first:

1. It shows the exact search words and waits for your `Y`. Nothing goes online before that.
2. It opens a Chrome **guest** window without your accounts or history, searches DuckDuckGo and
   reads up to six pages, official help sites first. It never clicks, types or signs in there.
3. It drops every note whose shortcut or wording is not really on the page.
4. It shows you the notes and their sources. They are saved in `memory.db` only after a second `Y`.
5. It closes the guest window and starts your task.

Next time it uses the saved notes without going online. It looks things up again only for a new
kind of task in that app. It knows the commands and the usual ways of working. Taste and judgement,
as in picture or video editing, are still yours. Programs that hide their menus from Windows, such
as Audacity 4, can only be learned from their manuals.

Delete what it learned about an app, for example after a big update:

```powershell
.\.venv\Scripts\python.exe main.py --forget "Adobe Photoshop"
```

To switch learning off completely, set `ALLOW_WEB_LEARNING` to `False` in `config.py`.
Your own files in `guides/` always come first.

## Talk to it while it works

You can speak, type into the island or take the mouse at any moment:

| You | Douglas |
|---|---|
| start to speak | stands still at once and listens; the plan stays |
| "wait", "pause", "hold on" | pauses until you say "go on" or click the island |
| "no, make it blue" | takes the new instruction into account and goes on |
| "that's wrong", "go back", "undo" | takes back its last changes with `Ctrl+Z` and tries another way |
| "how far are you?" | tells you, without interrupting the work |
| "after that, open my mail" | does it when the present task is finished |
| "stop" | ends the task; voice mode stays open |
| move the mouse or type | waits until you have had your hands off for 2.5 s, then goes on |

## How it sees, clicks and knows things

- Douglas sees the plain screen, as you do, and points at things by eye. Nothing is drawn on your screen.
  (`SHOW_MARKS = True` in `config.py` shows boxes and rings again, to look for errors.)
- Before it looks, it decides where a request belongs: here, in another program, or on which page of the
  Windows settings, which it then opens directly.
- "Scroll down", "louder", "undo", "show the desktop", "next tab" and similar are done at once.
- It remembers your last 3 requests, so "another one inside it" or "make it shorter" work. This is
  kept in memory only and is gone after 30 minutes or when Douglas closes.
- It starts with what it knows. It searches online only when it gets stuck.
- After 4 minutes without mouse or keyboard, it studies one of the programs you use, in a Chrome guest
  window: its manual if there is one, or tutorials. Only the names of the program and its topics go
  online. It stops when you come back. `LEARN_WHILE_AWAY = False` turns this off.

## It does not wait for you to finish

- **While you talk**, the island shows what Douglas has understood so far. If you name a program ("Open Excel
  and make a budget…"), it is opened before you reach the end of the sentence. Nothing else starts early.
- **While the model is still writing its answer**, Douglas already does the first steps. Not if it wants to
  ask you something, if a step needs your consent, or if a detail looks invented.
- **Before a dialog opens**, Douglas plans what to do in it (save as, open, find, rename) and does that
  without looking again. Only if exactly the expected fields appear, there is no error message, and no
  button is risky. Otherwise it looks first, as usual.

## Finished files instead of clicking

- **Real items from the web**, such as "a spreadsheet of all data scientist jobs in Basel" or "compare
  robot vacuums under 500 francs". Douglas asks one quick question (say "go" to leave it to Douglas), searches,
  reads the list pages and then each promising item, and writes an Excel workbook: what stands out, charts,
  a filterable table with a link for every row, what was left out and why, and all sources. Names, prices
  and dates are copied by code from the pages' own data. Prices in another currency are left out.
  Sites that do not allow automatic reading (Indeed, LinkedIn and others) are not read.
- **Texts**, such as a cover letter. Douglas asks for the facts, writes several drafts, checks each one for
  invented claims, empty phrases, repetitions and placeholders, and saves the best as a Word document. If
  you ask for a text in an email or in Notepad, it puts the finished text there in one piece.
  Facts you do not want to repeat can be kept in `workspace\about me.txt`. That file stays on this PC.

Everything is saved in `Documents\Douglas` and opened. An existing file is never replaced.

## Talking with it

Click the island or press Ctrl+Space and just talk. Douglas answers aloud and you can interrupt it at any time.

- **Questions, advice, small talk.** It remembers the conversation until you close Douglas, and gives its own view.
- **Proposals.** Tell it a wish or a problem. It proposes solutions; say which one you want and it does it.
- **Finding offers**, for example "find me the 10 best deals for a house". It asks what matters to you, one question at a
  time (say "go" to skip the rest), searches in a Chrome guest window, tells you the best finds, and asks how to go on:
  a spreadsheet, a report, or keep watching. When watching, it repeats the search while nobody uses the PC and
  tells you only what is new. "What are you watching?" and "stop watching" work too. Sites that do not allow
  automatic reading are left out, and Douglas says how many.
- **Looking things up**, for example "find Italian supermarkets near Rheinfelden". It searches in a Chrome guest window that opens
  for some seconds, reads the best pages, tells you the answer and shows the list on the island. Then just go on
  asking: "which one is the best?", "are they open on Saturday?". It only says names and numbers that were really on the pages.
- **Comparing and collecting anything.** "Give me the cheapest office chair with the best reviews across Amazon Germany, Galaxus
  and other shops", "flats in Rheinfelden with 3 rooms up to 2000 francs", "the ten longest rivers in Europe as a spreadsheet".
  Douglas opens the sites one after the other in a separate Chrome window, refuses cookies, scrolls, follows links and reads.
  It takes one to two minutes. Leave that window alone meanwhile. Then it tells you the best ones and can make a
  spreadsheet, a report or a small program with them, or keep watching for new ones.
  Code, not the model, checks every value, converts currencies and units, applies your conditions and sorts.
- **Data services.** For weather, trains, exchange rates, places, earthquakes, holidays and more, Douglas asks a public data
  service directly. It looks for a fitting one itself. The first time it shows you exactly what would be sent and asks.
  Your answers are in `services.json` and `services_found.json`; delete a file and it asks again.
- **Facts are looked up, never remembered.** For figures, dates and rankings Douglas always goes to the web.
- **If a site wants to know whether you are human**, only you can do that. Douglas asks you, or leaves the site out and says so.
- **If it did not hear you well**, it asks "Did you say ...?". Say yes, or say it again.
- **The island** grows with the answer. The moving bars mean the microphone is on; "Click to talk" means it is off.
- **Answering in writing.** Under every question and answer there is a field. Click it, write, press Enter. The question
  stays in sight meanwhile, the time to answer stands still, and noises in the room are ignored once you have begun to write.
- **Answering by voice.** Once you have talked to Douglas since it was started, the microphone opens by itself when it asks something, and
  closes 45 seconds after the last word. The moving bars show it. `LISTEN_WHEN_ASKING = False` in `config.py` switches that off.
- **"Go ahead, I wait for you"** only appears while Douglas works with your mouse and keyboard and you use them yourself. It never covers a question.
- **Talking during a search** does not stop the search. Douglas does what you said right afterwards. "Stop" stops it at once.
- **Windows itself.** Douglas has a book of 110 Windows skills, plus 96 settings pages and tools and 77 shortcuts it can tell you. Say it in your own words and
  put several into one sentence: "Chrome on the left screen, Excel on the right, volume 20 and dark mode". They are done directly, not by clicking,
  and Douglas reads the result back before it says that something worked. "Put it back" takes back the last changes, one after the other.
  "Remember this as my work setup" keeps which programs are open and where; "start my work setup" builds it up again.
  "Why is my PC so slow?" checks processor, memory, disks, startup, updates and crashes and says what to do.
  "What can you do in Windows?" writes the whole book into Documents, Douglas. What cannot be undone always asks first.
- **Files and folders.** "Create a folder called Holiday on my desktop", "copy the pdf files from downloads to Documents", "move these to Holiday" (the ones
  selected in File Explorer), "rename the file notes to Ideas", "zip the Holiday folder", "delete the old report". Douglas works with your real files here.
  Nothing is overwritten: a second file of the same name gets a number. Deleting asks first and goes to the recycle bin. "Put it back" takes it back.
  If several files fit, it asks which one. Folders of Windows, of programs and hidden ones are off limits.
- **Understanding your files.** Douglas reads PDF, Word, Excel, PowerPoint, notes, mails, web pages, pictures and scans, and knows what they are about.
  Ask as you would ask a person: "how much notice do I have to give in my rental contract?", then "and may I have a cat?". "Where is the bill from the
  dentist?", "what does this PDF say?", "compare the two offers", "copy my work contract to the desktop", "organise my downloads", "give these scans
  proper names". The names of the files do not matter. Every answer shows the words of the file that prove it. "This" is the file you selected in File
  Explorer or have open. Long files: Douglas reads the telling places first; say "read all of it" for every part.
  The first time it asks whether it may read your documents. All of them take about ten seconds. What it read stays in memory only and is gone when Douglas
  closes. Delete `may_read_files.txt` to take the permission back.
- **Showing things.** "Show me how a heat pump works as a graph", "show me my costs as a chart", "a table that compares these two contracts", "the steps as a
  list". Douglas also opens his window by himself when seeing is easier than hearing. Click something in it and ask about it. "Show me your thoughts", or a
  right click on the island, shows step by step what he thought and did. The window uses no internet, and nothing of it is kept when Douglas closes.
- **Putting a folder in order.** "Organise my downloads" thinks of folders and subfolders for everything that lies there and finds a place for every file,
  also for hundreds. Your own folders are used where they fit and otherwise left alone. First a window shows the plan as a graph, with the reasons. Click a
  folder to see its files, drag files and folders, double-click for another name, or say what shall be different. Nothing moves before your yes, and any
  way of saying yes will do. "By file type" and "into folders by year" work too. "Put it back" undoes
  all of it until Douglas closes. Open files, downloads that are not finished and folders of projects stay as they are. About 250 files take under two minutes.
- **Reminders**: "remind me tomorrow at nine to call the bank", "set a timer for ten minutes", "what are my reminders",
  "cancel the reminder about the bank". They are spoken also while the microphone is off, but only while Douglas runs.
  Missed ones are told at the next start.
- **Memory**: "remember that my sister's birthday is on 3 May", "what do you know about me", "forget that". It is kept in
  `workspace\about me.txt`, which you can edit. Passwords and card numbers are refused.
- **Voice**: "use a female voice", "change your voice", "use Lewis as your voice".
- Switches in `config.py`: `TALK`, `REMARKS` (its own thoughts after finished work), `SPEAK_WHEN_CLOSED`.

## How it understands a request

There are no kinds of requests. Before anything else Douglas asks itself two things: does this go on with what was said before, or is it
something new? And what would a perfect result be for you? If it is something new, the old conversation is put aside, so an anime theme from
before never gets into a later search. Then it takes a first step, looks at what came of it and decides again, until you have what you need.

- **Questions about the world:** it thinks who really knows this, searches there, reads, weighs the sources against each other, and stops when it
  knows enough, after 50 seconds at the latest. Only names and numbers that it really read are said.
- **Small orders** such as "remind me at 5" or "mute the sound" are done at once, without thinking about them first.

## How it makes things beautiful and good

- **The best way first.** For work that gets better by it, such as programs, plans or texts that have to convince, Douglas looks up how the
  best people do it, weighs the ways against each other and takes the strongest, not the official or usual one. It remembers this for five months.
  `python main.py --forget "focus timer program"` forgets one. Small things such as a note are just done.
- **Looking at real examples.** Before it designs a document, a table or a program, it opens a picture search in a guest window and looks at the
  best ones. It decides itself which words to search, how often it looks and what is worth taking from each. Pictures are never saved or copied.
- **No templates.** Douglas writes the whole design itself: letters, colours, areas, columns, lines, spaces. Code only draws it, as a real Word, Excel or
  PDF file, and measures that every line can be read.
- **It looks at its own work** as a picture and improves it, before you see it.
- **Nothing made up.** Every sentence is compared with what you said. What you did not say is taken out or becomes a gap such as [date].
- **Time:** about 35 to 60 seconds for a designed document or workbook, four to six minutes for a program. Plain text files take a few seconds.
- Without internet it works from what it has seen before, or from its own ideas.

## Making files and doing things with several steps

Say what you want in the end. Douglas works like a person would: it thinks what shall exist, takes a step, looks at what came of
it and goes on. It says "done" only when code has found the finished file in the place you named. Examples:

- "Create a txt file with a summary of my rental contract on the desktop", then "Make it shorter, only three points"
- "Make a list of all my open bills with amount and date in Excel on the desktop"
- "Write a letter to my landlord that I cancel the flat, as a Word file" (name, address and notice period come from the contract)
- "Make a folder called Taxes on the desktop, copy my dentist bill into it and write a text file there with the amount"
- "Remind me tomorrow at 9 to pay the dentist and put a note with the amount on the desktop"

How it works:

- **Texts are written, not calculated.** A summary, letter or list is written once by Muse and checked: is it what you asked
  for, and does every number in it stand in your files? If not, it is written once more. If a number is still not found, Douglas tells you.
- **Figures are calculated by code.** For your tables (Excel, csv) Muse writes a question to a database and code answers it.
  This is done in two ways that must agree. It takes seconds. Programs are only written if that is not enough.
- **Kinds of files:** txt, Word, PDF, Excel, csv, md and html. **Place:** where you say. If you say nothing: Documents, Douglas.
- **"It" and "that"** mean the last answer, the last file, or what you have selected or open.
- **Nothing is replaced.** A file with the same name gets a number. "Undo that" takes the new file away or brings the old text back.
- Douglas asks one question at most, and only for something that stands in no file. Gaps such as [date] are named at the end.
- If something is not on this PC, it says so after a short search instead of trying on and on.

## Changing what Douglas made

Douglas knows everything it has made: all in Documents, Douglas (and Apex, its old name), and files it saved elsewhere. Also after a restart. Examples:

- "What have you made for me?", "Open the bill splitter"
- "Add a reset button to the bill splitter", "Let me enter a name for each friend", "The result is too small"
- "Add a category Books to my expense tracker", "Add a column VAT of 8.1 percent"
- "Make the menu blue instead of red", "Replace the tiramisu with panna cotta", "Correct 324 to 323 in the sales report"

How it works:

- **Only what you name changes.** In a program only the needed lines are changed, then every button is tested again. If that fails, the old program stays.
  In a workbook your rows, formulas and entries stay; a Word or PDF file keeps its look.
- **Time:** about 10 to 30 seconds for a small change, up to a minute for a larger one in a program.
- **Bring it back:** "undo that", or later "bring back the old version of the menu". The last five versions of each are kept in `versions/` on this PC.
- Close a file in Word or Excel before it is changed. A program that is open shows the change after you start it again.
- **Your own files** are never overwritten: you get "... new version" beside the original. In a complicated Excel file, pictures, pivot tables and special formats do not
  come along into the new version.
- Programs that somebody else wrote, and Douglas itself, are not changed.

## Build mode: things made for you

Just say what you want. You do not have to choose a mode. Examples:

- "Make a timesheet from hours.csv with overtime above 8 hours a day"
- "Sort the files in my Camera folder into folders by year and month"
- "Build a small app that converts miles to kilometres"

What happens: Douglas decides within a second whether this is something to build. Muse
designs it and then writes a program for it. The program runs shut in, on **copies** of your files. Code checks the
result, and a second, independently written program must come to the same figures. If they disagree, one more is written,
and Douglas tells you when it is not sure. Words are never compared, only figures. Programs with a window are tested by pressing every button.

- **Files.** Name them ("hours.csv", "my Camera folder"). They are looked for in Documents, Desktop, Downloads and
  Pictures. If you did not name them, Douglas asks before it takes them.
- **Adding something.** Talk while it builds ("also show the average") and it starts again with that. Afterwards
  you can say "make the chart a pie chart".
- **Time.** About one to two minutes for a new job, more for a program with a window. The same model does the talking, so nothing
  has to be loaded in between.
- **Doing it again.** A job that worked is kept in `jobs/` and used again when new files have the same columns.
  Say "that is wrong" afterwards and it is forgotten. You can also delete files in `jobs/`.
- **New programs** are never started without your yes. After that they run like any other program.
- `BUILD_MODE = False` in `config.py` switches all of this off.

## Skilled work

Some tasks have no single right outcome but depend on craft: a presentation, a letter, a design, a
picture. For these Douglas works like a professional:

1. It works out which exact skill is needed and, after your approval, studies it on up to nine
   tutorial pages. It keeps the notes, so it studies each skill only once.
2. It plans the work in stages, with a list of what a professional result must show.
3. It does the work. It may use only facts from you and the screen: a text with an invented phone
   number, address, link or percentage is refused before it is typed. Other claims are not checked by
   code, so read a text before you send it.
4. It looks at the result as a strict reviewer and improves it, up to three times. If it is still not
   good enough, it says so and gives an honest mark instead of saying "Done".

**Pictures** are drawn from a reference: after your approval Chrome fetches a picture from the
subject's Wikipedia article, and Douglas paints it in Paint stroke by stroke. It then compares the
painting with the reference.

The reviewer is good at telling poor pictures and slides from good ones. It is too kind to texts.

## How it teaches itself

When Douglas lacks an ability in a program, it finds it out without anyone telling it how:

1. **It tries** its own idea on an example.
2. **It checks** the result itself. Where possible it measures, such as the real colour of a test stroke.
3. **It looks it up** if its idea failed: first in the program's manual, then online. It writes the
   search words for exactly this step in exactly this program.
4. **It remembers** only what was proven to work. If an ability takes values, such as a colour code, it
   must work a second time with other values. Next time Douglas uses it at once.

After a failed or poor task it works out what it was missing and, with your permission, practises that in a
new, empty window before it tries again. While practising it never does anything that would need your
approval, never closes the program and never enters another one. A task that already pressed a button
such as Order or Send is never repeated.

**While you are away** (no mouse or keyboard for 4 minutes) it studies the programs you use most, at most one in 20 hours and each at most twice. As soon
as you are back it stops, and goes on later where it was. That a program has no official manual online is remembered for two months. "Learn the
application Google Chrome" always starts it anew. `LEARN_WHILE_AWAY = False` in `config.py` switches it off.

When it is stuck it searches without asking and only shows you the search words. Set
`ASK_BEFORE_SEARCH = True` in `config.py` if you want to confirm them.

## Opening apps and drawing

- **Apps:** name the app in your goal, such as `open paint` or `in excel ...`. Douglas opens it itself
  from Windows' list of installed apps. PowerShell, Terminal, uninstallers and similar programs ask
  first, and apps on the private list are refused.
- **Pictures:** `draw a christmas tree` opens Paint. Without a reference picture the model can only
  combine simple shapes, and Douglas will tell you that this is not good. If Paint is already open, Douglas asks before drawing in it.
- **Going in circles:** Douglas stops when it repeats itself or several steps have no effect. The
  limits are the `LOOP_` settings in `config.py`.

## Speed

- **Batches:** the model may plan up to 24 steps at once (`MAX_ACTIONS_PER_CHUNK`), so a whole list
  is handled in one go. Every single step is still checked before it runs, and double `Esc` stops
  the batch at once.
- **No fixed pauses:** Douglas waits only until the screen reacts and stands still.
- **Files:** in File Explorer it moves or copies whole groups of files directly. It works only
  between the open folder and its subfolders and never replaces a file. `Ctrl+Z` in Explorer takes
  a move back. System folders, program folders and Douglas's own folder are refused.
- **Buttons that order or book:** pressing one a second time in the same task needs an error message
  on the screen or your approval.
- **Reading before sorting:** if the goal is about a whole list, such as "sort all my emails", Douglas
  first selects each visible entry and reads the text that appears. Emails may count as read
  afterwards. The texts are not saved.
- **Lists:** selecting an entry such as "Bank: unusual payment" no longer asks first. Buttons that
  pay, send or delete still do.

## How it checks its work

- After a click, typing, Enter or scrolling, it waits up to 0.8 s for the active window to react.
  If nothing changes, it drops the rest of the batch and looks again.
- If another window becomes active, it drops the rest of the batch.
- It reads exact facts from Windows, not only the picture: what a field contains, which box is
  ticked, which entry is selected, and what changed since the last step. Old messages are marked
  as old, so an earlier error does not mislead it.
- It replaces a field's content and reads it back, picks dropdown options by name, and sets
  checkboxes to on or off instead of just clicking them.
- It reads modern programs step by step, with limits. Paint, for example, freezes for good if a program
  asks for all parts of its colour window at once.
- Before it accepts "done", plain code looks for two typical mistakes: a date that differs from
  your goal, and a form that was filled in although a button may still need pressing.
- If a number, date or time is neither in your goal nor on the screen, it asks you instead of
  making one up. Answer by voice, in the island, or in the terminal with `--text-only`. No answer stops the task.
- If the model gives up in the middle of a task, it has to look once more before Douglas stops.
- It only accepts "done" after looking at the final screen, which costs one extra model call.
- While waiting for something to load, it does not call the model until the window changes, for at
  most 10 s.

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest
```

## If something goes wrong

An error in one request no longer ends Douglas. It says that something went wrong and is ready for the next one. What happened
is written to `problems.txt` in the Douglas folder: the kind of error and the place in the program, never your words.

## Known limits

- **Latency.** Capture and tagging take about 0.1 s here. The model has to write its answer, so
  expect 1 to 4 s per step on the screen with Muse (measured), which may contain up to 24 steps. A full
  answer in under 500 ms is unlikely on this card. Action batching is what saves time. Douglas prints each call's real time.
- **Open-ended work.** Everyday steps in normal windows work well. Long tasks with many choices,
  and apps that do not describe their buttons to Windows, are much harder for a model this size.
- **Learning a program** makes Douglas quicker and surer in it. It does not give it the judgement of a person with
  decades of experience. Programs that hide their menus from Windows can only be learned from texts.
- **Texts by a model of this size** are good, but not as good as those of the largest models. Read letters and contracts before you send them. Of a
  very long file only the most telling parts are used for a summary, and Douglas says so.
- **Facts from the web** in a file are as good as the pages found. Where sources differ, check important figures.
- **Speech is English only**, because `small.en` is an English model.
- **Speakers.** If microphone and speakers sit close together, for example in a monitor, it hears itself. Douglas filters its own echo,
  but a headset gives more reliable interruptions.
- **During a task,** while voice mode is open, any speech pauses it and counts as a
  correction, so that you can interrupt instantly.
- **A dry run shows only the first batch**, because later steps depend on screens that never appear.
- **Administrator windows.** Windows does not let a normal program control them.
- **Linux** needs X11, `xdotool` and `wmctrl`, plus `pyatspi` from the distribution. The overlay
  there is only a status bar. The Linux code has not been run.
