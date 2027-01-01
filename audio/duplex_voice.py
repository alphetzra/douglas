"""Full-duplex local voice: Silero VAD, Faster-Whisper STT and Kokoro TTS on the CPU.

Separate threads keep listening independent of everything else:
sound card callback -> VAD -> transcription, plus one for drafts and one for speaking.

Speech is understood while it is still going on. A draft is made every now and then for what can
begin early, and another at each short pause. If that pause turns out to be the end, its text is
already there and nothing is transcribed again.
Audio is held in memory only and never written to disk.
"""

import queue
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Literal, Protocol

import numpy as np
from numpy.typing import NDArray

import config

Audio = NDArray[np.float32]
FRAME_S = config.FRAME_SAMPLES / config.MIC_RATE


class VoiceUnavailable(RuntimeError):
    """Weights or audio devices are missing; the message says which."""


def rms(samples: Audio) -> float:
    return float(np.sqrt(np.mean(np.square(samples)))) if samples.size else 0.0


# --- Speech detection -------------------------------------------------------
class SpeechDetector:
    """Turns per-frame VAD scores into speech start / end events.

    While the agent talks, its own voice reaches the microphone. The detector
    learns how loud that echo is and only accepts clearly louder speech.
    """

    PAUSE_FRAMES = 5  # 160 ms: perhaps the end, so start to transcribe
    REAL_FRAMES = 7  # 224 ms of voice in all; the shortest command has nearly twice as much
    START_FRAMES = 3  # 96 ms
    BARGE_IN_FRAMES = 5  # 160 ms
    END_FRAMES = 19  # 608 ms of silence
    MAX_FRAMES = 940  # 30 s
    ECHO_MARGIN = 2.5

    def __init__(self) -> None:
        self.in_speech = False
        self._coupling = 0.3  # microphone level / playback level
        self._voiced = 0
        self._silent = 0
        self._length = 0
        self._heard = 0  # frames with a clear voice since the speech began

    def update(self, score: float, mic_level: float, playback_level: float
               ) -> Literal["start", "end"] | None:
        if self.in_speech:
            self._length += 1
            self._heard += score >= 0.5
            self._silent = 0 if score >= 0.35 else self._silent + 1
            if self._silent >= self.END_FRAMES or self._length >= self.MAX_FRAMES:
                self.in_speech = False
                self._voiced = 0
                return "end"
            return None

        needed = self.START_FRAMES
        voiced = score >= 0.5
        if playback_level > 0:
            needed = self.BARGE_IN_FRAMES
            louder = mic_level > playback_level * self._coupling * self.ECHO_MARGIN
            voiced = score >= 0.7 and louder
            if not louder:
                ratio = mic_level / playback_level
                self._coupling += 0.05 * (ratio - self._coupling)
                self._coupling = min(max(self._coupling, 0.02), 4.0)
        self._voiced = self._voiced + 1 if voiced else 0
        if self._voiced >= needed:
            self.in_speech, self._silent, self._length = True, 0, 0
            self._heard = needed
            return "start"
        return None

    @property
    def last_voiced(self) -> int:
        """How far into the speech a voice was last heard, in frames."""
        return self._length - self._silent

    @property
    def real(self) -> bool:
        """Whether this is long enough to be a word, not a breath, a click or a cough."""
        return self._heard >= self.REAL_FRAMES

    @property
    def pausing(self) -> bool:
        return self.in_speech and self._silent == self.PAUSE_FRAMES

    def was_echo(self) -> None:
        """The last detection was the agent's own voice: be less sensitive."""
        self._coupling = min(self._coupling * 1.5, 4.0)


# Speech models learned from videos and hear these in noise and in the end of Douglas's own sentences.
# Nothing has to be done for any of them, so they are never a request.
_PHANTOM = re.compile(
    r"(?i)^\W*(?:(?:okay |oh )?thank(?:s| you)(?: (?:so|very) much| a lot| all| guys)?(?: for (?:watching|listening)"
    r"[\w ]*)?|you|bye(?:[ -]?bye)?|see you[\w ]*|(?:please )?(?:like and )?subscribe[\w ]*|the end|h*m+|u+h+|u+m+|[oae]+h+|hey|huh|so|well|"
    r"(\w{1,3})(?:\W+\1){3,})(?:\W+(?:thank you|bye|you))*\W*$")


_VIDEO = re.compile(r"(?i)\b(?:subscribe|in (?:the next|this) video|thanks? (?:you )?(?:very much )?for watching|(?:links?|description) "
                    r"(?:in the description|below)|check out (?:our|the) (?:website|links?|channel)|see you in the next)\b")


