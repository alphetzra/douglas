"""Build mode: programs written by the model, run shut in, checked, compared, delivered and kept."""

import json
import zipfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from xml.dom.minidom import parseString

import httpx
import pytest

import config
import main
from core.airgap import SecurityError
from core.build import engine, jobs, office
from core.build.coder import Coder
from core.build.formulas import Calc
from core.build.shelf import Shelf, copy_files, fits, shape
from core.memory import EpisodicMemory
from core.safety import ABORT_EVENT, INTERRUPT_EVENT
from tests.conftest import MONITORS, FakeDesktop, FakeInput, FakeOverlay, make_frame

SALES = "city,amount\nBasel,10.50\nBern,20.00\nbasel ,5.25\n"


def job(tmp_path: Path, source: str, files: dict[str, str] | None = None) -> tuple[str | None, str, Path]:
    folder = tmp_path / "job"
    folder.mkdir()
    for name, text in (files or {}).items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, "utf-8")
    for name in engine.HELPERS:
        (folder / name).write_bytes((engine.HERE / name).read_bytes())
    (folder / "program.py").write_text(source, "utf-8")
    return *engine.run(folder, "program.py"), folder


# --- Shut in -------------------------------------------------------------------
@pytest.mark.parametrize("source", [
    "open('../outside.txt', 'w')", "open(r'C:\\Windows\\win.ini').read()", "import os; os.listdir('..')",
    "import os; list(os.scandir('C:/Users'))", "from pathlib import Path; list(Path('..').iterdir())",
    "import socket; socket.create_connection(('127.0.0.1', 11434))", "import subprocess; subprocess.run(['whoami'])",
    "import os; os.system('whoami')", "import os; os.startfile('a.csv')",
    "import ctypes; ctypes.CDLL('kernel32')", "import winreg; winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Software')",
    "open('a.csv', 'w')", "import os; os.remove('a.csv')", "import os; os.rename('a.csv', 'b.csv')",
    "import shutil; shutil.rmtree('.')", "import shutil; shutil.copy('a.csv', '../b.csv')",
    "open('b.txt', 'w').write('1'); open('B.TXT', 'w').write('2')",
    "import shutil; shutil.copy('a.csv', 'b.csv'); shutil.copy('a.csv', 'B.csv')",
    "import multiprocessing as m; m.Process(target=print).start()"])
def test_a_program_cannot_leave_its_folder_or_lose_anything(tmp_path: Path, source: str) -> None:
    error, _, folder = job(tmp_path, source, {"a.csv": SALES})
    assert error is not None and ("PermissionError" in error or "Error" in error)
    assert (folder / "a.csv").read_text("utf-8") == SALES
    assert not (tmp_path / "outside.txt").exists() and not (tmp_path / "b.csv").exists()


def test_a_program_may_do_its_work(tmp_path: Path) -> None:
    error, printed, folder = job(tmp_path, "import csv, os\nos.makedirs('out')\n"
                                 "with open('out/x.txt', 'w') as f: f.write(open('a.csv').read())\n"
                                 "with open('out/x.txt', 'a') as f: f.write('more')\nprint('fine')", {"a.csv": SALES})
    assert error is None and "fine" in printed and (folder / "out/x.txt").read_text() == SALES + "more"


def test_an_endless_program_is_stopped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "j"
    folder.mkdir()
    (folder / "program.py").write_text("while True: pass")
    assert "longer than 1 seconds" in str(engine.run(folder, "program.py", 1.0)[0])


@pytest.mark.parametrize("source", ["import socket", "from urllib import request", "import requests", "eval('1')",
                                    "exec('1')", "__import__('os')", "import os; os.system('x')", "import os\nos.popen('x')",
                                    "x = ().__class__.__base__.__subclasses__()", "def f(:", "import ctypes"])
def test_unneeded_things_are_refused_before_running(source: str) -> None:
    assert engine.forbidden(source)


def test_ordinary_programs_are_not_refused() -> None:
    assert engine.forbidden("import csv, json, tkinter as tk\nfrom tkinter import ttk\nimport office\nprint(1)") is None


def test_the_model_must_be_local() -> None:
    with pytest.raises(SecurityError):
        Coder("http://example.com:11434")


