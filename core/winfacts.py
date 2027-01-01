"""What an expert would look up when a Windows PC is slow, full or broken. Only reads; nothing leaves this PC."""

import ctypes
import os
import re
import subprocess
import time
import winreg
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator, Sequence
from ctypes import wintypes as w
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

_SYSTEM = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
_APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved"


def tool(name: str, *arguments: str, seconds: float = 12.0) -> str:
    """The answer of one of Windows' own command line tools. Never through a shell."""
    try:
        done = subprocess.run([str(_SYSTEM / name), *arguments], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,  # noqa: S603
                              stderr=subprocess.DEVNULL, timeout=seconds, creationflags=0x08000000)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    try:
        return done.stdout.decode("utf-8")
    except UnicodeDecodeError:
        return done.stdout.decode("cp850", "replace")


def size_said(size: float) -> str:
    for unit, step in (("TB", 1024**4), ("GB", 1024**3), ("MB", 1024**2)):
        if size >= step:
            return f"{size / step:.1f} {unit}".replace(".0 ", " ")
    return f"{max(size, 0) / 1024:.0f} KB"


# --- Programs that are running ------------------------------------------------------
@dataclass
class Running:
    name: str
    memory: int  # bytes
    cpu: float  # share of the whole processor, 0 to 100
    count: int = 1


class _Entry(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("usage", w.DWORD), ("pid", w.DWORD), ("heap", ctypes.c_size_t), ("module", w.DWORD), ("threads", w.DWORD),
                ("parent", w.DWORD), ("priority", w.LONG), ("flags", w.DWORD), ("name", w.WCHAR * 260)]


class _Counters(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("faults", w.DWORD), *[(name, ctypes.c_size_t) for name in (
        "peak", "working", "peak_paged", "paged", "peak_other", "other", "commit", "peak_commit", "private")]]


