"""Lets other programs drop files, pictures, words and links on the island. Only Windows' own parts are used.

Nothing is ever moved: Douglas always answers "copy", so a file dropped here stays where it is.
"""

import ctypes
import io
from collections.abc import Callable
from ctypes import wintypes as w
from typing import Any

import comtypes
from comtypes import COMMETHOD, GUID, STDMETHOD
from PIL import Image

from core import shown

COPY, LINK = 1, 4
_HDROP, _DIB, _WORDS = 15, 8, 13
_IN_MEMORY, _AS_STREAM = 1, 4
_BIGGEST = 60_000_000  # bytes of one thing that is no file yet


class Format(ctypes.Structure):
    _fields_ = [("kind", ctypes.c_ushort), ("device", ctypes.c_void_p), ("aspect", w.DWORD), ("index", w.LONG), ("medium", w.DWORD)]


class Medium(ctypes.Structure):
    _fields_ = [("medium", w.DWORD), ("handle", ctypes.c_void_p), ("owner", ctypes.c_void_p)]


class Data(comtypes.IUnknown):
    """IDataObject, as far as it is needed."""

    _iid_ = GUID("{0000010E-0000-0000-C000-000000000046}")
    _methods_ = [STDMETHOD(ctypes.c_long, "GetData", [ctypes.POINTER(Format), ctypes.POINTER(Medium)]),
                 STDMETHOD(ctypes.c_long, "GetDataHere", [ctypes.POINTER(Format), ctypes.POINTER(Medium)]),
                 STDMETHOD(ctypes.c_long, "QueryGetData", [ctypes.POINTER(Format)])]


class Target(comtypes.IUnknown):
    """IDropTarget. The place comes as two numbers of 32 bits in one of 64."""

    _iid_ = GUID("{00000122-0000-0000-C000-000000000046}")
    _methods_ = [COMMETHOD([], ctypes.HRESULT, "DragEnter", (["in"], ctypes.POINTER(Data)), (["in"], w.DWORD), (["in"], ctypes.c_longlong), (["in"], ctypes.POINTER(w.DWORD))),
                 COMMETHOD([], ctypes.HRESULT, "DragOver", (["in"], w.DWORD), (["in"], ctypes.c_longlong), (["in"], ctypes.POINTER(w.DWORD))),
                 COMMETHOD([], ctypes.HRESULT, "DragLeave"),
                 COMMETHOD([], ctypes.HRESULT, "Drop", (["in"], ctypes.POINTER(Data)), (["in"], w.DWORD), (["in"], ctypes.c_longlong), (["in"], ctypes.POINTER(w.DWORD)))]


class Picture(comtypes.IUnknown):
    """IDropTargetHelper: keeps the little picture of what is dragged in sight above the island."""

    _iid_ = GUID("{4657278B-411B-11D2-839A-00C04FD918D0}")
    _methods_ = [STDMETHOD(ctypes.c_long, "DragEnter", [w.HWND, ctypes.POINTER(Data), ctypes.POINTER(w.POINT), w.DWORD]),
                 STDMETHOD(ctypes.c_long, "DragLeave", []),
                 STDMETHOD(ctypes.c_long, "DragOver", [ctypes.POINTER(w.POINT), w.DWORD]),
                 STDMETHOD(ctypes.c_long, "Drop", [ctypes.POINTER(Data), ctypes.POINTER(w.POINT), w.DWORD])]


def _libraries() -> tuple[Any, Any, Any, Any]:
    ole, kernel, shell, user = (ctypes.WinDLL(n) for n in ("ole32", "kernel32", "shell32", "user32"))
    kernel.GlobalLock.restype, kernel.GlobalLock.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
    kernel.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel.GlobalSize.restype, kernel.GlobalSize.argtypes = ctypes.c_size_t, [ctypes.c_void_p]
    shell.DragQueryFileW.argtypes = [ctypes.c_void_p, w.UINT, w.LPWSTR, w.UINT]
    ole.ReleaseStgMedium.argtypes = [ctypes.POINTER(Medium)]
    ole.RegisterDragDrop.argtypes = [w.HWND, ctypes.c_void_p]
    ole.RevokeDragDrop.argtypes = [w.HWND]
    user.RegisterClipboardFormatW.argtypes = [w.LPCWSTR]
    return ole, kernel, shell, user