# --- Office files ----------------------------------------------------------------
def test_workbook_is_real_and_complete(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    office.write_xlsx("a.xlsx", {
        "Overview": {"A1": "Report", "A3": "Total", "B3": "=SUM(Sales!B2:B3)", "B4": '=IF(B3>1,"ok & fine","no")'},
        "Sales": {"A1": "Day", "B1": "Amount", "A2": date(2027, 1, 31), "B2": 12.5, "A3": date(2027, 2, 1), "B3": 100}},
        {"Sales": {"B": "0.00"}}, [{"sheet": "Overview", "type": "bar", "title": "T & <x>", "labels": "Sales!A2:A3",
                                    "values": "Sales!B2:B3", "at": "D2"}], {"Sales": {"A2:A9": ["x", "y"]}})
    with zipfile.ZipFile("a.xlsx") as archive:
        for name in archive.namelist():
            parseString(archive.read(name))
        assert "xl/charts/chart1.xml" in archive.namelist()
    book = office.read_xlsx("a.xlsx")
    assert book["Overview"]["B3"] == 112.5 and book["Overview"]["B4"] == "ok & fine"
    assert office.read_table("a.xlsx", "Sales") == [{"Day": "2027-01-31", "Amount": 12.5},
                                                    {"Day": "2027-02-01", "Amount": 100}]


@pytest.mark.parametrize("sheets", [{}, {"a/b": {"A1": 1}}, {"S": {"1A": 1}}, {"S": {"A1": [1]}}, {"x" * 32: {}}])
def test_wrong_workbooks_are_explained(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sheets: Any) -> None:
    monkeypatch.chdir(tmp_path)
    with pytest.raises((ValueError, TypeError)):
        office.write_xlsx("a.xlsx", sheets)


def test_clock_times_are_parts_of_a_day(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import datetime, time, timedelta
    monkeypatch.chdir(tmp_path)
    office.write_xlsx("a.xlsx", {"S": {"A1": time(9, 0), "B1": time(17, 30), "C1": "=(B1-A1)*24", "D1": timedelta(hours=6),
                                       "E1": datetime(2027, 1, 1, 12, 0), "F1": datetime(2027, 1, 1)}})
    cells = office.read_xlsx("a.xlsx")["S"]
    assert cells["C1"] == 8.5 and cells["D1"] == 0.25 and cells["F1"] == "2027-01-01"


def test_names_of_sheets_with_spaces_are_quoted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    office.write_xlsx("a.xlsx", {"Packing List": {"A1": 2, "A2": 3}, "S": {"A1": "=SUM(Packing List!A1:A2)+'Packing List'!A1"}})
    assert office.read_xlsx("a.xlsx")["S"]["A1"] == 7


def test_a_plan_without_right_or_wrong_is_written_once(douglas: Any) -> None:
    coder = douglas.use("```python\nopen('list.txt', 'w').write('boots')\n```")
    douglas.model.need |= {"needs_files": False, "numbers": []}
    assert douglas.agent.run_task("Make a packing list for a week of hiking") == "done" and len(coder.asked) == 1
    douglas.agent.run_task("Make a plan to pay back 200000 at 3.6 percent")
    assert len(coder.asked) == 3


def test_a_forgotten_import_is_added() -> None:
    assert engine.with_office("office.write_xlsx('a', {})").startswith("import office\n")
    assert engine.with_office("import csv, office\noffice.x()") == "import csv, office\noffice.x()"


def test_word_document_round_trip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    office.write_docx("a.docx", "# Title\n\nDear **Ann** & Bob,\nline two")
    assert office.read_docx("a.docx").split("\n")[0] == "Title" and "Ann & Bob" in office.read_docx("a.docx")


def test_formulas_as_in_excel() -> None:
    calc = Calc({"S": {"A1": "2027-01-31", "A2": "2027-02-01", "B1": 5, "B2": 7,
                       "C1": '=SUMPRODUCT((LEFT(A1:A2,4)="2027")*(MONTH(A1:A2)=2)*B1:B2)', "C2": "=SUM(B:B)",
                       "C3": '=IFERROR(VLOOKUP("x",A1:B2,2,FALSE),-1)', "C4": '=TEXT(3,"00")', "C5": "=SUM(S!B1:S!B2)"}})
    assert [calc.get("S", f"C{i}") for i in (1, 2, 3, 4, 5)] == [7, 12, -1, "03", 12]


# --- Checks and comparing -----------------------------------------------------------
def checked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sheets: Any, keys: Any = None) -> str | None:
    monkeypatch.chdir(tmp_path)
    office.write_xlsx("a.xlsx", sheets, keys=keys or {"x": next((f"{s}!{r}" for s in sheets for r in sheets[s]), "")})
    return engine.faults(tmp_path, set(), "make a workbook")


def test_checks_find_what_code_can_know(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = {"A1": "city", "B1": "n", "A2": "Basel", "B2": 1, "A3": "basel ", "B3": 2}
    assert "does not count" in str(checked(tmp_path, monkeypatch, {
        "D": rows, "S": {"A1": '=SUMIF(D!A:A,"Basel",D!B:B)'}}))
    assert "never occurs" in str(checked(tmp_path, monkeypatch, {
        "D": rows, "S": {"A1": '=COUNTIF(D!A:A,"<>paid")'}}))
    assert "changes no result" in str(checked(tmp_path, monkeypatch, {
        "D": rows, "Settings": {"A1": "Rate", "B1": 0.2}, "S": {"A1": "=SUM(D!B2:B3)*0.2"}}))
    assert "#DIV/0!" in str(checked(tmp_path, monkeypatch, {"S": {"A1": "=1/0"}}))
    assert checked(tmp_path, monkeypatch, {"D": rows, "Settings": {"A1": "Rate", "B1": 0.2},
                                           "S": {"A1": "=SUM(D!B2:B3)*Settings!B1"}},
                   keys={"Total": "S!A1"}) is None


def test_results_must_stay_offline_and_harmless(tmp_path: Path) -> None:
    assert "no result" in str(engine.faults(tmp_path, set(), "x"))
    (tmp_path / "a.html").write_text('<script src="https://cdn.example/x.js"></script>')
    assert "internet" in str(engine.faults(tmp_path, set(), "x"))
    (tmp_path / "a.html").unlink()
    (tmp_path / "a.bat").write_text("echo")
    assert "must not be a program" in str(engine.faults(tmp_path, set(), "x"))


def test_a_total_that_lost_rows_is_looked_at_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "sales.csv").write_text("city,amount\n" + "Basel,10.50\n" * 6, "utf-8")
    before = set(tmp_path.rglob("*"))
    office.write_xlsx("r.xlsx", {"S": {"A1": "=10.5*5", "A2": "=10.5*6"}}, keys={"Grand total": "S!A1", "Total (first month)": "S!A1"})
    assert "52.50" in str(engine.doubtful_total(tmp_path, before)) and "63.00" in str(engine.doubtful_total(tmp_path, before))
    office.write_xlsx("r.xlsx", {"S": {"A1": "=10.5*5", "A2": "=10.5*6"}}, keys={"Grand total": "S!A2", "Total per month": "S!A1"})
    assert engine.doubtful_total(tmp_path, before) is None


def test_a_lost_file_is_noticed(tmp_path: Path) -> None:
    for name in ("a.txt", "b.txt"):
        (tmp_path / name).write_text(name)
    before = set(tmp_path.rglob("*"))
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "a.txt").write_text("a.txt")
    assert "missing" in str(engine.faults(tmp_path, before, "sort all files into folders"))