def running(seconds: float = 0.8) -> list[Running]:
    """Every program with what it uses, its processes added up, the busiest first."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = kernel.CreateToolhelp32Snapshot.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    kernel.K32GetProcessMemoryInfo.argtypes = [w.HANDLE, ctypes.c_void_p, w.DWORD]
    kernel.GetProcessTimes.argtypes = [w.HANDLE, *[ctypes.c_void_p] * 4]
    kernel.Process32FirstW.argtypes = kernel.Process32NextW.argtypes = [w.HANDLE, ctypes.c_void_p]

    def look() -> dict[int, tuple[str, float, int]]:
        found: dict[int, tuple[str, float, int]] = {}
        shot = kernel.CreateToolhelp32Snapshot(2, 0)
        entry = _Entry(ctypes.sizeof(_Entry))
        more = kernel.Process32FirstW(shot, ctypes.byref(entry))
        while more:
            handle = kernel.OpenProcess(0x1000, False, entry.pid) if entry.pid else None
            if handle:
                times = [w.FILETIME() for _ in range(4)]
                kernel.GetProcessTimes(handle, *map(ctypes.byref, times))
                used = sum((t.dwHighDateTime << 32 | t.dwLowDateTime) for t in times[2:]) / 1e7
                memory = _Counters(ctypes.sizeof(_Counters))
                kernel.K32GetProcessMemoryInfo(handle, ctypes.byref(memory), ctypes.sizeof(memory))
                found[entry.pid] = entry.name, used, int(memory.private)
                kernel.CloseHandle(handle)
            more = kernel.Process32NextW(shot, ctypes.byref(entry))
        kernel.CloseHandle(shot)
        return found
    first, began = look(), time.monotonic()
    time.sleep(seconds)
    second, passed = look(), time.monotonic() - began
    total: dict[str, Running] = {}
    for pid, (name, used, memory) in second.items():
        share = max(0.0, used - first[pid][1]) / passed / (os.cpu_count() or 1) * 100 if pid in first and first[pid][0] == name else 0.0
        name = name.removesuffix(".exe")
        if name in total:
            total[name].memory += memory
            total[name].cpu += share
            total[name].count += 1
        else:
            total[name] = Running(name, memory, share)
    return sorted(total.values(), key=lambda r: (-r.cpu, -r.memory))


# --- What starts with Windows --------------------------------------------------------------
@dataclass(frozen=True)
class Starter:
    name: str
    on: bool
    path: str  # of the switch in the user's own settings
    ours: bool  # whether it can be switched without administrator rights


def starters() -> list[Starter]:
    found: list[Starter] = []
    places = ((winreg.HKEY_CURRENT_USER, _RUN, "Run"), (winreg.HKEY_LOCAL_MACHINE, _RUN, "Run"),
              (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run", "Run32"))
    for root, path, kind in places:
        try:
            with winreg.OpenKey(root, path) as key:
                names = [winreg.EnumValue(key, i)[0] for i in range(winreg.QueryInfoKey(key)[1])]
        except OSError:
            continue
        found += [Starter(name, _is_on(root, kind, name), rf"{_APPROVED}\{kind}", root == winreg.HKEY_CURRENT_USER) for name in names if name]
    for folder, root in ((Path(os.environ.get("APPDATA", "")), winreg.HKEY_CURRENT_USER), (Path(os.environ.get("ProgramData", "")), winreg.HKEY_LOCAL_MACHINE)):
        place = folder / r"Microsoft\Windows\Start Menu\Programs\Startup"
        if place.is_dir():
            found += [Starter(file.name, _is_on(root, "StartupFolder", file.name), rf"{_APPROVED}\StartupFolder", root == winreg.HKEY_CURRENT_USER)
                      for file in place.iterdir() if file.suffix.lower() != ".ini"]
    return found


def _is_on(root: int, kind: str, name: str) -> bool:
    try:
        with winreg.OpenKey(root, rf"{_APPROVED}\{kind}") as key:
            return not bytes(winreg.QueryValueEx(key, name)[0])[0] & 1
    except (OSError, IndexError):
        return True


def switch_starter(starter: Starter, on: bool) -> bool:
    """As in the task manager: the entry stays and is only switched. Returns whether it worked."""
    if not starter.ours:
        return False
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, starter.path, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, starter.name, 0, winreg.REG_BINARY, bytes([2 if on else 3]) + bytes(11))
    return _is_on(winreg.HKEY_CURRENT_USER, starter.path.rsplit("\\", 1)[-1], starter.name) == on


# --- Files -----------------------------------------------------------------------------------
_KINDS = {"pictures": "jpg jpeg png gif webp heic bmp tif tiff svg", "videos": "mp4 mov mkv avi wmv webm m4v", "music": "mp3 wav flac m4a ogg aac wma",
          "documents": "pdf docx doc odt rtf txt md", "spreadsheets": "xlsx xls csv ods xlsm", "presentations": "pptx ppt odp",
          "programs": "exe msi", "archives": "zip rar 7z tar gz iso", "": ""}
_SKIPPED = frozenset({"appdata", "node_modules", "__pycache__", ".git", ".venv", "venv", "$recycle.bin", "system volume information"})


@dataclass(frozen=True)
class Found:
    path: Path
    size: int
    changed: float


def walk(places: Sequence[Path], stop: Callable[[], bool], seconds: float = 20.0, everything: bool = False) -> Iterator[Found]:
    """Every file below some folders, fast. Links to other places are not followed."""
    until, seen = time.monotonic() + seconds, set()
    waiting = [str(place) for place in places]
    while waiting and not stop() and time.monotonic() < until:
        folder = waiting.pop()
        if folder.lower() in seen:
            continue
        seen.add(folder.lower())
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if not entry.is_junction() and (everything or entry.name.lower() not in _SKIPPED):
                                waiting.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            info = entry.stat(follow_symlinks=False)
                            yield Found(Path(entry.path), info.st_size, info.st_mtime)
                    except OSError:
                        continue
        except OSError:
            continue


def search(places: Sequence[Path], words: str, kind: str, days: int, stop: Callable[[], bool], limit: int = 30) -> list[Found]:
    """Files by parts of their name, kind and age; the best and newest first."""
    wanted = [word for word in re.findall(r"\w+", words.lower()) if word]
    endings = set(_KINDS.get(kind, "").split())
    oldest = time.time() - days * 86400 if days else 0.0
    hits = [file for file in walk(places, stop) if file.changed >= oldest and all(word in file.path.name.lower() for word in wanted)
            and (not endings or file.path.suffix.lower().lstrip(".") in endings)]
    return sorted(hits, key=lambda f: -f.changed)[:limit]


def biggest(places: Sequence[Path], stop: Callable[[], bool], limit: int = 10) -> tuple[list[Found], list[tuple[Path, int]]]:
    """The largest files, and the folders right below the places that hold the most."""
    files: list[Found] = []
    folders: Counter[Path] = Counter()
    for file in walk(places, stop, 40.0, everything=True):
        files.append(file)
        if len(files) > 4000:
            files = sorted(files, key=lambda f: -f.size)[:200]
        for place in places:
            if place in file.path.parents:
                inside = file.path.relative_to(place).parts
                folders[place / inside[0] if len(inside) > 1 else place] += file.size
                break
    return sorted(files, key=lambda f: -f.size)[:limit], folders.most_common(limit)


def twins(places: Sequence[Path], stop: Callable[[], bool]) -> list[list[Found]]:
    """Files that are the same byte for byte, the most wasteful first."""
    import hashlib
    sizes: dict[int, list[Found]] = defaultdict(list)
    for file in walk(places, stop):
        if file.size > 100_000:
            sizes[file.size].append(file)

    def mark(path: Path, whole: bool) -> str:
        sum_ = hashlib.sha256()
        with path.open("rb") as stream:
            while (part := stream.read(1 << 20 if whole else 65536)) and not stop():
                sum_.update(part)
                if not whole:
                    break
        return sum_.hexdigest()
    groups: list[list[Found]] = []
    until = time.monotonic() + 40
    for same in sorted((g for g in sizes.values() if len(g) > 1), key=lambda g: -g[0].size * (len(g) - 1)):
        for whole in (False, True):  # the first part tells most of them apart
            marks: dict[str, list[Found]] = defaultdict(list)
            for file in same:
                try:
                    marks[mark(file.path, whole)].append(file)
                except OSError:
                    continue
            same = [file for group in marks.values() if len(group) > 1 for file in group]
            if not same:
                break
        else:
            groups += [group for group in marks.values() if len(group) > 1]
        if stop() or time.monotonic() > until:
            break
    return groups


def old_rubbish(days: int = 7) -> list[Found]:
    """What programs left in the user's folder for temporary files and have not touched for a week."""
    place = Path(os.environ.get("TEMP", ""))
    if not place.is_dir() or place.name.lower() not in ("temp", "tmp"):
        return []
    limit = time.time() - days * 86400
    return [file for file in walk([place], lambda: False, 15.0, everything=True) if file.changed < limit]


