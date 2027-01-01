"""The process must be unable to reach anything except loopback."""

import asyncio
import re
import socket
import threading
from pathlib import Path

import httpx
import pytest

import config
from core.airgap import SecurityError
from core.vlm_client import VLMClient

MESSAGE = "Outbound network connection blocked by air-gap policy"


@pytest.mark.parametrize("host", ["8.8.8.8", "example.com", "192.168.1.1", "0.0.0.0",
                                  "127.0.0.1.example.com", "localhost.example.com"])
def test_outbound_connections_raise(host: str) -> None:
    with pytest.raises(SecurityError, match=MESSAGE):
        socket.create_connection((host, 80), timeout=1)
    with socket.socket() as sock, pytest.raises(SecurityError, match=MESSAGE):
        sock.connect((host, 80))
    with socket.socket() as sock, pytest.raises(SecurityError, match=MESSAGE):
        sock.connect_ex((host, 80))


def test_ipv6_outbound_raises() -> None:
    with socket.socket(socket.AF_INET6) as sock, pytest.raises(SecurityError):
        sock.connect(("2001:4860:4860::8888", 53))


def test_dns_and_udp_raise() -> None:
    with pytest.raises(SecurityError):
        socket.getaddrinfo("example.com", 443)
    with pytest.raises(SecurityError):
        socket.gethostbyname("example.com")
    with socket.socket(type=socket.SOCK_DGRAM) as sock, pytest.raises(SecurityError):
        sock.sendto(b"x", ("8.8.8.8", 53))


def test_asyncio_and_httpx_raise() -> None:
    async def connect() -> None:
        await asyncio.open_connection("8.8.8.8", 53)

    with pytest.raises(SecurityError):
        asyncio.run(connect())
    with pytest.raises(SecurityError), httpx.Client(trust_env=False) as client:
        client.get("http://8.8.8.8/")


def test_lock_cannot_be_undone_through_the_original_method() -> None:
    import _socket

    sock = _socket.socket()
    try:
        with pytest.raises(SecurityError):
            sock.connect(("8.8.8.8", 53))
    finally:
        sock.close()


def test_loopback_still_works() -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        accepted = threading.Thread(target=lambda: server.accept()[0].close())
        accepted.start()
        with socket.create_connection(server.getsockname(), timeout=2):
            pass
        accepted.join(2)


@pytest.mark.parametrize("url", ["http://example.com:11434", "http://192.168.0.5:11434",
                                 "http://127.0.0.1@evil.example:11434"])
def test_model_client_refuses_remote_servers(url: str) -> None:
    with pytest.raises(SecurityError):
        VLMClient(url)


def test_offline_environment() -> None:
    import os

    assert os.environ["HF_HUB_OFFLINE"] == "1"
    assert os.environ["TRANSFORMERS_OFFLINE"] == "1"


def test_main_locks_before_any_other_import() -> None:
    first = (config.ROOT / "main.py").read_text(encoding="utf-8").splitlines()[0]
    assert first.startswith("from core.airgap import strict_airgap_lock; strict_airgap_lock()")


def test_source_contains_only_loopback_urls_and_no_unsafe_calls() -> None:
    files = [p for p in config.ROOT.rglob("*.py")
             if not {".venv", "tests"} & set(Path(p).relative_to(config.ROOT).parts)
             and Path(p).relative_to(config.ROOT).parts[0] != "python"]  # the private copy of Python itself
    assert len(files) >= 10
    for path in files:
        source = path.read_text(encoding="utf-8")
        for host in re.findall(r"https?://([^/\s\"':{]+)", source):
            # These pages are only ever handed to Chrome, never opened by Douglas.
            allowed = {"127.0.0.1"} | ({"duckduckgo.com", "en.wikipedia.org"} if path.name == "config.py" else set())
            if path.name in ("sheets.py", "worddoc.py", "office.py", "likeword.py", "design.py", "readback.py"):
                allowed.add("schemas.openxmlformats.org")  # names inside Office files, no address
            if path.name == "services.py":  # the four data services, also only asked by Chrome
                allowed |= {"api.frankfurter.dev", "geocoding-api.open-meteo.com", "api.open-meteo.com", "transport.opendata.ch", "overpass.osm.ch"}
            if path.name == "webdata.py":  # www. and the site that the user named, and an example in the instructions
                allowed |= {"www.", "www.kayak.ch"}
            if path.name == "likeword.py":
                allowed.add("www.w3.org")  # a name as well
            if path.name == "videos.py":  # also only ever shown by Chrome
                allowed.add("www.youtube.com")
            assert host in allowed, f"{path.name} contains {host}"
        assert "shell=True" not in source, path.name
        assert not re.search(r"(?<![\w.])(?:eval|exec)\(", source), path.name
        assert "TODO" not in source, path.name
