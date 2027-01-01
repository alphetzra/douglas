"""What Douglas shows: every part is drawn, can be used with the mouse, and holds only what is known."""

import queue
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from core import board as boards
from core.board import Board, Branch, Chart, Graph, Points, Seen, SeenPart, Table, Tree, Words, as_words, composed, number, part_of
from ui.page import FOOT, SERIES, Page, layers, short, steps_to

LONG = "word " * 80
PARTS = [Words(LONG, "Words"), Points([("One", LONG), ("Two", "")], "Points", True), Table(["A", "B"], [["x", "CHF 1'200"], ["y", "CHF 90"], ["z", LONG]], "Table"),
         Chart("bars", ["a", "b"], [("n", [3, -2]), ("m", [1, 4])], "Bars"), Chart("lines", ["Jan"], [("", [5])]), Chart("lines", [str(i) for i in range(60)], [("s", [float(i) for i in range(60)])]),
         Chart("shares", [f"part {i}" for i in range(12)], [("n", [float(i) for i in range(12)])]), Graph([("a", "b", "x"), ("b", "c", ""), ("a", "c", "far"), ("c", "a", "back"), ("d", "d2", "")], "Graph"),
         Tree("Home", [Branch("A", ["1.txt"]), Branch("A/B", [f"{i}.txt" for i in range(90)], "why", False), Branch("C/D", ["x"])])]


@pytest.mark.parametrize("part", PARTS, ids=lambda p: f"{type(p).__name__}{getattr(p, 'kind', '')}")
@pytest.mark.parametrize("size", [(1120, 760, 1.0), (640, 420, 1.5)])
def test_every_part_is_drawn_and_scrolls_to_its_end(part: Any, size: tuple[float, float, float]) -> None:
    page = Page(Board("Title " * 30, [part], LONG, [("Yes", "yes")]), *size)
    picture = page.draw()
    assert picture.size == (round(size[0] * size[2]), round(size[1] * size[2])) and page.spots
    for _ in range(60):
        page.scroll(10, 300)
    page.draw()
    assert 0 <= page.scrolled <= max(0, page.tall - page.body[3]) + 1
    top, room = page.body[1], page.body[3]
    assert all(top - 1 <= s.y and s.y + s.h <= top + room + 1 for s in page.spots if s.kind != "action")  # nothing reacts where it is not seen


def test_a_graph_leads_down_also_in_a_circle() -> None:
    level = layers(["a", "b", "c", "d"], [("a", "b"), ("b", "c"), ("c", "a"), ("a", "c"), ("d", "c")])
    assert level["a"] < level["b"] < level["c"] and level["d"] < level["c"]


def test_a_table_is_sorted_by_its_figures() -> None:
    page = Page(Board("T", [Table(["Shop", "Price"], [["a", "CHF 1'200"], ["b", "CHF 90"], ["c", "CHF 340.50"]])]))
    page.draw()
    page.order[0] = (1, False)
    page.draw()
    assert [s.data for s in page.spots if s.kind == "about"] == ["b", "c", "a"]


def test_figures_are_read_and_written_as_people_do() -> None:
    assert [number(t) for t in ("CHF 1'640.50", "1,850", "3,5", "12 %", "1.234,56", "n/a")] == [1640.5, 1850, 3.5, 12, 1234.56, None]
    assert [short(v) for v in (1234567, 1200, 0.25, 3.0)] == ["1.2 M", "1,200", "0.25", "3"] and steps_to(980) == [0, 250, 500, 750, 1000] and len(set(SERIES)) == 8


def _seen(kind: str, columns: list[str], rows: list[list[str]], intro: str = "") -> Seen:
    return Seen(title="T", intro=intro, parts=[SeenPart(kind=kind, title="", columns=columns, rows=rows)])  # type: ignore[arg-type]


def test_a_chart_without_figures_becomes_a_table() -> None:
    assert isinstance(part_of(_seen("bars", ["Shop", "Price"], [["a", "cheap"], ["b", "dear"]]).parts[0]), Table)
    chart = part_of(_seen("bars", ["Shop", "Price"], [["a", "CHF 12"], ["b", "14"]]).parts[0])
    assert isinstance(chart, Chart) and chart.series == [("Price", [12, 14])] and part_of(_seen("graph", [], [["a", "a", ""]]).parts[0]) is None


