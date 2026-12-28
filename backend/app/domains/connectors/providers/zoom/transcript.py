"""Pure functions: a WebVTT transcript to readable text.

Cues are a few words long. They are joined to one paragraph per speaker turn, with the time in
the recording, so that a citation shows who said it and when.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.domains.connectors.sdk.html_text import unescape

_TIMING = re.compile(r"^\s*(?:(\d+):)?(\d{2}):(\d{2})[.,]\d{3}\s+-->")
_VOICE = re.compile(r"^<v(?:\.[^\s>]*)?\s+([^>]+)>")
_TAG = re.compile(r"</?(?:c|i|b|u|v|ruby|rt|lang)(?:[.\s][^>]*)?>|<\d[\d:.]*>")
_SPEAKER = re.compile(r"^([^:\n]{1,100}):\s+(?=\S)")
# A long monologue starts a new paragraph after about this many characters.
_TURN_LENGTH = 1000


@dataclass
class _Turn:
    start: str
    speaker: str
    text: str


def is_vtt(text: str) -> bool:
    return text.lstrip("\ufeff").startswith("WEBVTT")


def vtt_to_text(text: str) -> str:
    """One paragraph per turn: ``[HH:MM:SS] Name: words``. Empty when nobody spoke."""
    turns: list[_Turn] = []
    clean = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    for block in re.split(r"\n[ \t]*\n", clean):
        cue = _cue(block.split("\n"))
        if cue is None:
            continue
        last = turns[-1] if turns else None
        # Words without a name stay without one: Zoom did not recognize who spoke.
        if last and last.speaker == cue.speaker and len(last.text) < _TURN_LENGTH:
            last.text = f"{last.text} {cue.text}"
        else:
            turns.append(cue)
    return "\n\n".join(
        f"[{turn.start}] {turn.speaker}: {turn.text}"
        if turn.speaker
        else f"[{turn.start}] {turn.text}"
        for turn in turns
    )


def _cue(lines: list[str]) -> _Turn | None:
    for number, line in enumerate(lines):
        timing = _TIMING.match(line)
        if timing is None:
            continue
        words = " ".join(part.strip() for part in lines[number + 1 :] if part.strip())
        speaker = ""
        if voice := _VOICE.match(words):
            speaker, words = unescape(voice[1]).strip(), words[voice.end() :]
        words = unescape(_TAG.sub("", words)).strip()
        if not speaker and (named := _SPEAKER.match(words)):
            speaker, words = named[1].strip(), words[named.end() :]
        if not words:
            return None
        hours, minutes, seconds = timing.groups()
        return _Turn(f"{int(hours or 0):02d}:{minutes}:{seconds}", speaker, words)
    return None
