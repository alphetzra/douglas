"""Windows itself, without looking and clicking: windows, sound, brightness, dark mode, desktops, facts.

Every function talks to Windows directly and is done in a moment. What was changed can be read back here, so
that Douglas never has to believe that something worked.
"""

import ctypes
import os
import time
import winreg
from collections.abc import Callable, Sequence
from ctypes import wintypes as w
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import comtypes
from comtypes import COMMETHOD, GUID, HRESULT

Box = tuple[int, int, int, int]  # left, top, right, bottom

_EXPLORER = r"Software\Microsoft\Windows\CurrentVersion\Explorer"
_THEME = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"


@dataclass(frozen=True)
class Win:
    handle: int
    process: str
    title: str
    box: Box  # what one sees, without the invisible frame
    minimized: bool = False
    maximized: bool = False


# --- Sound: the interfaces of the Windows mixer ------------------------------
class _Volume(comtypes.IUnknown):
    _iid_ = GUID("{5CDF2C82-841E-4546-9722-0CF74078229A}")
    _methods_ = [
        COMMETHOD([], HRESULT, "RegisterControlChangeNotify", (["in"], ctypes.c_void_p)),
        COMMETHOD([], HRESULT, "UnregisterControlChangeNotify", (["in"], ctypes.c_void_p)),
        COMMETHOD([], HRESULT, "GetChannelCount", (["out"], ctypes.POINTER(w.UINT))),
        COMMETHOD([], HRESULT, "SetMasterVolumeLevel", (["in"], ctypes.c_float), (["in"], ctypes.c_void_p)),
        COMMETHOD([], HRESULT, "SetMasterVolumeLevelScalar", (["in"], ctypes.c_float), (["in"], ctypes.c_void_p)),
        COMMETHOD([], HRESULT, "GetMasterVolumeLevel", (["out"], ctypes.POINTER(ctypes.c_float))),
        COMMETHOD([], HRESULT, "GetMasterVolumeLevelScalar", (["out"], ctypes.POINTER(ctypes.c_float))),
        COMMETHOD([], HRESULT, "SetChannelVolumeLevel", (["in"], w.UINT), (["in"], ctypes.c_float), (["in"], ctypes.c_void_p)),
        COMMETHOD([], HRESULT, "SetChannelVolumeLevelScalar", (["in"], w.UINT), (["in"], ctypes.c_float), (["in"], ctypes.c_void_p)),
        COMMETHOD([], HRESULT, "GetChannelVolumeLevel", (["in"], w.UINT), (["out"], ctypes.POINTER(ctypes.c_float))),
        COMMETHOD([], HRESULT, "GetChannelVolumeLevelScalar", (["in"], w.UINT), (["out"], ctypes.POINTER(ctypes.c_float))),
        COMMETHOD([], HRESULT, "SetMute", (["in"], w.BOOL), (["in"], ctypes.c_void_p)),
        COMMETHOD([], HRESULT, "GetMute", (["out"], ctypes.POINTER(w.BOOL)))]


class _Device(comtypes.IUnknown):
    _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
    _methods_ = [COMMETHOD([], HRESULT, "Activate", (["in"], ctypes.POINTER(GUID)), (["in"], w.DWORD), (["in"], ctypes.c_void_p),
                           (["out"], ctypes.POINTER(ctypes.c_void_p)))]


class _Devices(comtypes.IUnknown):
    _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
    _methods_ = [
        COMMETHOD([], HRESULT, "EnumAudioEndpoints", (["in"], w.DWORD), (["in"], w.DWORD), (["out"], ctypes.POINTER(ctypes.c_void_p))),
        COMMETHOD([], HRESULT, "GetDefaultAudioEndpoint", (["in"], w.DWORD), (["in"], w.DWORD), (["out"], ctypes.POINTER(ctypes.POINTER(_Device))))]


class _Placement(ctypes.Structure):
    _fields_ = [("length", w.UINT), ("flags", w.UINT), ("show", w.UINT), ("low", w.POINT), ("high", w.POINT), ("normal", w.RECT)]


