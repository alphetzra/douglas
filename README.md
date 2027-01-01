# Douglas

A private assistant for Windows that lives in a small island at the top of the screen. You talk or write to it, and it
works with your files, your programs and your screen. The language model, the hearing and the voice all run on your own PC.

![Douglas in the island: resting, listening, searching, asking](docs/looks.png)

> **For research purposes only.** Any commercial use is forbidden unless the author has authorised it in writing.
> See [LICENSE](LICENSE).

## What it does

- **Understands your files.** Ask what your rental contract says, or let it list all open bills in an Excel file.
- **Makes things.** Letters, summaries, Word, Excel and PDF files, and small programs with a window.
- **Designs them itself.** It has no templates. It looks at the best real examples in a guest window, takes the strongest part of each, designs
  the page, looks at its own work and improves it.
- **Learns the best way.** For work worth it, it finds out how the best people do it, compares the ways and remembers the strongest.
- **Follows examples.** Drop a file or a screenshot on the island and say "make one like this".
- **Operates Windows.** Windows, sound, files, settings and programs, by more than 80 direct skills, or by looking and clicking.
- **Learns programs.** Say "learn the application called ...". It reads the menus, the manual, guides and the words of
  videos, writes small helper programs and keeps only those that worked twice.
- **Looks things up** through a separate Chrome window without your accounts.

## Private by design

- No cloud AI and no telemetry. Douglas itself can only reach `127.0.0.1`. Only Chrome goes online, and learning from the web can be switched off.
- Risky steps such as deleting, sending, paying or installing need your approval.
- Windows whose title speaks of banking or passwords are not looked at.
- More in [SECURITY_AUDIT.md](SECURITY_AUDIT.md), known gaps included.

## What you need

- Windows 11, Python 3.12 and [Ollama](https://ollama.com)
- A graphics card with 16 GB of memory. It was built and tested on an RTX 5070 Ti, with 48 GB of RAM
- About 15 GB of disk space for the models, which are downloaded separately
- Google Chrome for everything that needs the web

Step by step: [SETUP_AND_RUN.md](SETUP_AND_RUN.md)

## Honest limits

- It is a research prototype by one author and was tested on one PC.
- It speaks and understands English only.
- A model of this size makes mistakes. Read letters and check important figures before you use them.
- Good work takes time: about a minute for a designed document or workbook, four to six minutes for a program.
- It can use your mouse and keyboard. Push the mouse into a corner of the screen, or press `Esc` twice, to stop it.

## License

[Douglas Research License 1.0](LICENSE): free for research, study and teaching. **No commercial use without written
permission.** This is a source-available license and not an open-source license.

Libraries and models keep their own licenses. Some that are installed with `requirements.txt` are under the GPL or LGPL,
among them `phonemizer`, `PyMsgBox`, `MouseInfo` and `pynput`. They are not part of this repository.

Douglas is not connected with any other company or product of that name.
