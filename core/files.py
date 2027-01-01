"""Moves and copies files between a folder open in File Explorer and its subfolders, at once.

It uses the same Windows function as Explorer, so Ctrl+Z there takes a move back. It never
replaces a file, never leaves the open folder and never reads what a file contains.
"""

import ctypes
import os
import re
import stat
import tempfile
from collections.abc import Sequence
from ctypes import wintypes
from pathlib import Path

import config
from core.airgap import SecurityError

_PROTECTED = frozenset({"windows", "program files", "program files (x86)", "programdata",
                        "appdata", "$recycle.bin", "system volume information"})
_BAD_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]|[. ]$|^\.+$|^$')
_RESERVED = re.compile(r"(?i)^(?:con|prn|aux|nul|com\d|lpt\d)(?:\..*)?$")


class _FileOperation(ctypes.Structure):
    _fields_ = [("window", wintypes.HWND), ("function", wintypes.UINT),
                ("source", ctypes.c_void_p), ("target", ctypes.c_void_p),
                ("flags", ctypes.c_ushort), ("aborted", wintypes.BOOL),
                ("mappings", ctypes.c_void_p), ("title", wintypes.LPCWSTR)]


def check_folder(folder: Path) -> Path:
    """Refuse folders in which a moved file could break Windows, a program or Douglas itself."""
    folder = folder.resolve(strict=True)
    if folder.is_relative_to(Path(tempfile.gettempdir()).resolve()):
        return folder
    names = {part.lower() for part in folder.parts[1:]}
    own = folder.is_relative_to(config.ROOT) and not folder.is_relative_to(config.WORKSPACE_DIR)
    if not names or names & _PROTECTED or any(n.startswith(".") for n in names) or own:
        raise SecurityError(f"files in {folder.name or folder} are not moved automatically")
    return folder


def _find(folder: Path, name: str) -> Path:
    """The entry the user sees as ``name``, whether or not Explorer shows its ending."""
    entries = [entry for entry in folder.iterdir()
               if not entry.stat(follow_symlinks=False).st_file_attributes
               & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM)]
    wanted = name.strip().casefold()
    for matches in ([e for e in entries if e.name.casefold() == wanted],
                    [e for e in entries if e.stem.casefold() == wanted]):
        if len(matches) == 1:
            return matches[0]
        if matches:
            raise ValueError(f"'{name}' could be {', '.join(m.name for m in matches[:5])}; "
                             "give the ending too")
    raise ValueError(f"'{name[:80]}' is not in '{folder.name}', so nothing was moved. It contains: "
                     + ", ".join(e.name for e in entries[:40]))


def _shell(paths: Sequence[Path], target: Path, copy: bool) -> None:
    source = ctypes.create_unicode_buffer("\0".join(map(str, paths)) + "\0")
    destination = ctypes.create_unicode_buffer(str(target) + "\0")
    operation = _FileOperation(
        None, 2 if copy else 1, ctypes.addressof(source), ctypes.addressof(destination),
        # ALLOWUNDO | NOCONFIRMATION | NOERRORUI | SILENT; clashes were ruled out before.
        0x40 | 0x10 | 0x400 | 0x4, False, None, None)
    code = ctypes.WinDLL("shell32").SHFileOperationW(ctypes.byref(operation))
    if code or operation.aborted:
        raise OSError(f"Windows could not {'copy' if copy else 'move'} the files (code {code})")


def move_files(folder: Path, names: Sequence[str], target: str, copy: bool = False) -> str:
    """Move ``names`` from ``folder`` into its subfolder ``target``, creating it if needed.

    Everything is checked first: it moves all of the files or none.
    """
    if not config.IS_WINDOWS:
        raise ValueError("move_files works on Windows only")
    folder = check_folder(folder)
    target = target.strip()
    if _BAD_NAME.search(target) or _RESERVED.match(target):
        raise ValueError(f"'{target[:80]}' is not a valid folder name. Give the name of a "
                         "subfolder of the open folder, not a path")
    into = folder / target
    if into.is_symlink() or into.is_junction():
        raise SecurityError(f"'{target}' leads to another place, so nothing is moved there")
    if into.exists() and not into.is_dir():
        raise ValueError(f"'{target}' is a file, not a folder")
    paths = list(dict.fromkeys(_find(folder, name) for name in names))
    if into in paths:
        raise ValueError(f"'{target}' cannot be moved into itself")
    clashes = [path.name for path in paths if (into / path.name).exists()]
    if clashes:
        raise ValueError(f"'{target}' already contains {', '.join(clashes[:10])}, so nothing was "
                         f"{'copied' if copy else 'moved'}")
    created = not into.exists()
    if created:
        os.mkdir(into)
    if paths:
        _shell(paths, into, copy)
        missing = [p.name for p in paths if not (into / p.name).exists()]
        if missing:
            raise OSError(f"not {'copied' if copy else 'moved'}: {', '.join(missing[:10])}")
    done = (f"{'copied' if copy else 'moved'} {', '.join(p.name for p in paths)} into "
            f"'{into.name}'" if paths else f"'{into.name}' is there")
    return done[:400] + (" (new folder)" if created else "")
