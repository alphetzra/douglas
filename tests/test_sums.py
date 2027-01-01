"""Calculations over tables: code reads and calculates, the query can do nothing but read."""

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from core import sums
from core.sums import NoSum, Sheet, confirmed, load, work_out


class Muse:
    def __init__(self, *answers: str) -> None:
        self.answers, self.asked = list(answers), []

    def compose(self, system: str, user: str, stop: Any) -> str:
        self.asked.append(user)
        return self.answers.pop(0)


@pytest.fixture
def sales(tmp_path: Path) -> Path:
    path = tmp_path / "sales.csv"
    path.write_text("Datum;Laden;Betrag\n03.01.2026;Basel;1'200,50\n04.01.2026;basel ;CHF 99,50\n17.02.2026;Bern;10,00\n;Bern;5,00\n", "utf-8")
    return path


def test_days_money_and_spellings_are_understood(sales: Path) -> None:
    base, about = load([sales])
    assert base.execute('SELECT * FROM sales').fetchall() == [("2026-01-03", "Basel", 1200.5), ("2026-01-04", "Basel", 99.5), ("2026-02-17", "Bern", 10), (None, "Bern", 5)]
    assert '"Betrag": number' in about and "1 empty" in about


def test_american_days_and_points(tmp_path: Path) -> None:
    path = tmp_path / "us.csv"
    path.write_text("day,phone,sum\n01/25/2026,0791234567,\"1,200.50\"\n02/03/2026,0791234568,3\n", "utf-8")
    assert load([path])[0].execute("SELECT * FROM us").fetchall() == [("2026-01-25", "0791234567", 1200.5), ("2026-02-03", "0791234568", 3)]


SUM = 'SHEET: Shops\nSELECT "Laden" AS "Shop", SUM("Betrag") AS "Sum" FROM sales GROUP BY "Laden" ORDER BY 2 DESC;'


def test_two_ways_must_agree(sales: Path) -> None:
    done = work_out(Muse(SUM, SUM.replace("SHEET: Shops", "SHEET: x") + '\nSHEET: Total\nSELECT SUM("Betrag") AS "t" FROM sales;'), "per shop", [sales], lambda: False)  # type: ignore[arg-type]
    assert done.sure and done.sheets[0].rows == [("Basel", 1300.0), ("Bern", 15.0)]
    wrong = SUM.replace("SUM(", "MAX(")
    assert work_out(Muse(SUM, wrong, SUM), "per shop", [sales], lambda: False).sure  # type: ignore[arg-type]
    assert not work_out(Muse(SUM, wrong, SUM.replace("SUM(", "MIN(")), "per shop", [sales], lambda: False).sure  # type: ignore[arg-type]


def test_a_wrong_query_is_corrected(sales: Path) -> None:
    muse = Muse("SELECT wrong FROM sales;", SUM, SUM)
    assert work_out(muse, "per shop", [sales], lambda: False).sure and "no such column" in muse.asked[1]  # type: ignore[arg-type]
    with pytest.raises(NoSum, match="no column for the weather"):
        work_out(Muse("NOT POSSIBLE: there is no column for the weather"), "weather", [sales], lambda: False)  # type: ignore[arg-type]


@pytest.mark.parametrize("query", ["DROP TABLE sales", "DELETE FROM sales", "ATTACH 'x.db' AS x", "PRAGMA table_info(sales)", "CREATE TABLE a (b)", "SELECT load_extension('x')", "INSERT INTO sales VALUES (1,2,3)"])
def test_a_query_can_only_read(sales: Path, query: str) -> None:
    base, _ = load([sales])
    with pytest.raises((sqlite3.Error, NoSum)):
        sums._run(base, query, lambda: False)
    assert base.execute("SELECT COUNT(*) FROM sales").fetchone() == (4,)


def test_an_endless_query_ends(sales: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sums, "_SECONDS", 0.2)
    with pytest.raises(sqlite3.Error):
        sums._run(load([sales])[0], "WITH RECURSIVE a(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM a) SELECT COUNT(*) FROM a", lambda: False)


def test_only_what_both_ways_say_is_kept() -> None:
    main, total, odd = Sheet("a", ["x", "y"], [("b", 1.0), ("c", 2.0)]), Sheet("t", ["t"], [(3.0,)]), Sheet("o", ["o"], [(9.0,)])
    assert confirmed([main, total, odd], [main, Sheet("all", ["t", "n"], [(3.0, 7), (5.0, 8)])]) == [main, total]
    assert confirmed([main], [total]) == [] and confirmed([Sheet("n", ["n"], [("Ann",)])], [Sheet("n", ["n"], [("Bob",)])]) == []


def test_it_is_saved_for_excel_and_as_csv(tmp_path: Path) -> None:
    from core.build.office import read_xlsx
    worked = sums.Worked([Sheet("A/B", ["Name", "Sum"], [("=cmd()", 1200.5), ("b", None)])], True)
    sums.save(worked, tmp_path / "a.xlsx")
    sums.save(worked, tmp_path / "a.csv")
    assert next(iter(read_xlsx(tmp_path / "a.xlsx").values()))["B2"] == 1200.5
    assert "'=cmd()" in (tmp_path / "a.csv").read_text("utf-8-sig") and not (Path.cwd() / ".office").exists()
