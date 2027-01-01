"""Starts Douglas without a terminal window. The desktop icon points here.

It only starts main.py with the normal python.exe, the program the firewall rule in
SETUP_AND_RUN.md blocks, and says so if Douglas cannot start. It uses no network itself.
"""

import ctypes
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main() -> None:
    python = Path(sys.executable).with_name("python.exe")
    try:
        douglas = subprocess.Popen(
            [str(python), str(ROOT / "main.py"), "--from-icon"], cwd=ROOT,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", creationflags=0x08000000)  # no window
        assert douglas.stderr is not None
        last: list[str] = []
        for line in douglas.stderr:  # kept in memory only
            last = [*last[-11:], line.rstrip()]
        failed = douglas.wait() != 0
    except OSError as error:
        last, failed = [str(error)], True
    if failed:
        ctypes.WinDLL("user32").MessageBoxW(
            None, "Douglas stopped.\n\n" + "\n".join(last)[-900:], "Douglas", 0x10)


if __name__ == "__main__":
    main()