# --- Network, printers, power, system ----------------------------------------------------------
def network() -> dict[str, Any]:
    """Asked of Windows itself; nothing is sent anywhere."""
    import comtypes.client
    try:
        manager = comtypes.client.CreateObject("{DCB00C01-570F-4A9B-8D69-199FDBA5723B}", dynamic=True)
        online = bool(manager.IsConnectedToInternet)
    except Exception:  # the service is off
        online = None
    text = tool("netsh.exe", "wlan", "show", "interfaces")
    name = re.search(r"(?m)^\s*SSID\s*:\s*(.+?)\s*$", text)
    signal = re.search(r"(?m):\s*(\d+)\s*%\s*$", text)
    address = re.search(r"IPv4[^:\n]*:\s*([\d.]+)", tool("ipconfig.exe"))
    return {"online": online, "wifi": name.group(1) if name else "", "signal": int(signal.group(1)) if signal else 0,
            "address": address.group(1) if address else ""}


def printers() -> tuple[list[str], str]:
    """All printers and the one that is used if nothing is said."""
    names, usual = [], ""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows NT\CurrentVersion\Devices") as key:
            names = [winreg.EnumValue(key, i)[0] for i in range(winreg.QueryInfoKey(key)[1])]
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows NT\CurrentVersion\Windows") as key:
            usual = str(winreg.QueryValueEx(key, "Device")[0]).split(",")[0]
    except OSError:
        pass
    return names, usual


def set_printer(name: str) -> bool:
    ctypes.WinDLL("winspool.drv").SetDefaultPrinterW(name)
    return printers()[1] == name


def system() -> dict[str, str]:
    def value(path: str, name: str) -> str:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
                return str(winreg.QueryValueEx(key, name)[0]).strip()
        except OSError:
            return ""
    version = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"
    build = value(version, "CurrentBuildNumber")
    name = value(version, "ProductName")
    return {"windows": f"{name.replace('Windows 10', 'Windows 11') if build.isdigit() and int(build) >= 22000 else name} {value(version, 'DisplayVersion')}, build {build}",
            "processor": re.sub(r"\s+", " ", value(r"HARDWARE\DESCRIPTION\System\CentralProcessor\0", "ProcessorNameString")),
            "graphics": value(r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}\0000", "DriverDesc"),
            "graphics_driver": value(r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}\0000", "DriverVersion")}


def restart_waits() -> bool:
    for path in (r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired",
                 r"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending"):
        try:
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path))
            return True
        except OSError:
            continue
    return False


