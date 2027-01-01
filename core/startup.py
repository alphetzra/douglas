"""Starting from the desktop icon: only one Douglas at a time, and a local model server."""

import ctypes
import os
import subprocess
import threading
import time
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path

import config

_NAME = "Local\\ProjectDouglasIsland"


class SingleDouglas:
    """A second start only wakes the Douglas that is already running."""

    def __init__(self, name: str = _NAME) -> None:
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel32.CreateEventW.restype = wintypes.HANDLE
        self._kernel32.CreateEventW.argtypes = [
            ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        for function in (self._kernel32.SetEvent, self._kernel32.CloseHandle):
            function.argtypes = [wintypes.HANDLE]
        self._kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        ctypes.set_last_error(0)
        self._event = self._kernel32.CreateEventW(None, False, False, name)
        self.is_first = ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS
        self._closing = False
        self._thread: threading.Thread | None = None

    def wake_other(self) -> None:
        self._kernel32.SetEvent(self._event)

    def on_wake(self, action: Callable[[], None]) -> None:
        def wait() -> None:
            while self._kernel32.WaitForSingleObject(self._event, 0xFFFFFFFF) == 0:
                if self._closing:
                    return
                action()

        self._thread = threading.Thread(target=wait, name="second start", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._closing = True
        if self._thread is not None:
            self.wake_other()
            self._thread.join(1)
        self._kernel32.CloseHandle(self._event)


def start_model_server(answers: Callable[[], bool], timeout_s: float = 15.0
                       ) -> subprocess.Popen[bytes] | None:
    """Start Ollama if nothing answers. Returns the process if this call started it."""
    if answers():
        return None
    program = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
    if not program.is_file():
        return None
    server = subprocess.Popen(
        [str(program), "serve"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, creationflags=0x08000000, env=server_environment())
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline and server.poll() is None and not answers():
        time.sleep(0.1)
    return server


def server_environment() -> dict[str, str]:
    """Always the local, cloud-free settings, whatever the user's environment says."""
    return {**os.environ, "OLLAMA_HOST": config.OLLAMA_URL.removeprefix("http://"),
            "OLLAMA_NO_CLOUD": "1", "OLLAMA_FLASH_ATTENTION": "1",
            "OLLAMA_KV_CACHE_TYPE": "q8_0", "OLLAMA_NUM_PARALLEL": "1",
            "OLLAMA_MAX_LOADED_MODELS": "1"}