def test_figures_that_stand_nowhere_are_sent_back() -> None:
    tries = [_seen("table", ["Shop", "Price"], [["a", "CHF 777"]]), _seen("table", ["Shop", "Price"], [["a", "CHF 12"]])]

    class Muse:
        def ask(self, form: type, system: str, user: str, stop: Any = None, think: bool = False) -> Any:
            return tries.pop(0)
    made = composed(Muse(), "the prices", "shop a sells it for CHF 12")  # type: ignore[arg-type]
    assert made is not None and made[1] and not tries and "CHF 12" in as_words(made[0])


def test_a_plan_in_the_window_gets_the_time_it_needs(monkeypatch: pytest.MonkeyPatch) -> None:
    import config
    from types import SimpleNamespace
    from main import Agent
    monkeypatch.setattr(config, "BOARD_WAIT_S", 0.8)
    agent = SimpleNamespace(_answer_time=0.1, _overlay=SimpleNamespace(typing=False), utterances=queue.Queue(), is_speaking=lambda: False, report=lambda *a, **k: None, tray=[], _asks_in_window=True,
                            window=SimpleNamespace(is_open=True, touched=time.monotonic()))
    threading.Timer(0.5, lambda: agent.utterances.put("yes that is ok")).start()
    assert Agent._wait_for_answer(agent) == "yes that is ok"  # type: ignore[arg-type]


@pytest.mark.skipif(sys.platform != "win32", reason="the window is made for Windows")
def test_the_window_itself() -> None:
    """Really opened for a moment; the mouse of the user is not touched, the events go to the window only."""
    from ui.window import Window
    said: "queue.Queue[str]" = queue.Queue()
    edits: list[tuple[str, ...]] = []

    def edit(*step: str) -> Tree | str:
        edits.append(step)
        return Tree("Home", [Branch("A", ["1.txt"]), Branch("Bills", [])], edit=edit)
    window = Window(said.put)
    window.show(Board("Test of the window", [Tree("Home", [Branch("A", ["1.txt", "2.txt"]), Branch("B", [])], edit=edit)], "", [("Do it", "yes"), ("No", "no")], name="t"))

    def call(what: Any) -> Any:
        done: "queue.Queue[Any]" = queue.Queue()
        window._queue.put(("call", lambda root, canvas, entry: done.put(what(root, canvas, entry))))
        return done.get(timeout=5)

    def spot(kind: str, data: Any) -> tuple[int, int]:
        until = time.monotonic() + 5
        while time.monotonic() < until:
            found = next((s for s in (window.page.spots if window.page else []) if s.kind == kind and s.data == data), None)
            if found is not None:
                return round((found.x + found.w / 2) * window.page.scale), round((found.y + found.h / 2) * window.page.scale)  # type: ignore[union-attr]
            time.sleep(0.02)
        raise AssertionError(f"no {kind} {data}")

    def click(x: int, y: int, to: tuple[int, int] | None = None) -> None:
        def events(root: Any, canvas: Any, entry: Any) -> None:
            left, top = canvas.winfo_rootx(), canvas.winfo_rooty()
            canvas.event_generate("<ButtonPress-1>", x=x, y=y, rootx=left + x, rooty=top + y)
            if to is not None:
                for part in (0.5, 1.0):
                    a, b = round(x + (to[0] - x) * part), round(y + (to[1] - y) * part)
                    canvas.event_generate("<B1-Motion>", x=a, y=b, rootx=left + a, rooty=top + b)
            a, b = to or (x, y)
            canvas.event_generate("<ButtonRelease-1>", x=a, y=b, rootx=left + a, rooty=top + b)
        call(events)
    try:
        spot("branch", "B")
        time.sleep(0.3)  # until it has its final size
        click(*spot("item", "1.txt"), to=spot("branch", "B"))
        assert edits == [("move", "1.txt", "A", "B")]
        assert spot("branch", "Bills")  # the new structure is there
        click(*spot("action", "yes"))
        assert said.get(timeout=3) == "yes"

        def write(root: Any, canvas: Any, entry: Any) -> None:
            entry.event_generate("<FocusIn>")
            entry.insert(0, "put them in A")
            entry.event_generate("<<Send>>")
        call(write)
        assert said.get(timeout=3) == "put them in A"
        window.update(Board("Another", [Words("x")], name="other"))
        time.sleep(0.1)
        assert window.page is not None and window.page.board.title == "Test of the window"  # nothing pushes itself forward
    finally:
        window.stop()
    assert not window.is_open and not any(t.name == "window" and t.is_alive() for t in threading.enumerate())
