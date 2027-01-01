"""The model that writes programs, on this PC only. It is loaded when there is something to build."""

import json
from collections.abc import Callable, Sequence
from typing import Any
from urllib.parse import urlsplit

import httpx

import config
from core.airgap import SecurityError
from core.vlm_client import ALLOWED_HOSTS, VLMError


class Coder:
    def __init__(self, base_url: str = config.OLLAMA_URL, model: str = config.BUILD_MODEL,
                 transport: httpx.BaseTransport | None = None) -> None:
        if urlsplit(base_url).hostname not in ALLOWED_HOSTS:
            raise SecurityError("The model server must be on 127.0.0.1 or ::1")
        self.model = model
        self._http = httpx.Client(base_url=base_url, trust_env=False, follow_redirects=False,
                                  transport=transport, timeout=httpx.Timeout(config.VLM_TIMEOUT_S, connect=3.0))

    def close(self) -> None:
        self._http.close()

    def available(self) -> bool:
        """Installed, and really on this PC."""
        try:
            entries = self._http.get("/api/tags", timeout=3.0).json().get("models", [])
        except (httpx.HTTPError, ValueError):
            return False
        return any(e.get("name") == self.model and not e.get("remote_host") and not e.get("remote_model")
                   for e in entries)

    def write(self, messages: Sequence[dict[str, Any]], cancelled: Callable[[], bool], seed: int = 0,
              on_lines: Callable[[int], None] = lambda lines: None) -> str | None:
        """The whole answer, or None if the user stopped it."""
        asked = [dict(message) for message in messages]
        asked[0]["content"] += f"\nReasoning strength: {config.BUILD_THINKING}."
        payload = {"model": self.model, "messages": asked, "stream": True, "keep_alive": config.BUILD_KEEP_ALIVE,
                   "options": {"temperature": 0 if seed == 0 else 0.8, "seed": seed + 1,
                               "num_ctx": config.BUILD_CTX, "num_predict": config.BUILD_TOKENS}}
        pieces: list[str] = []
        lines = 0
        try:
            with self._http.stream("POST", "/api/chat", json=payload) as response:
                if response.status_code != 200:
                    raise VLMError(f"Ollama returned {response.status_code}: "
                                   f"{response.read().decode('utf-8', 'replace')[:300]}")
                for line in response.iter_lines():
                    if cancelled():
                        return None
                    if not line:
                        continue
                    chunk = json.loads(line)
                    if "error" in chunk:
                        raise VLMError(f"Ollama error: {chunk['error']}")
                    piece = chunk.get("message", {}).get("content", "")
                    pieces.append(piece)
                    lines += piece.count("\n")
                    if piece.count("\n") and lines % 20 == 0:
                        on_lines(lines)
        except (httpx.HTTPError, json.JSONDecodeError) as error:
            raise VLMError(f"Ollama request failed: {error}") from error
        return "".join(pieces)
