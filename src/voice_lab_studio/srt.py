"""SRT subtitle parser and audio timeline assembler (matching VieNeu's SRT behavior)."""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np

_TIME = re.compile(r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})")
_TAG = re.compile(r"<[^>]+>|\{[^}]+\}")


@dataclass
class Cue:
    index: int
    start_ms: int
    end_ms: int
    text: str


def _ms(m: re.Match[str]) -> int:
    h, mi, s, frac = m.groups()
    frac = (frac + "000")[:3]
    return ((int(h) * 60 + int(mi)) * 60 + int(s)) * 1000 + int(frac)


def format_ms(ms: int) -> str:
    ms = max(0, int(ms))
    hours, rem = divmod(ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1_000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def parse_srt(text: str) -> list[Cue]:
    """Parse an .srt subtitle string into ordered non-empty cues."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    cues: list[Cue] = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue
        ti = next((i for i, ln in enumerate(lines) if "-->" in ln), None)
        if ti is None:
            continue
        first_match = _TIME.search(lines[ti])
        if not first_match:
            continue
        after = lines[ti].split("-->", 1)[1]
        second_match = _TIME.search(after)
        if not second_match:
            continue
        start_ms = _ms(first_match)
        end_ms = max(_ms(second_match), start_ms + 100)
        body = " ".join(_TAG.sub("", ln) for ln in lines[ti + 1 :]).strip()
        body = re.sub(r"\s+", " ", body)
        if not body:
            continue
        cues.append(Cue(index=len(cues) + 1, start_ms=start_ms, end_ms=end_ms, text=body))
    cues.sort(key=lambda c: c.start_ms)
    for i, cue in enumerate(cues, start=1):
        cue.index = i
    return cues


def lay_on_timeline(
    clips: list[np.ndarray], cues: list[Cue], sample_rate: int
) -> tuple[np.ndarray, int, float]:
    """Place clips at their cue start times, pushing later cues rather than overlapping."""
    starts: list[int] = []
    pushed = 0
    max_shift = 0.0
    cursor = 0
    for cue, wave in zip(cues, clips, strict=False):
        want = int(cue.start_ms * sample_rate / 1000)
        at = max(want, cursor)
        if at > want:
            pushed += 1
            max_shift = max(max_shift, (at - want) / sample_rate)
        starts.append(at)
        cursor = at + len(wave)
    total = max((s + len(w) for s, w in zip(starts, clips, strict=False)), default=0)
    out = np.zeros(total + sample_rate // 2, dtype=np.float32)
    for s, w in zip(starts, clips, strict=False):
        out[s : s + len(w)] += w
    return out, pushed, max_shift


def concatenate_clips(clips: list[np.ndarray], sample_rate: int, gap_s: float = 0.5) -> np.ndarray:
    gap = np.zeros(max(0, int(gap_s * sample_rate)), dtype=np.float32)
    parts: list[np.ndarray] = []
    for i, wave in enumerate(clips):
        if i and len(gap):
            parts.append(gap)
        parts.append(wave)
    return np.concatenate(parts) if parts else np.zeros(sample_rate // 2, dtype=np.float32)
