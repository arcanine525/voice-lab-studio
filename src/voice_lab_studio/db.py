"""SQLite persistence layer for Voice Lab Studio."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from voice_lab_studio.security import hash_password


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id(prefix: str = "") -> str:
    token = uuid.uuid4().hex[:12]
    return f"{prefix}_{token}" if prefix else token


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    display_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'member')),
    status TEXT NOT NULL CHECK (status IN ('pending', 'active', 'disabled')),
    max_cloned_voices INTEGER NOT NULL DEFAULT 5,
    max_chars_per_request INTEGER NOT NULL DEFAULT 5000,
    created_at TEXT NOT NULL,
    approved_at TEXT,
    approved_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    last_login_at TEXT
);

CREATE TABLE IF NOT EXISTS voices (
    id TEXT PRIMARY KEY,
    worker_voice_id TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    scope TEXT NOT NULL CHECK (scope IN ('preset', 'shared', 'private')),
    owner_user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    audio_path TEXT,
    gender TEXT NOT NULL DEFAULT '',
    region TEXT NOT NULL DEFAULT '',
    denoise INTEGER NOT NULL DEFAULT 1,
    is_enabled INTEGER NOT NULL DEFAULT 1,
    is_default INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_voices_scope ON voices(scope);
CREATE INDEX IF NOT EXISTS idx_voices_owner ON voices(owner_user_id);

CREATE TABLE IF NOT EXISTS generations (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('tts', 'temp_clone', 'batch', 'srt')),
    voice_id TEXT REFERENCES voices(id) ON DELETE SET NULL,
    voice_name_snapshot TEXT NOT NULL,
    text_preview TEXT NOT NULL,
    input_text TEXT NOT NULL,
    params_json TEXT NOT NULL DEFAULT '{}',
    audio_path TEXT,
    zip_path TEXT,
    duration_seconds REAL NOT NULL DEFAULT 0,
    elapsed_seconds REAL NOT NULL DEFAULT 0,
    rtf REAL NOT NULL DEFAULT 0,
    char_count INTEGER NOT NULL DEFAULT 0,
    sample_rate INTEGER NOT NULL DEFAULT 48000,
    source TEXT NOT NULL DEFAULT 'web' CHECK (source IN ('web', 'mcp')),
    meta_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_generations_user_created
    ON generations(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS api_keys (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    key_prefix TEXT NOT NULL,
    key_hash TEXT NOT NULL UNIQUE,
    last_used_at TEXT,
    revoked_at TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_api_keys_user ON api_keys(user_id);
CREATE INDEX IF NOT EXISTS idx_api_keys_hash ON api_keys(key_hash);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('batch', 'srt')),
    status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'completed', 'cancelled', 'failed')),
    total_items INTEGER NOT NULL DEFAULT 0,
    completed_items INTEGER NOT NULL DEFAULT 0,
    current_label TEXT NOT NULL DEFAULT '',
    generation_id TEXT REFERENCES generations(id) ON DELETE SET NULL,
    result_meta_json TEXT NOT NULL DEFAULT '{}',
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_jobs_user_created ON jobs(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS audit_logs (
    id TEXT PRIMARY KEY,
    user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    username_snapshot TEXT NOT NULL,
    action TEXT NOT NULL,
    target_type TEXT NOT NULL DEFAULT '',
    target_id TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL,
    meta_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_logs(created_at DESC);

CREATE TABLE IF NOT EXISTS tts_workers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    base_url TEXT NOT NULL UNIQUE,
    api_key TEXT NOT NULL DEFAULT '',
    is_enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tts_workers_enabled ON tts_workers(is_enabled, created_at ASC);
"""