def is_phantom(text: str) -> bool:
    return _PHANTOM.match(text) is not None or (_VIDEO.search(text) is not None and len(text.split()) < 16)


def is_echo(heard: str, spoken: str) -> bool:
    """True if most of what was heard is what the agent was saying."""
    a = re.findall(r"\w+", heard.lower())
    b = re.findall(r"\w+", spoken.lower())
    if not a or not b:
        return False
    matched = sum(m.size for m in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())
    return matched / len(a) >= 0.7


# --- Pipeline ---------------------------------------------------------------
class OutputStream(Protocol):
    def write(self, data: Audio) -> Any: ...
    def start(self) -> Any: ...
    def stop(self) -> Any: ...
    def abort(self) -> Any: ...
    def close(self) -> Any: ...


@dataclass(frozen=True)
class Engines:
    """The model calls, injectable so tests need neither weights nor devices."""

    speech_score: Callable[[Audio], float]
    transcribe: Callable[[Audio], str]
    synthesize: Callable[[str], tuple[Audio, int]]
    open_output: Callable[[int], OutputStream]


class Heard(str):
    """What was understood, and how certain the speech model was: 0 is certain, below -0.75 mostly wrong."""

    sure: float = 0.0


HINTS: list[str] = []  # names that were just mentioned, which the speech model would else misspell


@dataclass(frozen=True)
class Utterance:
    text: str  # empty if nothing intelligible was said
    started_at: float
    during_playback: bool
    sure: float = 0.0


@dataclass(frozen=True)
class _Recording:
    audio: Audio
    started_at: float
    during_playback: bool
    spoken: str
    real: bool = True  # enough voice in it to be a word
    key: tuple[int, int] = (0, 0)  # which speech, and up to where a voice was heard
    draft: bool = False


