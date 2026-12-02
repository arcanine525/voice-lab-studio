"""Audio helpers: WAV encoding, clip inspection, and voice metadata parsing."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import soundfile as sf

ALLOWED_AUDIO_EXTS = {".wav", ".mp3", ".flac", ".ogg", ".m4a"}
MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MB (matches VieNeu worker limit)
SUPPORTED_SAMPLE_RATES = (48_000, 24_000, 16_000, 8_000)


def pcm16_bytes_to_float32(raw: bytes) -> np.ndarray:
    usable = len(raw) - (len(raw) % 2)
    if usable <= 0:
        return np.zeros(0, dtype=np.float32)
    return np.frombuffer(raw[:usable], dtype="<i2").astype(np.float32) / 32768.0


def write_wav(samples: np.ndarray, path: Path, sample_rate: int) -> float:
    """Peak-limit gently if needed, write PCM_16 WAV, and return duration in seconds."""
    path.parent.mkdir(parents=True, exist_ok=True)
    arr = np.asarray(samples, dtype=np.float32)
    if arr.size:
        peak = float(np.abs(arr).max())
        if peak > 0.99:
            arr = arr * (0.98 / peak)
    sf.write(str(path), arr, sample_rate, subtype="PCM_16")
    return float(len(arr)) / float(sample_rate) if sample_rate else 0.0


def probe_audio_duration(path: Path) -> float | None:
    try:
        info = sf.info(str(path))
        return round(float(info.duration), 2)
    except Exception:  # noqa: BLE001
        return None


def parse_region_from_description(description: str) -> str:
    """Extract Vietnamese region ('Bắc' | 'Trung' | 'Nam') from VieNeu description strings.

    VieNeu descriptions follow ``"<Giới tính> · <Miền> · <Phong cách>"``, where the first
    segment can be ``"Nam"`` (male), so we inspect from the second segment onward first.
    """
    parts = [p.strip() for p in description.split("·")]
    if len(parts) >= 2 and parts[1] in ("Bắc", "Trung", "Nam"):
        return parts[1]
    for part in parts[1:]:
        if part in ("Bắc", "Trung", "Nam"):
            return part
    lower = description.lower()
    if "miền bắc" in lower:
        return "Bắc"
    if "miền trung" in lower:
        return "Trung"
    if "miền nam" in lower:
        return "Nam"
    return ""