_SCREEN_OFF, _SLEEP = ("7516b95f-f776-4464-8c53-06167f40cc99", "3c0bc021-c8a8-4e07-a973-6b14cbcb2b7e"), (
    "238c9fa8-0aad-41ed-83f4-97be242c8f20", "29f6c1db-86da-48c5-9fdb-f2b67b1f44da")


def waits(what: str, minutes: int | None = None) -> int | None:
    """After how many minutes the screen turns off or the PC sleeps, 0 for never. Changing needs no administrator."""
    if minutes is not None:
        for power in ("ac", "dc"):
            tool("powercfg.exe", "/change", f"{'monitor' if what == 'screen' else 'standby'}-timeout-{power}", str(minutes))
    numbers = re.findall(r"0x([0-9a-f]{8})", tool("powercfg.exe", "/q", "SCHEME_CURRENT", *(_SCREEN_OFF if what == "screen" else _SLEEP)))
    return int(numbers[-2], 16) // 60 if len(numbers) >= 2 else None


# --- What went wrong lately ------------------------------------------------------------------------
@dataclass(frozen=True)
class Trouble:
    kind: str
    what: str
    last: datetime
    count: int


def troubles(days: int = 7) -> list[Trouble]:
    """Crashes and errors of the last days that matter, from Windows' own records, without a private word in them."""
    since = f"TimeCreated[timediff(@SystemTime) <= {days * 86_400_000}]"
    system_log = tool("wevtutil.exe", "qe", "System", "/f:xml", "/rd:true", "/c:400", "/q:*[System[(Provider[@Name='Microsoft-Windows-WER-SystemErrorReporting' or "
                      f"@Name='Microsoft-Windows-Kernel-Power' or @Name='nvlddmkm' or @Name='disk' or @Name='Ntfs' or @Name='amdkmdag'] and (Level=1 or Level=2 or Level=3) and {since})]]")
    apps = tool("wevtutil.exe", "qe", "Application", "/f:xml", "/rd:true", "/c:400",
                f"/q:*[System[Provider[@Name='Application Error' or @Name='Application Hang'] and {since}]]")
    seen: dict[tuple[str, str], list[datetime]] = defaultdict(list)
    for event in re.findall(r"(?s)<Event .*?</Event>", system_log + apps):
        name = (re.search(r"Provider Name='([^']+)'", event) or ["", ""])[1]
        number = (re.search(r"<EventID[^>]*>(\d+)<", event) or ["", "0"])[1]
        moment = re.search(r"SystemTime='([\d-]+T[\d:]+)", event)
        if moment is None:
            continue
        when = datetime.fromisoformat(f"{moment[1]}+00:00").astimezone().replace(tzinfo=None)
        data = re.findall(r"<Data[^>]*>([^<]*)</Data>", event)
        if name == "Microsoft-Windows-WER-SystemErrorReporting":
            code = (re.search(r"0x0*([0-9a-fA-F]+)", " ".join(data)) or ["", ""])[1].upper()
            if not code:
                continue  # the same crash is recorded a second time with its code
            kind = "blue screen", "graphics driver" if code in ("116", "117", "119", "141", "EA") or re.search(r"(?i)nvlddmkm|amdkmdag|igdkmd", " ".join(data)) else code
        elif name == "Microsoft-Windows-Kernel-Power" and number == "41":
            kind = "sudden shutdown", ""
        elif name in ("nvlddmkm", "amdkmdag"):
            kind = "graphics driver", ""
        elif name in ("disk", "Ntfs"):
            kind = "disk", ""
        elif name.startswith("Application") and data:
            kind = ("froze" if name.endswith("Hang") else "crashed"), Path(data[0]).stem
        else:
            continue
        seen[kind].append(when)
    crashes = [when for (kind, _), times in seen.items() if kind == "blue screen" for when in times]
    if ("sudden shutdown", "") in seen:  # after a blue screen it is no news
        seen[("sudden shutdown", "")] = [t for t in seen[("sudden shutdown", "")] if all(abs((t - c).total_seconds()) > 600 for c in crashes)]
    return sorted((Trouble(kind, what, max(times), len(times)) for (kind, what), times in seen.items() if times), key=lambda t: t.last, reverse=True)