class DuplexVoice:
    PRE_ROLL_FRAMES = 12  # keeps the first syllable
    ECHO_TAIL_S = 0.35  # output latency plus room echo
    BLOCK_S = 0.02
    DRAFT_FRAMES = 38  # 1.2 s between two drafts of uninterrupted speech

    def __init__(
        self, engines: Engines,
        on_speech_start: Callable[[], None], on_utterance: Callable[[Utterance], None],
        on_draft: Callable[[str], None] = lambda text: None,
    ) -> None:
        self._engines = engines
        self._on_draft = on_draft
        self._drafts: queue.Queue[_Recording | None] = queue.Queue(maxsize=1)
        self._speech_number = 0
        self._now: tuple[int, int] = (0, 0)  # the key of what is being said
        self._last_draft = 0
        self._on_speech_start = on_speech_start
        self._on_utterance = on_utterance
        self._detector = SpeechDetector()
        self._frames: queue.Queue[Audio | None] = queue.Queue()
        self._recordings: queue.Queue[_Recording | None] = queue.Queue()
        self._speech: queue.Queue[tuple[int, str] | None] = queue.Queue()
        # The next sentence is made while one is spoken, so that there is no gap between them.
        self._ready: queue.Queue[tuple[int, str, Audio, int] | None] = queue.Queue(maxsize=2)
        self._unsaid = 0  # sentences that are waiting or being spoken
        self._lock = threading.Lock()
        self._generation = 0  # raising it cancels everything queued or playing
        self._levels: deque[tuple[float, float]] = deque(maxlen=64)
        self._spoken: deque[str] = deque(maxlen=4)
        self._pre_roll: deque[Audio] = deque(maxlen=self.PRE_ROLL_FRAMES)
        self._current: list[Audio] = []
        self._started_at = 0.0
        self._during_playback = False
        self._threads: list[threading.Thread] = []
        self._microphone: Any = None
        self._mic_level = 0.0

    # Lifecycle
    def start(self, microphone: Callable[[Callable[[Audio], None]], Any] | None = None) -> None:
        for name, target in (("vad", self._listen), ("stt", self._transcribe),
                             ("draft", self._transcribe_drafts),
                             ("tts", self._synthesize), ("speaker", self._speak)):
            thread = threading.Thread(target=target, name=name, daemon=True)
            thread.start()
            self._threads.append(thread)
        if microphone is not None:
            self._microphone = microphone(self.feed)

    def stop(self) -> None:
        if self._microphone is not None:
            self._microphone.stop()
            self._microphone.close()
            self._microphone = None
        self.stop_speaking()
        for channel in (self._frames, self._recordings, self._speech):
            channel.put(None)
        try:
            self._drafts.get_nowait()  # an old draft must not keep the end from getting in
        except queue.Empty:
            pass
        self._drafts.put(None)
        for thread in self._threads:
            thread.join(3)
        self._threads.clear()

    # Public API, safe from any thread
    def feed(self, frame: Audio) -> None:
        """Accept one 32 ms microphone frame."""
        self._frames.put(frame)

    def say(self, text: str) -> None:
        with self._lock:
            generation = self._generation
        for sentence in re.split(r"(?<=[.!?])\s+", text.strip()):
            if sentence:
                with self._lock:
                    self._unsaid += 1
                self._speech.put((generation, sentence))

    @property
    def speaking(self) -> bool:
        with self._lock:
            return self._unsaid > 0

    def stop_speaking(self) -> None:
        with self._lock:
            self._generation += 1

    def level(self) -> float:
        """How loud Douglas or the user is right now, from 0 to 1, for the display."""
        with self._lock:
            at, playing = self._levels[-1] if self._levels else (0.0, 0.0)
        if time.monotonic() - at < 0.1:
            return min(playing * 6, 1.0)
        return min(max(self._mic_level - 0.004, 0.0) * 16, 1.0)

    def _cancelled(self, generation: int) -> bool:
        with self._lock:
            return generation != self._generation

    def _playback_level(self) -> float:
        horizon = time.monotonic() - self.ECHO_TAIL_S
        with self._lock:
            return max((level for at, level in self._levels if at >= horizon), default=0.0)

    # VAD thread
    def _listen(self) -> None:
        while (frame := self._frames.get()) is not None:
            playback = self._playback_level()
            self._mic_level = rms(frame)
            event = self._detector.update(self._engines.speech_score(frame), self._mic_level,
                                          playback)
            if event == "start":
                self.stop_speaking()
                self._during_playback = playback > 0
                self._started_at = time.monotonic() - self._detector.START_FRAMES * FRAME_S
                self._current = [*self._pre_roll, frame]
                self._speech_number += 1
                self._last_draft = 0
                self._now = self._speech_number, 0
                self._on_speech_start()
            elif event == "end":
                self._recordings.put(self._recording(draft=False))
                self._current = []
            elif self._detector.in_speech:
                self._current.append(frame)
                self._now = self._speech_number, self._detector.last_voiced
                if self._detector.pausing:
                    self._recordings.put(self._recording(draft=True))
                    self._last_draft = len(self._current)
                elif len(self._current) - self._last_draft >= self.DRAFT_FRAMES:
                    self._last_draft = len(self._current)
                    try:
                        self._drafts.put_nowait(self._recording(draft=True))
                    except queue.Full:
                        pass  # still busy with the draft before
            self._pre_roll.append(frame)

    def _recording(self, draft: bool) -> _Recording:
        with self._lock:
            spoken = " ".join(self._spoken)
        return _Recording(np.concatenate(self._current), self._started_at, self._during_playback,
                          spoken, self._detector.real, self._now, draft)

    # Draft thread
    def _transcribe_drafts(self) -> None:
        while (recording := self._drafts.get()) is not None:
            text = self._understand(recording)
            if recording.key[0] == self._now[0] and self._detector.in_speech:
                self._offer(recording, text)

    def _understand(self, recording: _Recording) -> str:
        """What was said, or nothing if it was only a noise."""
        if not recording.real:
            return ""
        text = self._engines.transcribe(recording.audio)
        return "" if is_phantom(text.strip()) else text

    def _offer(self, recording: _Recording, text: str) -> None:
        if text and not (recording.during_playback and is_echo(text, recording.spoken)):
            self._on_draft(text)

    # Transcription thread
    def _transcribe(self) -> None:
        known: tuple[tuple[int, int], str] | None = None
        while (recording := self._recordings.get()) is not None:
            if recording.draft:
                if recording.key == self._now:  # otherwise the user went on talking
                    text = self._understand(recording)
                    known = recording.key, text
                    self._offer(recording, text)
                continue
            text = (known[1] if known is not None and known[0] == recording.key
                    else self._understand(recording))
            if recording.during_playback and is_echo(text, recording.spoken):
                self._detector.was_echo()
                text = ""
            self._on_utterance(Utterance(text.strip(), recording.started_at, recording.during_playback,
                                         getattr(text, "sure", 0.0)))

    # Speaker threads
    def _synthesize(self) -> None:
        while (item := self._speech.get()) is not None:
            generation, sentence = item
            audio, rate = (np.zeros(0, dtype=np.float32), 1) if self._cancelled(generation) else (
                self._engines.synthesize(sentence))
            self._ready.put((generation, sentence, np.asarray(audio, dtype=np.float32), rate))
        self._ready.put(None)

    def _speak(self) -> None:
        while (item := self._ready.get()) is not None:
            generation, sentence, audio, rate = item
            try:
                if not self._cancelled(generation):
                    self._play(audio, rate, sentence, generation)
            finally:
                with self._lock:
                    self._unsaid -= 1

    def _play(self, audio: Audio, rate: int, sentence: str, generation: int) -> None:
        with self._lock:
            self._spoken.append(sentence)
        block = int(rate * self.BLOCK_S)
        stream = self._engines.open_output(rate)
        try:
            stream.start()
            for start in range(0, len(audio), block):
                if self._cancelled(generation):
                    stream.abort()  # drops audio already buffered by the driver
                    return
                chunk = audio[start:start + block]
                with self._lock:
                    self._levels.append((time.monotonic(), max(rms(chunk), 1e-4)))
                stream.write(chunk.reshape(-1, 1))
            stream.stop()
        finally:
            stream.close()