class Reader:
    """Takes out of a drop what Douglas can use, the most telling form first."""

    def __init__(self) -> None:
        self.ole, self.kernel, self.shell, user = _libraries()
        self._names, self._contents, self._png = (user.RegisterClipboardFormatW(n) for n in ("FileGroupDescriptorW", "FileContents", "PNG"))

    def offers(self, data: Any) -> bool:
        """Whether there is anything to take, asked before the user lets go."""
        kinds = ((_HDROP, _IN_MEMORY), (self._names, _IN_MEMORY), (self._png, _IN_MEMORY | _AS_STREAM), (_DIB, _IN_MEMORY), (_WORDS, _IN_MEMORY))
        return any(data.QueryGetData(ctypes.byref(Format(kind, None, 1, -1, medium))) == 0 for kind, medium in kinds)

    def take(self, data: Any) -> list[shown.Shown]:
        files = self._with(data, _HDROP, self._paths)
        if files:
            return shown.of_paths(files)
        words = self._with(data, _WORDS, lambda m: self._raw(m).decode("utf-16-le", "replace").split("\0")[0]) or ""
        found = []
        for number, name in enumerate(self._with(data, self._names, lambda m: _file_names(self._raw(m))) or []):
            if name.lower().endswith(".url"):  # a link from the browser: its address stands in the words
                break
            raw = self._with(data, self._contents, self._raw, number)
            item = _of_raw(name, raw) if raw else None
            if item is not None:
                found.append(item)
        if found:
            return found
        for kind in (self._png, _DIB):
            raw = self._with(data, kind, self._raw)
            item = _of_raw("Picture.png", raw if kind == self._png else _bitmap_file(raw)) if raw else None
            if item is not None:
                return [item]
        item = shown.of_text(words)
        return [item] if item is not None else []

    def _with(self, data: Any, kind: int, use: Callable[[Medium], Any], number: int = -1) -> Any:
        medium = Medium()
        if data.GetData(ctypes.byref(Format(kind, None, 1, number, _IN_MEMORY | _AS_STREAM)), ctypes.byref(medium)) != 0:
            return None
        try:
            return use(medium) if medium.handle else None
        finally:
            self.ole.ReleaseStgMedium(ctypes.byref(medium))

    def _paths(self, medium: Medium) -> list[str]:
        paths = []
        for number in range(min(self.shell.DragQueryFileW(medium.handle, 0xFFFFFFFF, None, 0), 200)):
            room = ctypes.create_unicode_buffer(self.shell.DragQueryFileW(medium.handle, number, None, 0) + 1)
            self.shell.DragQueryFileW(medium.handle, number, room, len(room))
            paths.append(room.value)
        return paths

    def _raw(self, medium: Medium) -> bytes:
        if medium.medium == _IN_MEMORY:
            size, place = self.kernel.GlobalSize(medium.handle), self.kernel.GlobalLock(medium.handle)
            try:
                return ctypes.string_at(place, min(size, _BIGGEST)) if place else b""
            finally:
                self.kernel.GlobalUnlock(medium.handle)
        if medium.medium != _AS_STREAM:
            return b""
        # IStream: the fourth and sixth of its functions are Read and Seek.
        table = ctypes.cast(ctypes.cast(medium.handle, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
        read = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, w.ULONG, ctypes.POINTER(w.ULONG))(table[3])
        seek = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_longlong, w.DWORD, ctypes.c_void_p)(table[5])
        seek(medium.handle, 0, 0, None)  # some leave it standing at its end
        room, count, parts, length = ctypes.create_string_buffer(1 << 18), w.ULONG(), [], 0
        while length < _BIGGEST and read(medium.handle, room, len(room), ctypes.byref(count)) >= 0 and count.value:
            parts.append(room.raw[:count.value])
            length += count.value
        return b"".join(parts)


def _file_names(raw: bytes) -> list[str]:
    count = int.from_bytes(raw[:4], "little")
    return [raw[4 + 592 * n + 72:4 + 592 * (n + 1)].decode("utf-16-le", "replace").split("\0")[0] for n in range(min(count, shown.MOST)) if len(raw) >= 4 + 592 * (n + 1)]


