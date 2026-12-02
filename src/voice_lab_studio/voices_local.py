"""Project-local registry of cloned voices: ``voices/<slug>.<ext>`` + ``voices/voices.json``.

The SDK can persist voices only into its own package folder, which a reinstall wipes,
so the reference clips are kept here and re-enrolled on first use.
"""

from __future__ import annotations

import json
import re
import shutil
import unicodedata
from pathlib import Path

INDEX = "voices.json"
_ALLOWED = re.compile(r"[^\W_][\w .\-]{0,63}")
AUDIO_EXTS = {".wav", ".mp3", ".flac", ".ogg", ".m4a"}


def slugify(name: str) -> str:
    s = name.replace("đ", "d").replace("Đ", "D")
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-zA-Z0-9]+", "-", s).strip("-").lower()
    return s or "voice"


class VoiceRegistry:
    def __init__(self, root: Path) -> None:
        self.root = root

    @property
    def _index(self) -> Path:
        return self.root / INDEX

    def _load(self) -> dict[str, str]:
        if not self._index.is_file():
            return {}
        return json.loads(self._index.read_text(encoding="utf-8"))

    def _save(self, index: dict[str, str]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self._index.write_text(
            json.dumps(dict(sorted(index.items())), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def names(self) -> list[str]:
        return sorted(self._load())

    def get(self, name: str) -> Path | None:
        file = self._load().get(name)
        return self.root / file if file else None

    def add(self, name: str, clip: Path) -> Path:
        name = name.strip()
        if not _ALLOWED.fullmatch(name):
            raise ValueError("Tên giọng: 1-64 ký tự chữ, số, khoảng trắng, '.', '-' hoặc '_'")
        if not clip.is_file():
            raise FileNotFoundError(clip)
        ext = clip.suffix.lower()
        if ext not in AUDIO_EXTS:
            raise ValueError(
                f"Định dạng không hỗ trợ: {ext} (dùng {', '.join(sorted(AUDIO_EXTS))})"
            )
        index = self._load()
        old = index.get(name)
        dest = self.root / f"{slugify(name)}{ext}"
        self.root.mkdir(parents=True, exist_ok=True)
        if clip.resolve() != dest.resolve():
            shutil.copyfile(clip, dest)
        if old and old != dest.name:
            (self.root / old).unlink(missing_ok=True)
        index[name] = dest.name
        self._save(index)
        return dest

    def remove(self, name: str) -> bool:
        index = self._load()
        file = index.pop(name, None)
        if file is None:
            return False
        (self.root / file).unlink(missing_ok=True)
        self._save(index)
        return True