# --- Real engines -----------------------------------------------------------
def missing_weights() -> list[Path]:
    required = [config.WHISPER_DIR / name for name in
                ("model.bin", "config.json", "tokenizer.json", "vocabulary.txt")]
    return [p for p in (*required, config.KOKORO_MODEL, config.KOKORO_VOICES) if not p.is_file()]


def load_engines() -> Engines:
    """Load all models from ./models. Never downloads anything."""
    missing = missing_weights()
    if missing:
        raise VoiceUnavailable("Missing voice weights:\n" + "\n".join(f"  {p}" for p in missing))
    try:
        import onnxruntime
        import sounddevice
        import torch
        from faster_whisper import WhisperModel
        from kokoro_onnx import Kokoro
        from silero_vad import load_silero_vad
    except (ImportError, OSError) as error:
        raise VoiceUnavailable(f"Audio libraries could not be loaded: {error}") from error

    onnxruntime.disable_telemetry_events()
    vad = load_silero_vad(onnx=True)  # weights ship inside the package
    whisper = WhisperModel(str(config.WHISPER_DIR), device="cpu", compute_type="int8",
                           cpu_threads=config.STT_THREADS, num_workers=2, local_files_only=True)
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = config.STT_THREADS
    kokoro = Kokoro.from_session(
        onnxruntime.InferenceSession(str(config.KOKORO_MODEL), options,
                                     providers=["CPUExecutionProvider"]),
        str(config.KOKORO_VOICES))

    def speech_score(frame: Audio) -> float:
        return float(vad(torch.from_numpy(frame), config.MIC_RATE).item())

    def transcribe(audio: Audio) -> str:
        segments, _ = whisper.transcribe(
            audio, language="en", beam_size=1, condition_on_previous_text=False,
            without_timestamps=True, hotwords=", ".join(HINTS[:14]) or None)
        kept = [s for s in segments if s.no_speech_prob < 0.5 and s.avg_logprob > -1.3]
        heard = Heard(" ".join(s.text.strip() for s in kept))
        heard.sure = min((s.avg_logprob for s in kept), default=0.0)
        return heard

    def synthesize(text: str) -> tuple[Audio, int]:
        audio, rate = kokoro.create(text, voice=config.TTS_VOICE, speed=config.TTS_SPEED, lang=config.TTS_LANG)
        return audio, rate

    def open_output(rate: int) -> OutputStream:
        return sounddevice.OutputStream(samplerate=rate, channels=1, dtype="float32",
                                        latency="low")

    return Engines(speech_score, transcribe, synthesize, open_output)


def open_microphone(feed: Callable[[Audio], None]) -> Any:
    """Start the default microphone, delivering 32 ms frames to ``feed``."""
    import sounddevice

    def callback(data: Any, frames: int, when: Any, status: Any) -> None:
        feed(data[:, 0].copy())

    try:
        stream = sounddevice.InputStream(
            samplerate=config.MIC_RATE, blocksize=config.FRAME_SAMPLES, channels=1,
            dtype="float32", latency="low", callback=callback)
        stream.start()
    except sounddevice.PortAudioError as error:
        raise VoiceUnavailable(f"Microphone could not be opened: {error}") from error
    return stream