class _BinInfo(ctypes.Structure):
    _pack_ = 8
    _fields_ = [("size", w.DWORD), ("bytes", ctypes.c_int64), ("items", ctypes.c_int64)]


class _Power(ctypes.Structure):
    _fields_ = [("plugged", ctypes.c_ubyte), ("flag", ctypes.c_ubyte), ("percent", ctypes.c_ubyte), ("saver", ctypes.c_ubyte),
                ("left", w.DWORD), ("full", w.DWORD)]


class _Memory(ctypes.Structure):
    _fields_ = [("length", w.DWORD), ("load", w.DWORD), *[(name, ctypes.c_uint64) for name in (
        "total", "free", "page_total", "page_free", "virtual_total", "virtual_free", "extended")]]


class _BarData(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("window", w.HWND), ("message", w.UINT), ("edge", w.UINT), ("rect", w.RECT), ("value", w.LPARAM)]


class _Panel(ctypes.Structure):
    _fields_ = [("handle", w.HANDLE), ("name", w.WCHAR * 128)]


class Parts:
    """The real Windows. Tests use a stand-in with the same functions."""

    def __init__(self, desktop: Any, hotkey: Callable[[Sequence[str]], None]) -> None:
        self._desktop, self._hotkey = desktop, hotkey
        self._u = ctypes.WinDLL("user32")
        self._dwm, self._shell = ctypes.WinDLL("dwmapi"), ctypes.WinDLL("shell32")
        u, hwnd, i = self._u, w.HWND, ctypes.c_int
        u.SetWindowPos.argtypes = [hwnd, hwnd, i, i, i, i, w.UINT]
        u.GetWindowPlacement.argtypes = [hwnd, ctypes.POINTER(_Placement)]
        u.GetWindowRect.argtypes = [hwnd, ctypes.POINTER(w.RECT)]
        u.GetWindowLongW.argtypes = [hwnd, i]
        u.SendMessageTimeoutW.argtypes = [hwnd, w.UINT, w.WPARAM, w.LPCWSTR, w.UINT, w.UINT, ctypes.c_void_p]
        for name in ("IsIconic", "IsZoomed", "IsWindow", "IsHungAppWindow"):
            getattr(u, name).argtypes = [hwnd]
        u.ShowWindow.argtypes = [hwnd, i]
        self._dwm.DwmGetWindowAttribute.argtypes = [hwnd, w.DWORD, ctypes.c_void_p, w.DWORD]

    # Windows on the screen
    def windows(self) -> list[Win]:
        """Front to back. Windows with a protected title are not even listed."""
        return [Win(h, name, self._desktop._title(h), self.box(h), bool(self._u.IsIconic(h)), bool(self._u.IsZoomed(h)))
                for name, h in self._desktop.app_windows()]

    def box(self, handle: int) -> Box:
        rect = w.RECT()
        if self._dwm.DwmGetWindowAttribute(handle, 9, ctypes.byref(rect), ctypes.sizeof(rect)) != 0:
            self._u.GetWindowRect(handle, ctypes.byref(rect))
        return rect.left, rect.top, rect.right, rect.bottom

    def screens(self) -> list[Box]:
        """The usable area of each screen, without the taskbar, the main one first."""
        class Info(ctypes.Structure):
            _fields_ = [("size", w.DWORD), ("whole", w.RECT), ("work", w.RECT), ("flags", w.DWORD)]
        found: list[tuple[bool, Box]] = []
        kind = ctypes.WINFUNCTYPE(w.BOOL, w.HMONITOR, w.HDC, ctypes.POINTER(w.RECT), w.LPARAM)

        def visit(monitor: int, *_: Any) -> bool:
            info = Info(ctypes.sizeof(Info))
            self._u.GetMonitorInfoW(w.HMONITOR(monitor), ctypes.byref(info))
            r = info.work
            found.append((not info.flags & 1, (r.left, r.top, r.right, r.bottom)))
            return True
        self._u.EnumDisplayMonitors(None, None, kind(visit), 0)
        return [box for _, box in sorted(found)]

    def show(self, handle: int, how: str) -> None:
        self._u.ShowWindow(handle, {"minimize": 6, "maximize": 3, "restore": 9, "quietly": 4}[how])

    def glide(self, moves: Sequence[tuple[int, Box]], seconds: float = 0.24) -> None:
        """All windows move to their places together, slowing down at the end, as things do in the real world."""
        calm = w.BOOL()
        self._u.SystemParametersInfoW(0x1042, 0, ctypes.byref(calm), 0)  # the user may have switched animations off
        plan = []
        for handle, target in moves:
            if self._u.IsIconic(handle) or self._u.IsZoomed(handle):
                self._u.ShowWindow(handle, 9)
            rect, seen = w.RECT(), self.box(handle)
            self._u.GetWindowRect(handle, ctypes.byref(rect))
            frame = seen[0] - rect.left, seen[1] - rect.top, rect.right - seen[2], rect.bottom - seen[3]
            start = rect.left, rect.top, rect.right, rect.bottom
            end = target[0] - frame[0], target[1] - frame[1], target[2] + frame[2], target[3] + frame[3]
            plan.append((handle, start, end))
        began = time.perf_counter()
        # No activation, no change of order, and no waiting for a program that is busy.
        while calm.value and (share := (time.perf_counter() - began) / seconds) < 1:
            eased = 1 - (1 - share) ** 3
            for handle, start, end in plan:
                box = [round(a + (b - a) * eased) for a, b in zip(start, end)]
                self._u.SetWindowPos(handle, None, box[0], box[1], box[2] - box[0], box[3] - box[1], 0x4 | 0x10 | 0x4000)
            time.sleep(0.008)
        for handle, _, end in plan:
            if not self._u.IsHungAppWindow(handle):
                self._u.SetWindowPos(handle, None, end[0], end[1], end[2] - end[0], end[3] - end[1], 0x4 | 0x10)

    def activate(self, handle: int) -> bool:
        return bool(self._desktop.activate(handle))

    def close(self, handle: int) -> None:
        """As with the X: a program with unsaved work still asks."""
        self._desktop.close_window(handle)

    def exists(self, handle: int) -> bool:
        return bool(self._u.IsWindow(handle))

    def hangs(self, handle: int) -> bool:
        return bool(self._u.IsHungAppWindow(handle))

    def on_top(self, handle: int, on: bool | None = None) -> bool:
        if on is not None:
            self._u.SetWindowPos(handle, w.HWND(-1 if on else -2), 0, 0, 0, 0, 0x1 | 0x2 | 0x10)
        return bool(self._u.GetWindowLongW(handle, -20) & 0x8)

    def explorer(self) -> list[tuple[Path, list[Path]]]:
        """The folders that File Explorer shows, the one in front first, with what is selected in each."""
        import comtypes.client
        views = comtypes.client.CreateObject("Shell.Application", dynamic=True).Windows()
        shown: dict[int, tuple[Path, list[Path]]] = {}
        titles = {win.handle: win.title for win in self.windows() if win.process == "explorer" and not win.minimized}
        for i in range(views.Count):
            try:
                view = views.Item(i)
                handle, name = int(view.HWND), str(view.LocationName)
                # Tabs share one window; its title names the one in front.
                if handle in titles and (titles[handle] == name or titles[handle].startswith((f"{name} - ", f"{name} and "))):
                    chosen = view.Document.SelectedItems()
                    place = Path(str(view.Document.Folder.Self.Path))
                    if place.is_dir():
                        shown[handle] = place, [Path(str(chosen.Item(n).Path)) for n in range(chosen.Count)]
            except Exception:  # a window that shows no folder, or was closed meanwhile
                continue
        return [shown[handle] for handle in titles if handle in shown]

    # Sound
    def _mixer(self) -> Any:
        devices = comtypes.CoCreateInstance(GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), _Devices, comtypes.CLSCTX_INPROC_SERVER)
        pointer = devices.GetDefaultAudioEndpoint(0, 1).Activate(_Volume._iid_, comtypes.CLSCTX_INPROC_SERVER, None)
        return ctypes.cast(pointer, ctypes.POINTER(_Volume))

    def volume(self, percent: int | None = None) -> int:
        mixer = self._mixer()
        if percent is not None:
            mixer.SetMasterVolumeLevelScalar(percent / 100, None)
        return round(mixer.GetMasterVolumeLevelScalar() * 100)

    def muted(self, on: bool | None = None) -> bool:
        mixer = self._mixer()
        if on is not None:
            mixer.SetMute(on, None)
        return bool(mixer.GetMute())

    def media_key(self, name: str) -> None:
        code = {"play_pause": 0xB3, "next_track": 0xB0, "previous_track": 0xB1}[name]
        self._u.keybd_event(code, 0, 1, 0)
        self._u.keybd_event(code, 0, 3, 0)

    # Brightness, by the cable of the monitor
    def brightness(self, percent: int | None = None) -> list[int]:
        """Of every screen that can be controlled; an empty list if none can."""
        control = ctypes.WinDLL("dxva2")
        found: list[int] = []
        kind = ctypes.WINFUNCTYPE(w.BOOL, w.HMONITOR, w.HDC, ctypes.POINTER(w.RECT), w.LPARAM)

        def visit(monitor: int, *_: Any) -> bool:
            count = w.DWORD()
            if not control.GetNumberOfPhysicalMonitorsFromHMONITOR(w.HMONITOR(monitor), ctypes.byref(count)) or not count.value:
                return True
            panels = (_Panel * count.value)()
            if not control.GetPhysicalMonitorsFromHMONITOR(w.HMONITOR(monitor), count, panels):
                return True
            for panel in panels:
                low, now, high = w.DWORD(), w.DWORD(), w.DWORD()
                handle = w.HANDLE(panel.handle)
                if control.GetMonitorBrightness(handle, ctypes.byref(low), ctypes.byref(now), ctypes.byref(high)) and high.value > low.value:
                    if percent is not None:
                        control.SetMonitorBrightness(handle, w.DWORD(round(low.value + (high.value - low.value) * percent / 100)))
                        time.sleep(0.06)  # monitors answer slowly
                        control.GetMonitorBrightness(handle, ctypes.byref(low), ctypes.byref(now), ctypes.byref(high))
                    found.append(round((now.value - low.value) * 100 / (high.value - low.value)))
            control.DestroyPhysicalMonitors(count, panels)
            return True
        self._u.EnumDisplayMonitors(None, None, kind(visit), 0)
        return found

    # Looks, kept by Windows in the user's own settings
    def _setting(self, path: str, name: str, value: int | None = None) -> int | None:
        if value is not None:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, value)
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
                return int(winreg.QueryValueEx(key, name)[0])
        except (OSError, ValueError, TypeError):
            return None

    def dark(self, on: bool | None = None) -> bool:
        if on is not None:
            for name in ("AppsUseLightTheme", "SystemUsesLightTheme"):
                self._setting(_THEME, name, int(not on))
            self._tell_everyone("ImmersiveColorSet")
        return self._setting(_THEME, "AppsUseLightTheme") == 0 and self._setting(_THEME, "SystemUsesLightTheme") == 0

    def file_endings(self, shown: bool | None = None) -> bool:
        value = self._setting(rf"{_EXPLORER}\Advanced", "HideFileExt", None if shown is None else int(not shown))
        if shown is not None:
            self._refresh_explorer()
        return value == 0

    def hidden_files(self, shown: bool | None = None) -> bool:
        value = self._setting(rf"{_EXPLORER}\Advanced", "Hidden", None if shown is None else 1 if shown else 2)
        if shown is not None:
            self._refresh_explorer()
        return value == 1

    def taskbar_hides(self, on: bool | None = None) -> bool:
        data = _BarData(ctypes.sizeof(_BarData))
        if on is not None:
            data.value = 1 if on else 2
            self._shell.SHAppBarMessage(10, ctypes.byref(data))
        return bool(self._shell.SHAppBarMessage(4, ctypes.byref(data)) & 1)

    def _tell_everyone(self, what: str) -> None:
        self._u.SendMessageTimeoutW(w.HWND(0xFFFF), 0x1A, 0, what, 2, 300, None)

    def _refresh_explorer(self) -> None:
        self._shell.SHChangeNotify(0x8000000, 0x1000, None, None)
        self._tell_everyone("ShellState")
        for win in self._desktop.app_windows():
            if win[0] == "explorer":
                self._u.PostMessageW(w.HWND(win[1]), 0x111, 41504, 0)  # as F5

    # Virtual desktops
    def desktops(self) -> tuple[int, int]:
        """How many there are and which one is shown, counted from 1; 0 if Windows does not say."""
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{_EXPLORER}\VirtualDesktops") as key:
                every = bytes(winreg.QueryValueEx(key, "VirtualDesktopIDs")[0])
                now = bytes(winreg.QueryValueEx(key, "CurrentVirtualDesktop")[0])
        except OSError:
            return 1, 1
        ids = [every[i:i + 16] for i in range(0, len(every), 16)]
        return max(1, len(ids)), ids.index(now) + 1 if now in ids else 0

    def keys(self, *names: str) -> None:
        self._hotkey(names)

    # Leaving and tidying up
    def lock(self) -> None:
        self._u.LockWorkStation()

    def sleep(self) -> None:
        ctypes.WinDLL("powrprof").SetSuspendState(0, 0, 0)

    def end(self, how: str) -> None:
        """Windows waits ten seconds and lets every program ask about unsaved work."""
        import subprocess
        subprocess.run([str(Path(os.environ["SystemRoot"]) / "System32" / "shutdown.exe"),  # noqa: S603
                        *{"shut_down": ("/s", "/t", "10"), "restart": ("/r", "/t", "10"), "sign_out": ("/l",)}[how]],
                       creationflags=0x08000000, timeout=10, check=True)

    def bin(self) -> tuple[int, int]:
        """Things in the recycle bin, and their size in bytes."""
        info = _BinInfo(ctypes.sizeof(_BinInfo))
        self._shell.SHQueryRecycleBinW(None, ctypes.byref(info))
        return int(info.items), int(info.bytes)

    def empty_bin(self) -> None:
        self._shell.SHEmptyRecycleBinW(None, None, 1 | 2 | 4)  # it was confirmed before, so no second question

    # Facts
    def drives(self) -> list[tuple[str, int, int]]:
        """Letter, free and whole size in bytes of every fixed drive."""
        kernel, found = ctypes.WinDLL("kernel32"), []
        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            free, whole = ctypes.c_uint64(), ctypes.c_uint64()
            if kernel.GetDriveTypeW(f"{letter}:\\") == 3 and kernel.GetDiskFreeSpaceExW(f"{letter}:\\", ctypes.byref(free), ctypes.byref(whole), None):
                found.append((letter, free.value, whole.value))
        return found

    def battery(self) -> int | None:
        power = _Power()
        ctypes.WinDLL("kernel32").GetSystemPowerStatus(ctypes.byref(power))
        return None if power.flag & 128 or power.percent > 100 else int(power.percent)

    def memory(self) -> tuple[int, int]:
        """Free and whole memory in bytes."""
        state = _Memory(ctypes.sizeof(_Memory))
        ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(state))
        return int(state.free), int(state.total)

    def up_for(self) -> int:
        """Seconds since Windows was started."""
        tick = ctypes.WinDLL("kernel32").GetTickCount64
        tick.restype = ctypes.c_uint64
        return int(tick() // 1000)
