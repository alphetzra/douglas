"""Speech detection, barge-in and echo handling with simulated audio."""

import threading
import time
from collections.abc import Callable

import numpy as np
import pytest

import config
from audio import duplex_voice as dv
from audio.duplex_voice import Audio, DuplexVoice, Engines, SpeechDetector, Utterance, is_echo


def test_speech_start_and_end() -> None:
    detector = SpeechDetector()
    events = [detector.update(score, 0.1, 0.0) for score in [0.9] * 10 + [0.0] * 30]
    assert events.index("start") == 2  # third frame, 96 ms
    assert events.index("end") == 10 + SpeechDetector.END_FRAMES - 1
    assert SpeechDetector().update(0.9, 0.1, 0.0) is None  # one frame is not speech


def test_own_echo_does_not_interrupt_but_the_user_does() -> None:
    detector = SpeechDetector()
    # Echo at 20% of playback level that the VAD scores as perfect speech.
    assert all(detector.update(1.0, 0.02, 0.1) is None for _ in range(200))
    events = [detector.update(1.0, 0.15, 0.1) for _ in range(5)]
    assert events == [None, None, None, None, "start"]


def test_detector_adapts_after_an_echo_slipped_through() -> None:
    detector = SpeechDetector()
    level = 0.1
    assert "start" in [detector.update(1.0, level, 0.1) for _ in range(6)]
    detector.in_speech = False
    for _ in range(3):
        detector.was_echo()
    assert all(detector.update(1.0, level, 0.1) is None for _ in range(100))


def test_echo_text_matching() -> None:
    spoken = "I need your approval. Click the delete button in the editor."
    assert is_echo("need your approval click delete button", spoken)
    assert not is_echo("no use the other file", spoken)
    assert not is_echo("", spoken)


class Speaker:
    def __init__(self) -> None:
        self.blocks = 0
        self.aborted_at: float | None = None

    def start(self) -> None: ...
    def stop(self) -> None: ...
    def close(self) -> None: ...

    def write(self, data: Audio) -> None:
        self.blocks += 1
        time.sleep(0.02)

    def abort(self) -> None:
        self.aborted_at = time.monotonic()


def wait_for(condition: Callable[[], bool], timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.005)
    return False


class Rig:
    def __init__(self, heard: str) -> None:
        self.speaker = Speaker()
        self.started: list[float] = []
        self.utterances: list[Utterance] = []
        self.lengths: list[int] = []

        def transcribe(audio: Audio) -> str:
            self.lengths.append(len(audio))
            return heard

        self.voice = DuplexVoice(
            Engines(speech_score=lambda frame: 1.0 if np.abs(frame).max() > 0.01 else 0.0,
                    transcribe=transcribe,
                    synthesize=lambda text: (np.full(24_000 * 3, 0.1, np.float32), 24_000),
                    open_output=lambda rate: self.speaker),
            on_speech_start=lambda: self.started.append(time.monotonic()),
            on_utterance=self.utterances.append)
        self.voice.start()

    def frames(self, level: float, count: int) -> None:
        for _ in range(count):
            self.voice.feed(np.full(config.FRAME_SAMPLES, level, np.float32))


def test_user_speech_cuts_off_playback() -> None:
    rig = Rig("use the other file")
    rig.voice.say("First sentence. Second sentence.")
    assert wait_for(lambda: rig.speaker.blocks > 3)
    began = time.monotonic()
    rig.frames(0.5, 10)
    assert wait_for(lambda: rig.speaker.aborted_at is not None)
    assert rig.started and rig.speaker.aborted_at - began < 0.2  # type: ignore[operator]
    rig.frames(0.0, 25)
    assert wait_for(lambda: len(rig.utterances) == 1)
    blocks = rig.speaker.blocks
    time.sleep(0.15)
    assert rig.speaker.blocks == blocks  # the queued second sentence was dropped too
    assert rig.utterances[0].text == "use the other file"
    assert rig.utterances[0].during_playback
    assert rig.lengths[-1] >= 15 * config.FRAME_SAMPLES
    rig.voice.stop()


def test_own_words_are_discarded() -> None:
    rig = Rig("confirm action")
    rig.voice.say("Please confirm action")
    assert wait_for(lambda: rig.speaker.blocks > 3)
    rig.frames(0.5, 10)
    rig.frames(0.0, 25)
    assert wait_for(lambda: len(rig.utterances) == 1)
    assert rig.utterances[0].text == ""
    rig.voice.stop()


def said(heard: str, frames: int) -> tuple[str, int]:
    rig = Rig(heard)
    rig.frames(0.5, frames)
    rig.frames(0.0, 25)
    assert wait_for(lambda: len(rig.utterances) == 1)
    rig.voice.stop()
    return rig.utterances[0].text, len(rig.lengths)


@pytest.mark.parametrize("heard", ["Thank you.", "Thank you very much.", "you", "Thanks for watching!", "Bye.",
                                   "Bye-bye. Thank you.", "R R R R R R", "Oh", "Hey.", "Um", "Hmm."])
def test_phrases_invented_from_noise_are_ignored(heard: str) -> None:
    assert said(heard, 14)[0] == ""


@pytest.mark.parametrize("heard", ["Stop.", "Go on.", "Thank Marta for the flowers", "You can go on",
                                   "Say thank you to Luca by email", "No no no, stop"])
def test_real_requests_are_kept(heard: str) -> None:
    assert said(heard, 14)[0] == heard


def test_a_breath_or_a_click_is_not_even_transcribed() -> None:
    assert said("Thank you.", 5) == ("", 0)


def test_stop_ends_all_threads() -> None:
    rig = Rig("x")
    rig.voice.stop()
    names = {t.name for t in threading.enumerate()}
    assert not {"vad", "stt", "tts"} & names


def test_missing_weights_are_listed_not_downloaded(
        monkeypatch: pytest.MonkeyPatch, tmp_path: object) -> None:
    monkeypatch.setattr(config, "KOKORO_MODEL", config.MODELS_DIR / "absent.onnx")
    with pytest.raises(dv.VoiceUnavailable, match="absent.onnx"):
        dv.load_engines()
