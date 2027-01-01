"""Process-wide outbound network lock.

Must be activated before any other import (see the first line of ``main.py``).
Only the literal loopback addresses ``127.0.0.1`` and ``::1`` may be reached.

Scope: this covers Python code in this process. Native libraries and child
processes do not go through Python's ``socket`` module, which is why
SECURITY_AUDIT.md also recommends an OS firewall rule.
"""

import socket
import sys
from typing import Any, Callable

ALLOWED_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1"})
BLOCK_MESSAGE = "Outbound network connection blocked by air-gap policy"

_locked = False


class SecurityError(RuntimeError):
    """Raised when an operation violates the project's security policy."""


def _is_local_family(family: int) -> bool:
    return family == getattr(socket, "AF_UNIX", object())


def _as_text(host: Any) -> Any:
    if isinstance(host, (bytes, bytearray)):
        return bytes(host).decode("ascii", "replace")
    return host


def _check_address(address: Any) -> None:
    host = address[0] if isinstance(address, tuple) and address else address
    if _as_text(host) not in ALLOWED_HOSTS:
        raise SecurityError(BLOCK_MESSAGE)


def _check_lookup(host: Any) -> None:
    # A DNS query is itself outbound traffic, so names are refused unresolved.
    # None / "" are wildcard lookups that never leave the machine.
    if _as_text(host) not in ALLOWED_HOSTS | {None, ""}:
        raise SecurityError(BLOCK_MESSAGE)


def _audit_hook(event: str, args: tuple[Any, ...]) -> None:
    """Interpreter-level backstop; audit hooks cannot be removed once added."""
    if event in ("socket.connect", "socket.sendto", "socket.sendmsg"):
        sock, address = args[0], args[1]
        if address is None or _is_local_family(getattr(sock, "family", -1)):
            return
        _check_address(address)
    elif event in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"):
        _check_lookup(args[0])


def _patch_asyncio_proactor() -> None:
    """Windows asyncio connects through ConnectEx, bypassing socket.connect."""
    if sys.platform != "win32":
        return
    from asyncio import windows_events

    original: Callable[..., Any] = windows_events.IocpProactor.connect

    def guarded(self: Any, conn: socket.socket, address: Any) -> Any:
        _check_address(address)
        return original(self, conn, address)

    windows_events.IocpProactor.connect = guarded  # type: ignore[method-assign]


def strict_airgap_lock() -> None:
    """Block every non-loopback connection for the life of the process."""
    global _locked
    if _locked:
        return

    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_create_connection = socket.create_connection

    def connect(self: socket.socket, address: Any) -> None:
        if not _is_local_family(self.family):
            _check_address(address)
        return real_connect(self, address)

    def connect_ex(self: socket.socket, address: Any) -> int:
        if not _is_local_family(self.family):
            _check_address(address)
        return real_connect_ex(self, address)

    def create_connection(address: Any, *args: Any, **kwargs: Any) -> socket.socket:
        _check_address(address)
        return real_create_connection(address, *args, **kwargs)

    socket.socket.connect = connect  # type: ignore[method-assign]
    socket.socket.connect_ex = connect_ex  # type: ignore[method-assign]
    socket.create_connection = create_connection  # type: ignore[assignment]
    _patch_asyncio_proactor()
    sys.addaudithook(_audit_hook)
    _locked = True


def is_locked() -> bool:
    return _locked