def test_the_look_shows_how_values_are_written(tmp_path: Path) -> None:
    (tmp_path / "a.csv").write_text("city;paid\nBasel;1,5\nbasel ;\n", "utf-8")
    seen = engine.look(tmp_path)
    assert "WRITTEN DIFFERENTLY" in seen and "decimal with comma" in seen and "empty" in seen


def test_only_the_same_result_counts_as_agreement() -> None:
    from collections import Counter
    one = {"numbers|": Counter([1, 2, 3]), "json": Counter(["/a=1"])}
    assert engine.alike(one, {"numbers|": Counter([1, 2, 3, 99]), "json": Counter(["/a=1"])})
    assert not engine.alike(one, {"numbers|": Counter([1, 2, 4]), "json": Counter(["/a=1"])})
    assert not engine.alike(one, {"numbers|": Counter([1, 2, 3]), "json": Counter(["/a=2"])})
    assert not engine.alike({}, {})


# --- The whole way ----------------------------------------------------------------
RIGHT = '''```python
import csv, json
from collections import defaultdict
t = defaultdict(float)
for r in csv.DictReader(open("sales.csv", encoding="utf-8")): t[r["city"].strip().title()] += float(r["amount"])
json.dump(t, open("answer.json", "w"))
```'''
WRONG = RIGHT.replace('.strip().title()', '')
CRASH = "```python\nraise ValueError('oh no')\n```"
APP = '''```python
import tkinter as tk
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.n = 0
        tk.Button(self, text="Add", command=self.add).pack()
    def add(self):
        self.n += 1
if __name__ == "__main__":
    App().mainloop()
```'''


