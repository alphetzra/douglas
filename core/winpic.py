"""The picture of one window, also when it is out of sight or behind others. Nothing is clicked or moved."""

from typing import Any


def picture_of_window(window: int) -> Any:
    """What the window shows, without the invisible frame around it, or None."""
    import ctypes
    from ctypes import wintypes

    from PIL import Image
    user, gdi = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
    for function, result, takes in ((user.GetWindowDC, wintypes.HDC, [wintypes.HWND]), (user.ReleaseDC, ctypes.c_int, [wintypes.HWND, wintypes.HDC]), (user.PrintWindow, wintypes.BOOL, [wintypes.HWND, wintypes.HDC, wintypes.UINT]),
                                    (user.GetWindowRect, wintypes.BOOL, [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]), (gdi.CreateCompatibleDC, wintypes.HDC, [wintypes.HDC]),
                                    (gdi.CreateCompatibleBitmap, wintypes.HBITMAP, [wintypes.HDC, ctypes.c_int, ctypes.c_int]), (gdi.SelectObject, wintypes.HGDIOBJ, [wintypes.HDC, wintypes.HGDIOBJ]),
                                    (gdi.DeleteObject, wintypes.BOOL, [wintypes.HGDIOBJ]), (gdi.DeleteDC, wintypes.BOOL, [wintypes.HDC]),
                                    (gdi.GetBitmapBits, wintypes.LONG, [wintypes.HBITMAP, wintypes.LONG, ctypes.c_void_p])):
        function.restype, function.argtypes = result, takes
    box = wintypes.RECT()
    user.GetWindowRect(window, ctypes.byref(box))
    wide, high = box.right - box.left, box.bottom - box.top
    if not (80 < wide < 5000 and 60 < high < 4000):
        return None
    source_dc = user.GetWindowDC(window)
    memory = gdi.CreateCompatibleDC(source_dc)
    bitmap = gdi.CreateCompatibleBitmap(source_dc, wide, high)
    old = gdi.SelectObject(memory, bitmap)
    try:
        user.PrintWindow(window, memory, 2)
        raw = ctypes.create_string_buffer(wide * high * 4)
        gdi.GetBitmapBits(bitmap, len(raw), raw)
        picture = Image.frombuffer("RGB", (wide, high), raw.raw, "raw", "BGRX", 0, 1).copy()
    finally:
        gdi.SelectObject(memory, old)
        gdi.DeleteObject(bitmap)
        gdi.DeleteDC(memory)
        user.ReleaseDC(window, source_dc)
    picture = picture.crop((8, 0, wide - 8, high - 8))  # without the invisible frame around it
    return picture if len(picture.resize((40, 40)).getcolors(1600) or "ab") > 1 else None  # nothing drawn says nothing
