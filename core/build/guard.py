"""Runs a program that the model wrote, shut in: only its own folder, no network, no other programs.

Started as a process of its own: guard.py <folder> <program>. Input files cannot be changed and no result
can silently replace another one. This stops mistakes and simple mischief. It is no virtual machine.
"""

import os
import runpy
import sys

JOB = os.path.realpath(sys.argv[1])
SOURCE = sys.argv[2]
LIBRARY = [os.path.realpath(p) for p in {sys.prefix, sys.base_prefix}]
REFUSED = ("socket.", "subprocess.", "os.system", "os.exec", "os.spawn", "os.startfile", "os.posix_spawn",
           "os.fork", "os.kill", "os.putenv", "os.unsetenv", "os.add_dll_directory", "ctypes.", "winreg.",
           "webbrowser.", "urllib.", "http.", "ftplib.", "smtplib.", "imaplib.", "poplib.", "telnetlib.",
           "msvcrt.", "signal.", "pty.", "mmap.", "sys.remote_exec")
CHANGES = ("os.remove", "os.rename", "os.mkdir", "os.rmdir", "os.link", "os.symlink", "os.truncate",
           "os.chmod", "os.utime", "shutil.", "_winapi.CopyFile2")


def _real(path: object) -> str:
    return os.path.normcase(os.path.realpath(os.fsdecode(path)))  # type: ignore[arg-type]


def _inside(path: object, roots: list[str]) -> bool:
    if isinstance(path, int):
        return True
    real = _real(path)
    return any(real == os.path.normcase(root) or real.startswith(os.path.normcase(root) + os.sep)
               for root in roots)


INPUTS = {_real(os.path.join(folder, name)) for folder, _, names in os.walk(JOB) for name in names}
WRITTEN: set[str] = set()


def _target(path: object, goes_on: bool = False) -> None:
    real = _real(path)
    name = os.path.relpath(real, _real(JOB))
    if real in INPUTS:
        raise PermissionError(f"the input file {name} must not be changed")
    if real in WRITTEN and not goes_on:
        raise PermissionError(f"{name} was already written by this program: two results have the same name "
                              "(Windows ignores capitals), one would be lost")
    WRITTEN.add(real)


def _hook(event: str, args: tuple[object, ...]) -> None:
    if event == "open":
        if args[0] is None or isinstance(args[0], int):
            return
        mode, flags = args[1] if isinstance(args[1], str) else "", args[2] or 0
        writes = any(c in mode for c in "wax+") or bool(
            flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC))  # type: ignore[operator]
        if not _inside(args[0], [JOB] if writes else [JOB, *LIBRARY]):
            raise PermissionError("outside the folder of this job")
        if writes:
            _target(args[0], "a" in mode or "r" in mode)
    elif event in ("os.listdir", "os.scandir", "os.walk", "glob.glob", "os.chdir"):
        if event != "glob.glob" and args and not _inside(args[0] if args[0] is not None else ".", [JOB, *LIBRARY]):
            raise PermissionError("outside the folder of this job")
    elif event.startswith(CHANGES):
        for value in args[:2]:
            if isinstance(value, (str, bytes, os.PathLike)) and not _inside(value, [JOB]):
                raise PermissionError("outside the folder of this job")
        if event in ("_winapi.CopyFile2", "os.rename"):
            _target(args[1])
        elif event in ("os.remove", "os.truncate") and _real(args[0]) in INPUTS:
            raise PermissionError("input files must not be removed or changed")
        elif event == "shutil.rmtree" and any(p.startswith(_real(args[0])) for p in INPUTS):
            raise PermissionError("input files must not be removed")
        if event == "os.rename" and _real(args[0]) in INPUTS:
            raise PermissionError("input files must not be moved; copy them")
    elif event.startswith(REFUSED) or event.startswith("_winapi."):
        raise PermissionError(f"not allowed here: {event}")


if __name__ == "__main__":
    os.chdir(JOB)
    sys.path.insert(0, JOB)
    sys.argv = [SOURCE]
    sys.addaudithook(_hook)
    runpy.run_path(os.path.join(JOB, SOURCE), run_name="__main__")