class FakeCoder:
    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.asked: list[str] = []
        self.on_write = lambda: None
        self.installed = True

    def available(self) -> bool:
        return self.installed

    def write(self, messages: Any, cancelled: Any, seed: int = 0, on_lines: Any = None) -> str | None:
        if messages[0]["content"] == engine.BRIEF:
            return "One large figure in the middle, one button under it."
        self.asked.append(messages[-1]["content"])
        self.on_write()
        if cancelled():
            return None
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


class FakeModel:
    """Understands requests; ``numbers`` are the files it picks."""

    def __init__(self) -> None:
        self.way, self.ask_first = "job", ""
        self.need = {"name": "Sales per city", "makes": "files", "changes_last_result": False, "needs_files": True,
                     "numbers": [1]}
        self.choice = 0
        self.listed = ""
        self.last_stats = None

    def look(self, *rest: Any, **more: Any) -> Any:
        return self.eyes.pop(0) if self.eyes else None

    eyes: list[Any] = []

    def ask(self, reply: type, system: str, user: str, cancelled: Any = None) -> Any:
        if reply is jobs.Way:
            return jobs.Way(way=self.way, ask=self.ask_first)
        if reply is jobs.Need:
            self.listed = user
            return jobs.Need(**self.need)
        if reply is jobs.Choice:
            return jobs.Choice(number=self.choice)
        raise AssertionError(reply)

    def warm_up(self) -> None:
        pass


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    place = tmp_path / "Documents"
    place.mkdir()
    (place / "sales.csv").write_text(SALES, "utf-8")
    monkeypatch.setattr(main, "user_folders", lambda: [place])
    monkeypatch.setattr(main, "documents_folder", lambda: place / "Douglas")
    monkeypatch.setattr(config, "WORKSPACE_DIR", tmp_path / "workspace")
    return place


@pytest.fixture
def douglas(tmp_path: Path, home: Path, desktop: FakeDesktop, driver: FakeInput, monkeypatch: pytest.MonkeyPatch) -> Any:
    model = FakeModel()
    agent = main.Agent(model, desktop, EpisodicMemory(tmp_path / "m.db"), driver, MONITORS,  # type: ignore[arg-type]
                       FakeOverlay(), lambda: make_frame(desktop), lambda: ())  # type: ignore[arg-type]
    said: list[str] = []
    opened: list[Path] = []
    answers: list[str] = []
    monkeypatch.setattr(agent, "report", lambda text, *a, **k: said.append(text))
    monkeypatch.setattr(agent, "_show_file", opened.append)
    monkeypatch.setattr(agent, "_ask_user", lambda question: answers.pop(0) if answers else "")

    def use(*texts: str) -> FakeCoder:
        coder = FakeCoder(*texts)
        agent.enable_building(coder, Shelf(tmp_path / "jobs"))  # type: ignore[arg-type]
        return coder
    return SimpleNamespace(agent=agent, model=model, said=said, opened=opened, answers=answers, use=use, home=home)


def test_a_file_job_from_request_to_opened_result(douglas: Any) -> None:
    coder = douglas.use(RIGHT)
    assert douglas.agent.run_task("Make totals per city from sales.csv") == "done"
    result = douglas.home / "Douglas" / "Sales per city.json"
    assert json.loads(result.read_text()) == {"Basel": 15.75, "Bern": 20.0}
    assert (douglas.home / "sales.csv").read_text("utf-8") == SALES
    assert len(coder.asked) == config.BUILD_FIRST and "WRITTEN DIFFERENTLY" in coder.asked[0]
    assert "It is in Documents, Douglas: Sales per city.json" in douglas.said[-1]


def test_nothing_is_ever_replaced(douglas: Any) -> None:
    douglas.use(RIGHT)
    douglas.agent.shelf = None or douglas.agent.shelf
    douglas.agent.run_task("Make totals per city from sales.csv")
    douglas.agent.run_task("Make totals per city from sales.csv")
    assert (douglas.home / "Douglas" / "Sales per city 2.json").exists()


