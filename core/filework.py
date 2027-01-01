"""Works with the user's real files and folders, by the same function of Windows that File Explorer uses.

Nothing is ever overwritten: a second file of the same name gets a number. Deleting means the recycle bin. Folders
of Windows, of programs and hidden ones are off limits. Every result is checked on the disk.
"""

import ctypes
import os
import re
import shutil
import time
import zipfile
from collections.abc import Callable, Iterable, Sequence
from ctypes import wintypes as w
from pathlib import Path
from typing import Any

from core.winfacts import _KINDS

_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_DEVICE = re.compile(r"(?i)^(?:con|prn|aux|nul|com\d|lpt\d)(?:\.|$)")


class FileTrouble(RuntimeError):
    """What did not work, in words for the user."""


class _Operation(ctypes.Structure):
    _fields_ = [("window", w.HWND), ("what", w.UINT), ("source", ctypes.c_void_p), ("target", ctypes.c_void_p), ("flags", ctypes.c_ushort),
                ("aborted", w.BOOL), ("names", ctypes.c_void_p), ("title", w.LPCWSTR)]


def off_limits(path: Path) -> str:
    """Why a place must not be touched, or nothing."""
    full = Path(os.path.realpath(path))
    system = [Path(p) for name in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData", "ProgramW6432") if (p := os.environ.get(name))]
    if any(full == place or place in full.parents for place in system):
        return "belongs to Windows or a program"
    home = Path(os.path.realpath(Path.home()))
    if home in full.parents or full == home:
        inside = full.relative_to(home).parts
        if inside and (inside[0].startswith(".") or inside[0].lower() == "appdata"):
            return "holds settings of programs"
    elif full.drive.lower() == home.drive.lower() and full.parent != full and home.parent in (full, *full.parents):
        return "belongs to somebody else"
    if full.parent == full:
        return "is a whole drive"
    return ""


def good_name(name: str) -> str:
    name = _BAD.sub(" ", name).strip(" .")
    name = re.sub(r"\s+", " ", name)
    if not name or _DEVICE.match(name) or len(name) > 150:
        raise FileTrouble("That is no name that Windows allows")
    return name


def free(path: Path, taken: Iterable[Path] = ()) -> Path:
    """The path itself, or with a number if something of that name is there already."""
    used, number, wanted = {str(p).lower() for p in taken}, 2, path
    while path.exists() or str(path).lower() in used:
        ending = "" if wanted.is_dir() else wanted.suffix
        path = wanted.with_name(f"{wanted.name.removesuffix(ending)} ({number}){ending}")
        number += 1
    return path


def size_of(paths: Sequence[Path]) -> int:
    total = 0
    for path in paths:
        if path.is_dir():
            total += sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
        else:
            total += path.stat().st_size
    return total


def _windows_does(what: int, sources: Sequence[Path], targets: Sequence[Path]) -> None:
    """Copy (2), move (1), delete to the bin (3), rename (4). Windows shows its own progress if it takes longer."""
    def listed(paths: Sequence[Path]) -> Any:
        return ctypes.create_unicode_buffer("\0".join(map(str, paths)) + "\0\0")
    source, target = listed(sources), listed(targets)
    # Allow undo, no question for new folders and none at all, no picture of an error; several targets.
    flags = 0x40 | 0x200 | 0x10 | 0x400 | (1 if len(targets) > 1 else 0) | (0x4000 if what == 3 else 0)
    operation = _Operation(None, what, ctypes.cast(source, ctypes.c_void_p), ctypes.cast(target, ctypes.c_void_p) if targets else None, flags, False, None, None)
    code = ctypes.WinDLL("shell32").SHFileOperationW(ctypes.byref(operation))
    if operation.aborted:
        raise FileTrouble("It was stopped before the end")
    if code:
        raise FileTrouble({0x20: "One of the files is open in a program. Close it first", 5: "Windows does not allow that", 0x78: "Windows does not allow that"}.get(
            code, "Windows could not do that. Perhaps a file is open in a program"))


def _checked(sources: Sequence[Path], moved: bool) -> None:
    for path in sources:
        problem = off_limits(path)
        if problem:
            raise FileTrouble(f"{path.name or path} {problem}, so I leave it alone")
        if not path.exists():
            raise FileTrouble(f"{path.name} is not there any more")


def make_folder(place: Path, name: str) -> Path:
    problem = off_limits(place / "x")
    if problem:
        raise FileTrouble(f"{place.name} {problem}, so I leave it alone")
    path = place
    for part in re.split(r"[\\/]", name):
        path = path / good_name(part)
    if path.exists():
        raise FileTrouble(f"There is already something called {path.name} in {place.name}")
    path.mkdir(parents=True)
    if not path.is_dir():
        raise FileTrouble("The folder was not made")
    return path


def bring(sources: Sequence[Path], place: Path, copy: bool) -> list[tuple[Path, Path]]:
    """Copy or move into a folder. Returns where each thing was and where it is now."""
    _checked(sources, not copy)
    problem = off_limits(place / "x")
    if problem:
        raise FileTrouble(f"{place.name or place} {problem}, so I leave it alone")
    if not place.is_dir():
        raise FileTrouble(f"There is no folder {place.name}")
    if any(path == place or path in place.parents for path in sources):
        raise FileTrouble("A folder cannot go into itself")
    if not copy:
        sources = [path for path in sources if path.parent != place]
        if not sources:
            raise FileTrouble("They are there already")
    sizes = {path: size_of([path]) for path in sources}
    room = shutil.disk_usage(place).free
    if (copy or sources[0].drive.lower() != place.drive.lower()) and sum(sizes.values()) > room - 200 * 1024**2:
        raise FileTrouble(f"There is not enough room on {place.drive or place}")
    pairs: list[tuple[Path, Path]] = []
    for path in sources:
        pairs.append((path, free(place / path.name, [target for _, target in pairs])))
    _windows_does(2 if copy else 1, [a for a, _ in pairs], [b for _, b in pairs])
    missing = [a.name for a, b in pairs if not b.exists() or size_of([b]) != sizes[a] or (not copy and a.exists())]
    if missing:
        raise FileTrouble(f"{len(missing)} of {len(pairs)} did not arrive completely, for example {missing[0]}")
    return pairs


def rename(path: Path, name: str) -> Path:
    _checked([path], True)
    name = good_name(name)
    if path.is_file() and path.suffix and not name.lower().endswith(path.suffix.lower()):
        name += path.suffix  # the ending says what it is, so it always stays
    target = path.with_name(name)
    if target.exists() and str(target).lower() != str(path).lower():
        raise FileTrouble(f"There is already something called {name}")
    try:
        path.rename(target)
    except PermissionError:
        raise FileTrouble(f"{path.name} is open in a program. Close it first") from None
    if target.name not in {p.name for p in target.parent.iterdir()}:
        raise FileTrouble("The name was not changed")
    return target


def to_bin(paths: Sequence[Path]) -> None:
    _checked(paths, True)
    _windows_does(3, paths, [])
    left = [path.name for path in paths if path.exists()]
    if left:
        raise FileTrouble(f"{left[0]} could not be deleted. Perhaps it is open in a program")


def out_of_bin(paths: Sequence[Path]) -> int:
    """Put things back to where they were deleted from. Returns how many."""
    import comtypes.client
    wanted, done = {str(path).lower() for path in paths}, 0
    items = comtypes.client.CreateObject("Shell.Application", dynamic=True).NameSpace(10).Items()
    for item in [items.Item(i) for i in range(items.Count)]:
        named = f"{item.ExtendedProperty('System.Recycle.DeletedFrom')}\\{item.ExtendedProperty('System.ItemNameDisplay')}"
        ending = Path(str(item.Path)).suffix  # Windows may hide it in the name
        for full in {named.lower(), f"{named}{ending}".lower()} & wanted:
            item.InvokeVerb("undelete")
            until = time.monotonic() + 3
            while time.monotonic() < until and not Path(full).exists():
                time.sleep(0.05)
            done += Path(full).exists()
            wanted.discard(full)
    return done


def pack(paths: Sequence[Path], target: Path, stop: Callable[[], bool]) -> Path:
    _checked(paths, False)
    target = free(target.with_suffix(".zip"))
    part = target.with_suffix(".part")
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in paths:
                for file in ([path] if path.is_file() else sorted(path.rglob("*"))):
                    if stop():
                        raise FileTrouble("It was stopped before the end")
                    archive.write(file, file.relative_to(path.parent))
        with zipfile.ZipFile(part) as archive:
            if archive.testzip() is not None:
                raise FileTrouble("The archive is damaged")
        part.rename(target)
    finally:
        part.unlink(missing_ok=True)
    return target


def unpack(archive: Path, stop: Callable[[], bool]) -> Path:
    """Into a folder of its own beside the archive. Nothing in it can land anywhere else."""
    _checked([archive], False)
    if not zipfile.is_zipfile(archive):
        raise FileTrouble(f"{archive.name} is no zip file")
    target = free(archive.with_suffix(""))
    with zipfile.ZipFile(archive) as opened:
        entries = opened.infolist()
        size = sum(e.file_size for e in entries)
        if size > min(shutil.disk_usage(archive.parent).free - 200 * 1024**2, 100 * max(archive.stat().st_size, 10**7)):
            raise FileTrouble("What is in it is far too large")
        if any(e.flag_bits & 1 for e in entries):
            raise FileTrouble("It is protected with a password")
        target.mkdir()
        root = target.resolve()
        for entry in entries:
            if stop():
                raise FileTrouble("It was stopped before the end")
            if root not in (root / entry.filename).resolve().parents and (root / entry.filename).resolve() != root:
                raise FileTrouble("It wants to put files somewhere else, so I do not open it")
            opened.extract(entry, root)
    return target


# --- Which files are meant -------------------------------------------------------------------
_ALL = re.compile(r"(?i)\b(?:all|every|everything|each|files|pictures|photos|images|videos|films|songs|documents|pdfs|spreadsheets|presentations|programs|archives|zips|folders|screenshots)\b")
_WORDS = {"photo": "pictures", "image": "pictures", "picture": "pictures", "film": "videos", "video": "videos", "song": "music", "music": "music", "document": "documents",
          "spreadsheet": "spreadsheets", "excel": "spreadsheets", "presentation": "presentations", "powerpoint": "presentations", "program": "programs", "archive": "archives", "zip": "archives"}
_FILL = frozenset("the a an my all every each of file files folder folders called named with name in from and that are is this these everything".split())


def meant(text: str, places: Sequence[Path], deep: bool = True) -> list[Path]:
    """The files somebody describes: by an exact name, a kind, an ending or words of the name. One thing must be clear."""
    text = text.strip().strip("'\"")
    folders_only = re.search(r"(?i)\bfolders?\b", text) is not None and not re.search(r"(?i)\bfiles?\b", text)
    here = [entry for place in places for entry in _entries(place)]
    bare = re.sub(r"(?i)^(?:the |my )?(?:file|folder)s? (?:called |named )?|\s+(?:file|folder)$", "", text).strip().lower()
    deeper: list[Path] | None = None

    def below() -> list[Path]:
        nonlocal deeper
        if deeper is None:
            deeper = [entry for folder in here if folder.is_dir() for entry in _entries(folder)] if deep else []
        return deeper
    for group in (lambda: here, below):  # an exact name counts more than anything else
        exact = [p for p in group() if bare in (p.name.lower(), p.stem.lower()) and (p.is_dir() or not folders_only)]
        whole = [p for p in exact if p.name.lower() == bare]  # the folder Holiday, not Holiday.zip
        if exact:
            return _one(whole or exact, text)
    words = [word for word in re.findall(r"[\w-]+", text.lower()) if word not in _FILL]
    kinds = [_WORDS[word.rstrip("s")] for word in words if word.rstrip("s") in _WORDS]
    known = {ending for entry in _KINDS.values() for ending in entry.split()}
    endings = {word.rstrip("s") if word.rstrip("s") in known else word for word in words if word in known or word.rstrip("s") in known}
    allowed = {ending for kind in kinds for ending in _KINDS[kind].split()} | endings
    names = [word for word in words if word.rstrip("s") not in _WORDS and word not in endings and word.rstrip("s") not in endings]

    def fits(path: Path) -> bool:
        return (path.is_dir() if folders_only else not allowed or path.is_file()) and (not allowed or path.suffix.lower().lstrip(".") in allowed) and all(n in path.name.lower() for n in names)
    many = _ALL.search(text) is not None
    if not names and not allowed and not many:
        return []
    found = [p for p in here if fits(p)] or ([] if many and not names else [p for p in below() if fits(p)])
    return found if many else _one(found, text) if found else []


def _one(found: Sequence[Path], text: str) -> list[Path]:
    if len(found) > 1:
        some = ", ".join(f"{p.name} in {p.parent.name}" for p in found[:4])
        raise FileTrouble(f"{len(found)} things fit {text}: {some}. Tell me which one")
    return list(found)


def _entries(place: Path) -> list[Path]:
    try:
        return sorted(p for p in place.iterdir() if p.name.lower() not in ("desktop.ini", "thumbs.db") and not p.name.startswith("~$")
                      and not (p.stat().st_file_attributes & 0x6))  # hidden and system files are nobody's wish
    except OSError:
        return []


def folder_called(name: str, places: Sequence[Path]) -> Path | None:
    """A folder by its name: the ones given, then what is in them, two levels down."""
    wanted = re.sub(r"(?i)^(?:the |my |a |new )*(?:folder )?(?:called |named )?|\s+folder$", "", name.strip()).strip().lower()
    if not wanted:
        return None
    steps = [part.strip() for part in re.split(r"[\\/]", wanted) if part.strip()]
    level = [p for p in places if p.is_dir()]
    for _ in range(4):
        hits = [p for p in level if p.name.lower() == steps[0]]
        for hit in hits:
            for step in steps[1:]:
                hit = next((p for p in _entries(hit) if p.is_dir() and p.name.lower() == step), None)  # type: ignore[assignment]
                if hit is None:
                    break
            if hit is not None:
                if len(steps) == 1 and len(hits) > 1:
                    raise FileTrouble(f"There are {len(hits)} folders called {name}: in {', '.join(p.parent.name for p in hits[:4])}. Tell me which one")
                return hit
        level = [p for place in level[:300] for p in _entries(place) if p.is_dir()]
    return None


def stick() -> Path | None:
    """The USB stick or card, if exactly one is plugged in."""
    kernel = ctypes.WinDLL("kernel32")
    found = [Path(f"{letter}:\\") for letter in "DEFGHIJKLMNOPQRSTUVWXYZ" if kernel.GetDriveTypeW(f"{letter}:\\") == 2 and Path(f"{letter}:\\").exists()]
    return found[0] if len(found) == 1 else None
