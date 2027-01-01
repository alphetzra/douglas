"""Voice mode: opened and closed by the user. The microphone is off while it is closed."""

import queue
import threading
import time
from collections.abc import Callable
from typing import Any

import config
from audio.duplex_voice import (
    Audio, DuplexVoice, Engines, Utterance, VoiceUnavailable, load_engines, open_microphone,
)


class VoiceMode:
    """Loads the speech models early, but opens the microphone only on request.

    Opening takes a moment, so all work happens on one thread of its own.
    """

    def __init__(
        self, on_speech_start: Callable[[], None], on_utterance: Callable[[Utterance], None],
        on_change: Callable[[str, DuplexVoice | None, str], None],
        load: Callable[[], Engines] = load_engines,
        microphone: Callable[[Callable[[Audio], None]], Any] = open_microphone,
        on_draft: Callable[[str], None] = lambda text: None,
    ) -> None:
        self._on_speech_start = on_speech_start
        self._on_utterance = on_utterance
        self._on_draft = on_draft
        self._on_change = on_change  # called with "opening", "open", "closed" or "failed"
        self._load = load
        self._microphone = microphone
        self._engines: Engines | None = None
        self._voice: DuplexVoice | None = None
        self._wishes: queue.SimpleQueue[str] = queue.SimpleQueue()
        self._last_used = 0.0
        self._wanted = False  # the user has talked to Douglas since it was started
        self._speaker: DuplexVoice | None = None  # speaks while the microphone is off
        self._thread = threading.Thread(target=self._run, name="voice mode", daemon=True)

    @property
    def is_open(self) -> bool:
        return self._voice is not None

    def start(self) -> None:
        self._thread.start()

    def toggle(self) -> None:
        self._wishes.put("toggle")

    def close(self) -> None:
        self._wishes.put("close")

    def listen_for_answer(self) -> None:
        """Douglas is about to ask something. Whoever talks to it answers by voice, so the microphone opens for that."""
        self.touch()
        if self._wanted and self._voice is None and config.LISTEN_WHEN_ASKING:
            self._wishes.put("listen")

    def stop(self) -> None:
        self._wishes.put("stop")
        if self._thread.is_alive():
            self._thread.join(5)

    def announce(self, text: str) -> None:
        """Say something, with or without the microphone. Never opens it."""
        voice = self._voice
        if voice is not None:
            voice.say(text)
        else:
            self._wishes.put(f"say {text}")

    @property
    def speaking(self) -> bool:
        voice = self._voice or self._speaker
        return voice is not None and voice.speaking

    def quiet(self) -> None:
        for voice in (self._voice, self._speaker):
            if voice is not None:
                voice.stop_speaking()

    def touch(self) -> None:
        """Somebody is still talking or waiting."""
        self._last_used = time.monotonic()

    def expired(self) -> bool:
        return self.is_open and time.monotonic() - self._last_used > config.VOICE_IDLE_S

    def _run(self) -> None:
        try:
            self._engines = self._load()  # early, so that the first click answers quickly
        except VoiceUnavailable:
            pass  # said when the user asks for it
        while (wish := self._wishes.get()) != "stop":
            if wish.startswith("say "):
                self._say(wish[4:])
            elif wish == "listen":
                if self._voice is None:
                    self._open()
            elif self._voice is not None:
                self._close()
            elif wish == "toggle":
                self._wanted = True
                self._open()
        if self._voice is not None:
            self._close()
        if self._speaker is not None:
            self._speaker.stop()

    def _say(self, text: str) -> None:
        if self._voice is not None:
            self._voice.say(text)
            return
        try:
            if self._engines is None:
                self._engines = self._load()
        except VoiceUnavailable:
            return  # it is also shown on the island
        if self._speaker is None:
            self._speaker = DuplexVoice(self._engines, lambda: None, lambda utterance: None)
            self._speaker.start(None)
        self._speaker.say(text)

    def _open(self) -> None:
        if self._speaker is not None:
            self._speaker.stop_speaking()
        self._on_change("opening", None, "")
        voice: DuplexVoice | None = None
        try:
            if self._engines is None:
                self._engines = self._load()
            voice = DuplexVoice(self._engines, self._heard_start, self._on_utterance,
                                self._on_draft)
            voice.start(self._microphone)
        except VoiceUnavailable as error:
            if voice is not None:
                voice.stop()
            self._on_change("failed", None, str(error))
            return
        self.touch()
        self._voice = voice
        self._on_change("open", voice, "")

    def _close(self) -> None:
        voice, self._voice = self._voice, None
        self._on_change("closed", None, "")
        if voice is not None:
            voice.stop()

    def _heard_start(self) -> None:
        self.touch()
        self._on_speech_start()