def test_disagreement_is_said_openly(douglas: Any) -> None:
    other = RIGHT.replace("+= float", "+= 2 * float")
    third = RIGHT.replace("+= float", "+= 3 * float")
    coder = douglas.use(RIGHT, WRONG, other, third, CRASH, CRASH)
    assert douglas.agent.run_task("Make totals per city from sales.csv") == "done"
    assert "not sure" in douglas.said[-1] and len(coder.asked) == config.BUILD_MOST  # never on and on
    assert not list((douglas.home.parent / "jobs").glob("*.json"))


def test_a_mistake_is_corrected_with_the_real_error(douglas: Any) -> None:
    coder = douglas.use(CRASH, RIGHT)
    douglas.agent.run_task("Make totals per city from sales.csv")
    assert "ValueError: oh no" in coder.asked[1] and "not sure" not in douglas.said[-1]


def test_when_nothing_works_it_says_so(douglas: Any) -> None:
    douglas.use(CRASH)
    assert douglas.agent.run_task("Make totals per city from sales.csv") == "error"
    assert any("could not build" in line for line in douglas.said) and not (douglas.home / "Douglas").exists()


def test_a_kept_job_needs_no_writing_and_fits_only_known_data(douglas: Any) -> None:
    coder = douglas.use(RIGHT)
    douglas.agent.run_task("Make totals per city from sales.csv")
    written = len(coder.asked)
    (douglas.home / "sales.csv").write_text("city,amount\nGeneva,1.25\nBern,2.50\n", "utf-8")
    douglas.model.choice = 1
    douglas.agent.run_task("Make totals per city from sales.csv")
    assert len(coder.asked) == written and json.loads(
        (douglas.home / "Douglas" / "Sales per city 2.json").read_text()) == {"Geneva": 1.25, "Bern": 2.5}
    (douglas.home / "sales.csv").write_text('city,amount\nGeneva,"1,25"\n', "utf-8")
    douglas.agent.run_task("Make totals per city from sales.csv")
    assert len(coder.asked) > written  # another way of writing numbers was never practised


def test_a_complaint_removes_the_kept_job(douglas: Any, tmp_path: Path) -> None:
    douglas.use(RIGHT)
    douglas.agent.run_task("Make totals per city from sales.csv")
    douglas.model.choice = 1
    douglas.agent.run_task("Make totals per city from sales.csv")
    assert list((tmp_path / "jobs").glob("*.json"))
    douglas.model.way, douglas.model.choice = "screen", 0
    douglas.agent._run = lambda goal: "done"
    douglas.agent.run_task("that is wrong")
    assert not list((tmp_path / "jobs").glob("*.json"))


def test_files_that_were_not_named_are_confirmed_first(douglas: Any) -> None:
    coder = douglas.use(RIGHT)
    douglas.answers += ["stop"]
    assert douglas.agent.run_task("Make totals per city") == "cancelled" and not coder.asked
    douglas.answers += ["yes"]
    assert douglas.agent.run_task("Make totals per city") == "done"


def test_unknown_files_are_asked_for(douglas: Any) -> None:
    douglas.use(RIGHT)
    douglas.model.need |= {"numbers": []}
    assert douglas.agent.run_task("Make totals per city from the shop list") == "cancelled"


def test_private_names_are_never_offered(douglas: Any) -> None:
    (douglas.home / "Bank statement.csv").write_text("a,b\n1,2\n")
    douglas.use(RIGHT)
    douglas.agent.run_task("Make totals per city from sales.csv and the bank statement")
    assert "statement.csv" not in douglas.model.listed.split("FILES AND FOLDERS")[1]


def test_stop_ends_it_and_an_added_wish_restarts_it(douglas: Any) -> None:
    coder = douglas.use(RIGHT)
    coder.on_write = ABORT_EVENT.set
    assert douglas.agent.run_task("Make totals per city from sales.csv") == "aborted"
    assert not (douglas.home / "Douglas").exists()

    def add() -> None:
        if len(coder.asked) == 2:
            douglas.agent.utterances.put("only Swiss cities")
            INTERRUPT_EVENT.set()
    coder.on_write = add
    assert douglas.agent.run_task("Make totals per city from sales.csv") == "done"
    assert "The user added: only Swiss cities" in coder.asked[-1]


