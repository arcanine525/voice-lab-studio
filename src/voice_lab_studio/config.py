"""Configuration for Voice Lab Studio backend."""

from __future__ import annotations

import contextlib
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

from voice_lab_studio.env import load_dotenv


def _env_str(name: str, default: str = "") -> str:
    return os.environ.get(name, "").strip() or default


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw else default


@dataclass(frozen=True)
class StudioSettings:
    worker_url: str = "http://127.0.0.1:8000"
    worker_urls: tuple[str, ...] = ()
    worker_api_key: str | None = field(default=None, repr=False)
    data_dir: Path = Path("studio_data")
    jwt_secret: str = field(default="", repr=False)
    jwt_expire_hours: int = 72
    admin_username: str = "admin"
    admin_email: str = "admin@voicelab.local"
    admin_password: str = field(default="admin123", repr=False)
    default_max_voices: int = 5
    default_max_chars: int = 5000
    cors_origins: tuple[str, ...] = (
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    )
    web_dist_dir: Path = Path("web/dist")
    worker_timeout: float = 300.0

    @property
    def resolved_worker_urls(self) -> tuple[str, ...]:
        """Ordered, deduplicated initial worker URLs (from STUDIO_WORKER_URLS or STUDIO_WORKER_URL)."""
        raw = self.worker_urls if self.worker_urls else (self.worker_url,)
        out: list[str] = []
        seen: set[str] = set()
        for item in raw:
            u = item.strip().rstrip("/")
            if u and u not in seen:
                seen.add(u)
                out.append(u)
        return tuple(out)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "studio.db"

    @property
    def voices_dir(self) -> Path:
        return self.data_dir / "voices"

    @property
    def outputs_dir(self) -> Path:
        return self.data_dir / "outputs"

    def resolve_jwt_secret(self) -> str:
        """Return configured JWT secret or generate & persist a local secret."""
        if self.jwt_secret and self.jwt_secret != "change-me-in-production":
            return self.jwt_secret
        secret_file = self.data_dir / ".jwt_secret"
        if secret_file.is_file():
            saved = secret_file.read_text(encoding="utf-8").strip()
            if saved:
                return saved
        self.data_dir.mkdir(parents=True, exist_ok=True)
        generated = secrets.token_hex(32)
        secret_file.write_text(generated, encoding="utf-8")
        with contextlib.suppress(OSError):
            secret_file.chmod(0o600)
        return generated

    @classmethod
    def from_env(cls, dotenv: Path | None = Path(".env")) -> StudioSettings:
        if dotenv is not None:
            load_dotenv(dotenv)
        worker_url = (
            _env_str("STUDIO_WORKER_URL")
            or _env_str("VOICE_LAB_REMOTE_URL")
            or "http://127.0.0.1:8000"
        ).rstrip("/")
        raw_worker_urls = _env_str("STUDIO_WORKER_URLS", "")
        parsed_urls = tuple(u.strip().rstrip("/") for u in raw_worker_urls.split(",") if u.strip())
        worker_key = _env_str("STUDIO_WORKER_API_KEY") or _env_str("VOICE_LAB_API_KEY") or None
        raw_origins = _env_str(
            "STUDIO_CORS_ORIGINS",
            "http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000,http://127.0.0.1:3000",
        )
        origins = tuple(o.strip() for o in raw_origins.split(",") if o.strip())
        return cls(
            worker_url=parsed_urls[0] if parsed_urls else worker_url,
            worker_urls=parsed_urls,
            worker_api_key=worker_key,
            data_dir=Path(_env_str("STUDIO_DATA_DIR", "studio_data")),
            jwt_secret=_env_str("STUDIO_JWT_SECRET", ""),
            jwt_expire_hours=_env_int("STUDIO_JWT_EXPIRE_HOURS", 72),
            admin_username=_env_str("STUDIO_ADMIN_USERNAME", "admin"),
            admin_email=_env_str("STUDIO_ADMIN_EMAIL", "admin@voicelab.local"),
            admin_password=_env_str("STUDIO_ADMIN_PASSWORD", "admin123"),
            default_max_voices=_env_int("STUDIO_DEFAULT_MAX_VOICES", 5),
            default_max_chars=_env_int("STUDIO_DEFAULT_MAX_CHARS", 5000),
            cors_origins=origins,
            web_dist_dir=Path(_env_str("STUDIO_WEB_DIST_DIR", "web/dist")),
            worker_timeout=float(_env_str("STUDIO_WORKER_TIMEOUT", "300")),
        )