class StudioDB:
    """Thread-safe SQLite database wrapper with WAL mode."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.execute("PRAGMA busy_timeout = 5000")
            self._conn.executescript(SCHEMA_SQL)
            # Idempotent migration for existing databases created before `generations.source`
            gen_cols = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(generations)").fetchall()
            }
            if "source" not in gen_cols:
                self._conn.execute(
                    "ALTER TABLE generations ADD COLUMN source TEXT NOT NULL DEFAULT 'web'"
                )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def query_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]

    def query_one(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(sql, params).fetchone()
            return dict(row) if row is not None else None

    def seed_admin_if_empty(
        self,
        *,
        username: str,
        email: str,
        password: str,
        max_voices: int = 50,
        max_chars: int = 20000,
    ) -> dict[str, Any] | None:
        with self.tx() as conn:
            count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            if count > 0:
                return None
            now = utc_now()
            uid = new_id("usr")
            conn.execute(
                """
                INSERT INTO users (
                    id, username, email, display_name, password_hash,
                    role, status, max_cloned_voices, max_chars_per_request,
                    created_at, approved_at
                ) VALUES (?, ?, ?, ?, ?, 'admin', 'active', ?, ?, ?, ?)
                """,
                (
                    uid,
                    username,
                    email,
                    "Quản trị viên",
                    hash_password(password),
                    max_voices,
                    max_chars,
                    now,
                    now,
                ),
            )
            return dict(conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone())

    def mark_stale_jobs_failed(self) -> None:
        now = utc_now()
        with self.tx() as conn:
            conn.execute(
                """
                UPDATE jobs
                SET status = 'failed',
                    error_message = 'Server đã khởi động lại trong khi tác vụ đang chạy.',
                    updated_at = ?
                WHERE status IN ('queued', 'running')
                """,
                (now,),
            )

    def log_audit(
        self,
        *,
        user: dict[str, Any] | None,
        action: str,
        summary: str,
        target_type: str = "",
        target_id: str = "",
        meta: dict[str, Any] | None = None,
    ) -> None:
        with self.tx() as conn:
            conn.execute(
                """
                INSERT INTO audit_logs (
                    id, user_id, username_snapshot, action, target_type,
                    target_id, summary, meta_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id("log"),
                    user["id"] if user else None,
                    user["username"] if user else "system",
                    action,
                    target_type,
                    target_id,
                    summary,
                    json.dumps(meta or {}, ensure_ascii=False),
                    utc_now(),
                ),
            )

    def count_user_private_voices(self, user_id: str) -> int:
        row = self.query_one(
            "SELECT COUNT(*) AS cnt FROM voices WHERE owner_user_id = ? AND scope != 'preset'",
            (user_id,),
        )
        return int(row["cnt"]) if row else 0

    def seed_default_workers_if_empty(
        self,
        urls: tuple[str, ...] | list[str],
        *,
        default_api_key: str | None = None,
    ) -> int:
        """Seed initial worker node(s) from env if `tts_workers` table has no rows yet."""
        clean_urls: list[str] = []
        seen: set[str] = set()
        for raw in urls:
            u = raw.strip().rstrip("/")
            if u and u not in seen:
                seen.add(u)
                clean_urls.append(u)
        if not clean_urls:
            return 0
        with self.tx() as conn:
            count = conn.execute("SELECT COUNT(*) FROM tts_workers").fetchone()[0]
            if count > 0:
                return 0
            now = utc_now()
            key_val = (default_api_key or "").strip()
            for idx, url in enumerate(clean_urls, start=1):
                name = "Default Worker" if len(clean_urls) == 1 else f"Worker {idx}"
                conn.execute(
                    """
                    INSERT INTO tts_workers (
                        id, name, base_url, api_key, is_enabled, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, 1, ?, ?)
                    """,
                    (new_id("wrk"), name, url, key_val, now, now),
                )
            return len(clean_urls)

    def list_workers(self, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        if enabled_only:
            return self.query_all(
                "SELECT * FROM tts_workers WHERE is_enabled = 1 ORDER BY created_at ASC, id ASC"
            )
        return self.query_all("SELECT * FROM tts_workers ORDER BY created_at ASC, id ASC")

    def get_worker(self, worker_id: str) -> dict[str, Any] | None:
        return self.query_one("SELECT * FROM tts_workers WHERE id = ?", (worker_id,))