def test_the_last_result_can_be_changed(douglas: Any) -> None:
    coder = douglas.use(RIGHT)
    douglas.agent.run_task("Make totals per city from sales.csv")
    douglas.model.need |= {"changes_last_result": True, "numbers": []}
    assert douglas.agent.run_task("Make the city names shorter in that table") == "done"
    assert "This changes an earlier result" in coder.asked[-1] and "defaultdict" in coder.asked[-1]
    assert "sales.csv" in coder.asked[-1]


def test_other_requests_go_their_usual_way(douglas: Any) -> None:
    coder = douglas.use(RIGHT)
    douglas.model.way = "setting"
    assert jobs.is_job(douglas.model, "Turn on night light", lambda: False) is None
    assert jobs.is_job(douglas.model, "Show me the sound settings list", lambda: False) is None
    coder.installed = False
    assert douglas.agent._build("Make a table", jobs.Way(way="job", ask="")) is None


def test_a_program_is_tested_and_starts_only_with_consent(douglas: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    douglas.use(APP)
    douglas.model.need |= {"name": "Counter %x% & Co", "makes": "a program with a window or a game", "needs_files": False}
    started: list[Any] = []
    monkeypatch.setattr(douglas.agent, "_start_program", started.append)
    wanted: list[str] = []
    monkeypatch.setattr(douglas.agent.gate, "request", lambda text, **k: bool(wanted.append(text)))
    assert douglas.agent.run_task("Build a small counter app") == "done"
    folder = next((douglas.home / "Douglas").iterdir())
    assert not started and wanted and not set("%&") & set("".join(p.name for p in folder.iterdir()))
    assert "I pressed 1 buttons and no error came up" in douglas.said[-1]
    monkeypatch.setattr(douglas.agent.gate, "request", lambda text, **k: True)
    douglas.agent.run_task("Build a small counter app")
    assert len(started) == (1 if config.IS_WINDOWS else 0)


def test_a_broken_button_is_found(douglas: Any) -> None:
    coder = douglas.use(APP.replace("self.n += 1", "self.m += 1"), APP)
    douglas.model.need |= {"makes": "a program with a window or a game", "needs_files": False}
    douglas.agent.gate.request = lambda text, **k: False
    douglas.agent.run_task("Build a small counter app")
    assert len(coder.asked) == 2 and "AttributeError" in coder.asked[1] and "I pressed" in douglas.said[-1]


@pytest.mark.skipif(not config.IS_WINDOWS, reason="pictures of windows need Windows")
def test_its_window_is_looked_at_and_improved_once(douglas: Any) -> None:
    """A second version that fails never replaces the first one that works."""
    picture = engine.window_picture(engine.code_of(APP) or "")
    assert picture is not None and picture.width > 80
    better = APP.replace("self.n += 1", "self.n += 2")
    cut = engine.window_seen("import tkinter as tk\nr = tk.Tk()\nr.geometry('300x200')\nf = tk.Frame(r, width=200, height=20)\nf.pack_propagate(False)\nf.pack()\ntk.Label(f, text='Bill Splitter', font=('Segoe UI', 30)).pack(fill='both')\ntk.Label(r, text='fits').pack()\nr.mainloop()")[1]
    assert len(cut) == 1 and "Bill Splitter" in cut[0] and "cut off" in cut[0]
    for second, kept in ((better, better), (APP.replace("self.n += 1", "self.m += 1"), APP)):
        shop = engine.Workshop(lambda folder: None)
        coder, looks = FakeCoder(APP, second), iter(["Make the figure larger", "never asked again"])
        result = engine.build_program(shop, coder, "A counter", lambda: False, look=lambda seen: next(looks))
        assert result is not None and result.sure and result.program.strip() == engine.code_of(kept).strip() and "THE DESIGN:" in coder.asked[0] and "larger" in coder.asked[1]
        shop.close()


def test_copies_have_limits(tmp_path: Path) -> None:
    for i in range(5):
        (tmp_path / f"{i}.txt").write_text("x")
    with pytest.raises(ValueError):
        copy_files([tmp_path], most=3)
    put, count = copy_files([tmp_path / "1.txt"])
    target = tmp_path / "t"
    target.mkdir()
    put(target)
    assert count == 1 and (target / "1.txt").read_text() == "x"


def test_shapes(tmp_path: Path) -> None:
    (tmp_path / "a.csv").write_text(SALES, "utf-8")
    old = shape(tmp_path)
    assert fits(old, old) is None
    (tmp_path / "a.csv").write_text("city,sum\nBasel,1\n", "utf-8")
    assert "other columns" in str(fits(old, shape(tmp_path)))


def test_key_figures_decide_whatever_the_design(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def made(name: str, sheets: Any, keys: Any) -> Any:
        folder = tmp_path / name
        folder.mkdir()
        monkeypatch.chdir(folder)
        office.write_xlsx(f"{name}.xlsx", sheets, keys=keys)
        return engine.picture(folder, set())
    one = made("a", {"S": {"A1": 1, "A2": 3, "B1": "=SUM(A1:A2)", "B2": "=A1/B1"}}, {"Total": "S!B1", "Share": "S!B2"})
    two = made("b", {"X": {"C1": 1, "C2": 3}, "Y": {"A1": "=X!C1+X!C2", "A2": "=X!C1/A1*100", "A3": "=A1*7"}},
               {"total": "Y!$A$1", "Share": "Y!A2"})
    three = made("c", {"S": {"A1": 1, "A2": 3, "B1": "=A2", "B2": "=A1/4"}}, {"Total": "S!B1", "Share": "S!B2"})
    assert engine.alike(one, two) and not engine.alike(one, three)
    with pytest.raises(ValueError):
        office.write_xlsx("d.xlsx", {"S": {"A1": 1}}, keys={"Total": "S!B9"})


def test_folders_may_be_called_differently(tmp_path: Path) -> None:
    def sorted_as(name: str, plan: dict[str, str]) -> Any:
        for place, content in plan.items():
            path = tmp_path / name / place
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content.encode())
        return engine.picture(tmp_path / name, set())
    one = sorted_as("a", {"out/2027-01/a.jpg": "1", "out/2027-01/b.jpg": "2", "out/none/c.jpg": "3"})
    two = sorted_as("b", {"January/a.jpg": "1", "January/b (2).jpg": "2", "Other/c.jpg": "3"})
    three = sorted_as("c", {"January/a.jpg": "1", "Other/b.jpg": "2", "Other/c.jpg": "3"})
    assert engine.alike(one, two) and not engine.alike(one, three)


@pytest.mark.parametrize("goal, program", [
    ("Build a small counter app", True), ("Make a game like snake", True), ("I need a unit converter", True),
    ("Show me the sales per city in Excel with a chart", False), ("Show me the sales with a chart", False),
    ("Make an Excel tool for my hours", False), ("Make a list of all programs I use", False)])
def test_only_your_words_make_it_a_program(goal: str, program: bool) -> None:
    need = jobs.Need(name="xx", makes="a program with a window or a game", changes_last_result=False,
                     needs_files=False, numbers=[])
    assert jobs.wants_program(goal, need) is program


def test_names_of_results_are_safe() -> None:
    assert jobs.safe_name('a/b:c*?"<>|') == "A b c" and jobs.safe_name("nul") == "Result" and jobs.safe_name("..") == "Result"


def test_the_coder_talks_only_locally_and_can_be_stopped() -> None:
    sent: list[dict[str, Any]] = []

    def server(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": config.BUILD_MODEL}]})
        sent.append(json.loads(request.content))
        return httpx.Response(200, text='{"message":{"content":"a\\n"}}\n{"message":{"content":"b"},"done":true}\n')
    coder = Coder(transport=httpx.MockTransport(server))
    assert coder.available() and coder.write([{"role": "system", "content": "s"}], lambda: False) == "a\nb"
    assert f"Reasoning strength: {config.BUILD_THINKING}." in sent[0]["messages"][0]["content"]
    assert coder.write([{"role": "system", "content": "s"}], lambda: True) is None


def test_words_may_differ_but_figures_may_not(tmp_path: Path) -> None:
    from core.build.engine import alike, picture
    shown = []
    for number, words in enumerate(("The total is 120.50 for 3 people.", "3 people pay 120.50 together.", "3 people pay 125.50 together.")):
        folder = tmp_path / str(number)
        folder.mkdir()
        (folder / "note.txt").write_text(words, "utf-8")
        shown.append(picture(folder, set()))
    assert alike(shown[0], shown[1]) and not alike(shown[0], shown[2])
