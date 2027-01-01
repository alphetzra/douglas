"""Jobs that worked are kept and used again on new data, without the model writing anything.

Kept is the program, never your data. It must first get through changed practice data. It is used again only
when the new files look the same way, and the fixed checks run every time.
"""

import csv
import hashlib
import json
import random
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import config
from core.build import engine
from core.privacy_guard import scrub

Shape = dict[str, Any]


def shape(folder: Path) -> Shape:
    """Names, columns and ways of writing in the input files. Another shape was never practised."""
    out: Shape = {}
    for path in sorted(folder.rglob("*")):
        if not path.is_file() or path.name in engine.OWN:
            continue
        name = path.relative_to(folder)
        rows = engine.table_of(path) if len(name.parts) == 1 else None
        if len(name.parts) > 1:
            out["a folder"] = "folder"
        elif rows:
            out[path.suffix.lower() + ":" + "|".join(rows[0]).lower()] = {
                column: sorted({engine.kind(row[i]) for row in rows[1:] if i < len(row)})
                for i, column in enumerate(rows[0])}
        else:
            out[name.as_posix()] = "file"
    return out


def fits(old: Shape, new: Shape) -> str | None:
    if set(old) != set(new):
        return "the files have other columns or names"
    for name, columns in old.items():
        if isinstance(columns, dict):
            for column, kinds in columns.items():
                more = set(new[name][column]) - set(kinds)
                if more:
                    return f"in the column {column} there is now {', '.join(sorted(more))}, which was never practised"
    return None


def practise(folder: Path, seed: int) -> None:
    """Other amounts and another order of rows in the practice files."""
    chance = random.Random(seed)  # noqa: S311
    for path in folder.rglob("*.csv"):
        rows = engine.read_csv(path)
        head = path.read_text("utf-8-sig", errors="replace").split("\n", 1)[0]
        mark = max(",;\t|", key=head.count)
        body = rows[1:]
        chance.shuffle(body)
        for row in body:
            for i, value in enumerate(row):
                m = re.fullmatch(r"(-?)(\d+)([.,])(\d+)", value.strip())
                if m:
                    row[i] = f"{m[1]}{int(m[2]) + chance.randint(1, 40)}{m[3]}{m[4]}"
        with open(path, "w", encoding="utf-8", newline="") as file:
            csv.writer(file, delimiter=mark).writerows([rows[0], *body])


@dataclass(frozen=True)
class Job:
    name: str
    task: str
    shape: Shape
    program: str
    file: Path


class Shelf:
    def __init__(self, folder: Path = config.JOBS_DIR) -> None:
        self._folder = folder

    def jobs(self) -> list[Job]:
        out = []
        for path in sorted(self._folder.glob("*.json")) if self._folder.is_dir() else []:
            try:
                entry = json.loads(path.read_text("utf-8"))
                out.append(Job(entry["name"], entry["task"], entry["shape"], entry["program"], path))
            except (OSError, ValueError, KeyError):
                continue
        return out

    def _run(self, folder: Path, before: set[Path], program: str, task: str) -> str | None:
        error = engine.forbidden(program)
        if error is None:
            (folder / "program.py").write_text(program, "utf-8")
            error = engine.run(folder, "program.py")[0] or engine.faults(folder, before, task)
        return error

    def keep(self, name: str, task: str, program: str, shop: engine.Workshop) -> str | None:
        """None if the job was kept, otherwise why not."""
        first, _ = shop.fresh()
        form = shape(first)
        for seed in (1, 2, 3) if any(isinstance(v, dict) for v in form.values()) else (1,):
            folder, _ = shop.fresh()
            practise(folder, seed)
            error = self._run(folder, set(folder.rglob("*")), program, task)
            if error is not None:
                return error.splitlines()[-1]
        self._folder.mkdir(parents=True, exist_ok=True)
        path = self._folder / (hashlib.sha256((task + json.dumps(form)).encode()).hexdigest()[:12] + ".json")
        path.write_text(json.dumps({"name": name, "task": scrub(task), "shape": form, "program": program,
                                    "kept_on": date.today().isoformat()}, indent=1), "utf-8")
        return None

    def fitting(self, folder: Path) -> list[Job]:
        now = shape(folder)
        return [job for job in self.jobs() if fits(job.shape, now) is None]

    def use(self, job: Job, shop: engine.Workshop) -> engine.Result | None:
        """The finished result, or None if this job has to be done the long way after all."""
        folder, before = shop.fresh()
        if fits(job.shape, shape(folder)) is not None or self._run(folder, before, job.program, job.task):
            return None
        return engine.Result(folder, engine.results(folder, before), True, job.program,
                             ["a practised job, checked again with your data"])

    def forget(self, job: Job) -> None:
        job.file.unlink(missing_ok=True)


def copy_files(paths: list[Path], total: int = config.BUILD_BYTES, most: int = config.BUILD_FILES
               ) -> tuple[Callable[[Path], None], int]:
    """A function that puts copies of the chosen files and folders into a folder. The originals are only read."""
    plan: list[tuple[Path, str]] = []
    size = 0
    for path in paths:
        members = [path] if path.is_file() else [p for p in sorted(path.rglob("*")) if p.is_file()]
        for member in members:
            if member.is_symlink() or member.name.startswith(("~$", ".")) or member.name.lower() == "desktop.ini":
                continue
            size += member.stat().st_size
            plan.append((member, member.name if path.is_file() else f"{path.name}/{member.relative_to(path).as_posix()}"))
            if len(plan) > most or size > total:
                raise ValueError(f"these are too many or too large files for one job (at most {most} files and "
                                 f"{total // 1_000_000} MB)")

    def put(folder: Path) -> None:
        for source, name in plan:
            target = folder / name
            if name in engine.OWN:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
    return put, len(plan)
