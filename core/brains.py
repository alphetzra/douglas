"""Which model Douglas thinks with. It runs on this PC only."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import config


@dataclass(frozen=True)
class Brain:
    name: str
    model: str
    ctx: int
    tokens: int  # longest answer
    talk_tokens: int
    partly_on_cpu: bool = False
    # Muse writes the parts of a strict answer in alphabetical order when Ollama lays out the question, so
    # the steps would come before the reasons. Douglas lays it out itself. Then it can also skip the thinking.
    own_layout: bool = False
    strength: int = 0  # how long it thinks when it does


BRAINS: dict[str, Brain] = {
    "muse": Brain("Muse", config.BUILD_MODEL, config.BUILD_CTX, config.MAX_OUTPUT_TOKENS, config.TALK_TOKENS,
                  own_layout=True, strength=config.BUILD_THINKING),
    "holo4": Brain("Holo4", config.VLM_MODEL, config.NUM_CTX, config.MAX_OUTPUT_TOKENS, config.TALK_TOKENS,
                   partly_on_cpu=config.VLM_PARTLY_ON_CPU)}


def chosen() -> Brain:
    return BRAINS[config.BRAIN]


# --- Muse's own layout -------------------------------------------------------
_RECIPIENTS = """Use the appropriate recipient for each message:

- "self": private reasoning and tool planning.
- "user": messages that end the assistant turn, such as a completed response or clarification question that waits for the user's reply; do not use for pre-tool updates or partial responses.

# Valid recipients: "self", "user"."""
THINK, ANSWER = "<|start|>assistant to=self<|message|>", "<|start|>assistant to=user<|message|>"
ENDS = ["<|eot|>", "<|eom|>", "<|start|>"]


def harmless(text: str) -> str:
    """Text from pages, files and people must not pass for the marks that separate who says what."""
    return (text.replace("<|", "< |").replace("[img", "[ img").replace("<__media__>", "< __media__>")
            .replace("<image>", "< image>").replace("<video>", "< video>"))


def laid_out(messages: Sequence[dict[str, Any]], strength: int) -> tuple[str, list[str]]:
    """The conversation as Muse was trained to read it, up to where it answers, and its pictures."""
    parts, images = [], []
    for message in messages:
        text = harmless(message["content"])
        if message["role"] == "system" and not parts:
            text += f"\n\nReasoning strength: {strength}.\n\n{_RECIPIENTS}"
        pictures = ""
        for image in message.get("images", ()):
            pictures += f"[img-{len(images)}]"
            images.append(image)
        who = "assistant to=user" if message["role"] == "assistant" else message["role"]
        parts.append(f"<|start|>{who}<|message|>{pictures}{text}<|eot|>")
    return "".join(parts), images