def _bitmap_file(raw: bytes) -> bytes:
    """A picture as programs hold it in memory, with the head that a file of it has."""
    head = int.from_bytes(raw[:4], "little")
    bits, how, used = int.from_bytes(raw[14:16], "little"), int.from_bytes(raw[16:20], "little"), int.from_bytes(raw[32:36], "little")
    colours = used * 4 if used else 4 << bits if bits <= 8 else 12 if how == 3 and head == 40 else 0
    return b"BM" + (14 + len(raw)).to_bytes(4, "little") + bytes(4) + (14 + head + colours).to_bytes(4, "little") + raw


def _of_raw(name: str, raw: bytes) -> shown.Shown | None:
    """A picture or a text that comes from another program and is no file. It stays in memory."""
    try:
        with Image.open(io.BytesIO(raw)) as opened:
            opened.load()
            return shown.of_image(opened, name.rsplit(".", 1)[0][:60] or "Picture")
    except (OSError, ValueError, Image.DecompressionBombError):
        pass
    if name.lower().endswith((".txt", ".md", ".csv", ".eml", ".html", ".htm")):
        from core.filetext import _decoded, _mail, _page
        text = _mail(raw) if name.lower().endswith(".eml") else _page(_decoded(raw)) if ".htm" in name.lower() else _decoded(raw)
        item = shown.of_text(text)
        if item is not None:
            item.name = name[:60]
        return item
    return None


class Dropping(comtypes.COMObject):
    """One window that things can be dropped on."""

    _com_interfaces_ = [Target]

    def __init__(self, window: int, over: Callable[[bool], None], given: Callable[[list[shown.Shown]], None]) -> None:
        """``over``: something is held above the window, or no longer. ``given``: it was let go."""
        super().__init__()
        self._window, self._over, self._given = window, over, given
        self._reader = Reader()
        self._usable = False
        self._helper: Any = None
        self._ole = self._reader.ole
        self._ole.OleInitialize(None)
        try:
            self._helper = comtypes.CoCreateInstance(GUID("{4657278A-411B-11D2-839A-00C04FD918D0}"), Picture, 1)
        except OSError:
            pass  # only the little picture is missing then
        pointer = self.QueryInterface(Target)
        problem = self._ole.RegisterDragDrop(window, ctypes.cast(pointer, ctypes.c_void_p))
        if problem:
            raise ctypes.WinError(problem)

    def close(self) -> None:
        self._ole.RevokeDragDrop(self._window)
        self._helper = None

    @staticmethod
    def _point(at: int) -> w.POINT:
        return w.POINT(ctypes.c_int32(at & 0xFFFFFFFF).value, ctypes.c_int32(at >> 32 & 0xFFFFFFFF).value)

    def _answer(self, effect: Any) -> int:
        allowed = effect[0]
        effect[0] = (COPY if allowed & COPY else LINK if allowed & LINK else 0) if self._usable else 0
        return int(effect[0])

    # An exception must not travel through Windows, so each of these ends well in any case.
    def Target_DragEnter(self, this: Any, data: Any, keys: int, at: int, effect: Any) -> int:
        try:
            self._usable = self._reader.offers(data)
            chosen = self._answer(effect)
            if self._helper is not None:
                self._helper.DragEnter(self._window, data, ctypes.byref(self._point(at)), chosen)
            if self._usable:
                self._over(True)
        except Exception as error:  # noqa: BLE001
            print(f"[douglas] Island, something above it: {error!r}", flush=True)
            effect[0] = 0
        return 0

    def Target_DragOver(self, this: Any, keys: int, at: int, effect: Any) -> int:
        chosen = self._answer(effect)
        if self._helper is not None:
            self._helper.DragOver(ctypes.byref(self._point(at)), chosen)
        return 0

    def Target_DragLeave(self, this: Any) -> int:
        try:
            if self._helper is not None:
                self._helper.DragLeave()
            self._over(False)
        except Exception as error:  # noqa: BLE001
            print(f"[douglas] Island: {error!r}", flush=True)
        return 0

    def Target_Drop(self, this: Any, data: Any, keys: int, at: int, effect: Any) -> int:
        try:
            chosen = self._answer(effect)
            if self._helper is not None:
                self._helper.Drop(data, ctypes.byref(self._point(at)), chosen)
            self._given(self._reader.take(data) if chosen else [])
        except Exception as error:  # noqa: BLE001
            print(f"[douglas] Island, something dropped: {error!r}", flush=True)
            effect[0] = 0
            self._given([])
        return 0
