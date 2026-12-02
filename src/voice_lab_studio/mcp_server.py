"""Model Context Protocol (MCP) server for Voice Lab (VieNeu-TTS v3 Turbo).

Exposes direct Vietnamese TTS & voice-cloning tools to external agents (such as
Antigravity, HyperFrames video pipelines, Claude Code, or Cursor) over both:

- ``stdio`` transport (local host execution — writes audio directly into any
  project's ``assets/`` directory and returns exact durations for timelines).
- ``streamable-http`` transport (``/mcp`` endpoint, packaged in Docker Compose).

Two operating modes:
1. **Tracked Studio mode** (``VOICE_LAB_MCP_STUDIO_URL`` set — default in Docker
   Compose): every MCP call authenticates with a user's personal Studio API key
   (``vlk_...``) passed via ``Authorization: Bearer vlk_...`` header,
   ``?api_key=vlk_...`` query param, or ``VOICE_LAB_MCP_USER_API_KEY`` env var.
   Studio enforces per-user voice isolation, quotas, and logs all usage into
   ``generations`` (``source='mcp'``) and ``audit_logs``.
2. **Direct worker mode** (``VOICE_LAB_MCP_STUDIO_URL`` unset): delegates
   directly to ``voice-lab serve`` for lightweight single-user setups.
"""

from __future__ import annotations

import base64
import contextlib
import contextvars
import io
import json
import logging
import mimetypes
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import soundfile as sf
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, Field

from voice_lab_studio.audio_utils import (
    ALLOWED_AUDIO_EXTS,
    SUPPORTED_SAMPLE_RATES,
    parse_region_from_description,
)
from voice_lab_studio.env import load_dotenv, slugify
from voice_lab_studio.srt import Cue, concatenate_clips, lay_on_timeline, parse_srt
from voice_lab_studio.voices_local import VoiceRegistry
from voice_lab_studio.worker_client import (
    CLONED_VOICE_PREFIX,
    TEMP_VOICE_PREFIX,
    HTTPWorkerClient,
    WorkerClientProtocol,
    WorkerError,
)

log = logging.getLogger("voice_lab_studio.mcp")

_REQUEST_API_KEY: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "voice_lab_mcp_api_key", default=None
)

SERVER_INSTRUCTIONS = (
    "Voice Lab MCP generates 48 kHz Vietnamese speech (with natural English code-switching) "
    "using VieNeu-TTS v3 Turbo. Call `list_voices` to pick from 25 preset voices across "
    "Northern (Bắc), Central (Trung), and Southern (Nam) accents plus any accessible cloned "
    "voices. For video/motion workflows like HyperFrames, prefer `synthesize_scenes` to "
    "generate per-scene clips with exact `duration_seconds` and an optional merged master "
    "voiceover, or `synthesize_speech` with an explicit `output_path` pointing into the "
    "project's assets/ folder. Optional experimental emotion tags `[cười]`, `[thở dài]`, "
    "`[hắng giọng]` can be placed inline in text; `temperature=0.8` is the most stable default."
)


def _env_str(name: str, default: str = "") -> str:
    return os.environ.get(name, "").strip() or default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class MCPSettings:
    studio_url: str | None = None
    user_api_key: str | None = field(default=None, repr=False)
    auth_required: bool = True
    worker_url: str = "http://127.0.0.1:8000"
    worker_api_key: str | None = field(default=None, repr=False)
    output_dir: Path = Path("outputs/mcp")
    voices_dir: Path = Path("voices")
    worker_timeout: float = 300.0

    @classmethod
    def from_env(cls, dotenv: Path | None = Path(".env")) -> MCPSettings:
        if dotenv is not None:
            load_dotenv(dotenv)
        studio_url_raw = _env_str("VOICE_LAB_MCP_STUDIO_URL")
        studio_url = studio_url_raw.rstrip("/") if studio_url_raw else None
        user_api_key = _env_str("VOICE_LAB_MCP_USER_API_KEY") or None
        auth_required = _env_bool("VOICE_LAB_MCP_AUTH_REQUIRED", studio_url is not None)

        worker_url = (
            _env_str("VOICE_LAB_MCP_WORKER_URL")
            or _env_str("STUDIO_WORKER_URL")
            or _env_str("VOICE_LAB_REMOTE_URL")
            or "http://127.0.0.1:8000"
        ).rstrip("/")
        worker_api_key = (
            _env_str("VOICE_LAB_MCP_API_KEY")
            or _env_str("STUDIO_WORKER_API_KEY")
            or _env_str("VOICE_LAB_API_KEY")
            or None
        )
        output_dir = Path(_env_str("VOICE_LAB_MCP_OUTPUT_DIR", "outputs/mcp"))
        voices_dir = Path(_env_str("VOICE_LAB_VOICES_DIR", "voices"))

        return cls(
            studio_url=studio_url,
            user_api_key=user_api_key,
            auth_required=auth_required,
            worker_url=worker_url,
            worker_api_key=worker_api_key,
            output_dir=output_dir,
            voices_dir=voices_dir,
            worker_timeout=float(_env_str("VOICE_LAB_MCP_TIMEOUT", "300")),
        )


class SceneInput(BaseModel):
    id: str = Field(
        min_length=1,
        max_length=80,
        description="Stable scene identifier used as output filename (e.g. 'scene-01-intro').",
    )
    text: str = Field(
        min_length=1,
        max_length=10_000,
        description="Vietnamese (or mixed English) narration script for this scene.",
    )
    voice: str | None = Field(
        default=None,
        description="Optional voice override for this scene; falls back to the top-level voice.",
    )
    start_seconds: float | None = Field(
        default=None,
        ge=0.0,
        description="Optional timeline start offset in seconds when merging into a master track.",
    )


def _save_wav_bytes_to_path(
    wav_bytes: bytes,
    *,
    output_path: Path,
    fmt: str,
) -> tuple[Path, float, int]:
    fmt = fmt.lower().lstrip(".")
    if fmt not in ("wav", "mp3"):
        raise ValueError(f"Unsupported output format {fmt!r}; use 'wav' or 'mp3'.")

    output_path = output_path.expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    info = sf.info(io.BytesIO(wav_bytes))
    duration = float(info.duration)

    if fmt == "wav":
        output_path.write_bytes(wav_bytes)
        return output_path, duration, output_path.stat().st_size

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError(
            "ffmpeg is required to export .mp3 (install ffmpeg or use format='wav')."
        )
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        tmp.write(wav_bytes)
        tmp_wav = Path(tmp.name)
    try:
        proc = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-loglevel",
                "error",
                "-i",
                str(tmp_wav),
                "-codec:a",
                "libmp3lame",
                "-qscale:a",
                "2",
                str(output_path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"ffmpeg failed converting to mp3: {proc.stderr.strip()}")
        return output_path, duration, output_path.stat().st_size
    finally:
        tmp_wav.unlink(missing_ok=True)


def _save_samples_to_path(
    samples: np.ndarray,
    *,
    sample_rate: int,
    output_path: Path,
    fmt: str,
) -> tuple[Path, float, int]:
    buf = io.BytesIO()
    arr = np.asarray(samples, dtype=np.float32)
    if arr.size:
        peak = float(np.abs(arr).max())
        if peak > 0.99:
            arr = arr * (0.98 / peak)
    sf.write(buf, arr, sample_rate, format="WAV", subtype="PCM_16")
    return _save_wav_bytes_to_path(buf.getvalue(), output_path=output_path, fmt=fmt)


def _wav_bytes_to_samples(wav_bytes: bytes) -> tuple[np.ndarray, int]:
    data, sr = sf.read(io.BytesIO(wav_bytes), dtype="float32")
    if data.ndim > 1:
        data = data.mean(axis=-1)
    return np.asarray(data, dtype=np.float32), int(sr)


def _resolve_format(output_path: str, fmt: str) -> str:
    if output_path:
        ext = Path(output_path).suffix.lower().lstrip(".")
        if ext in ("wav", "mp3"):
            return ext
    return fmt.lower().lstrip(".") or "wav"


def _extract_http_error(resp: httpx.Response) -> str:
    try:
        data = resp.json()
        if isinstance(data, dict):
            if isinstance(data.get("detail"), str):
                return data["detail"]
            err = data.get("error")
            if isinstance(err, dict) and err.get("message"):
                return str(err["message"])
    except Exception:  # noqa: BLE001
        pass
    return resp.text[:300] or f"HTTP {resp.status_code}"


class StudioMCPAdapter:
    """Routes all MCP operations through Studio Backend using each caller's personal API key."""

    def __init__(
        self,
        studio_url: str,
        *,
        default_api_key: str | None = None,
        timeout: float = 300.0,
        http_transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.studio_url = studio_url.rstrip("/")
        self.default_api_key = default_api_key
        self.timeout = timeout
        self._http_transport = http_transport

    def _require_key(self) -> str:
        key = _REQUEST_API_KEY.get() or self.default_api_key
        if not key:
            raise PermissionError(
                "Missing Voice Lab API key. Create a personal key (vlk_...) in Voice Lab Studio "
                "-> API Keys & MCP, then pass it via `Authorization: Bearer vlk_...`, "
                "`?api_key=vlk_...`, or env `VOICE_LAB_MCP_USER_API_KEY`."
            )
        return key

    def _client(self, api_key: str, timeout: float | None = None) -> httpx.Client:
        kwargs: dict[str, Any] = {
            "base_url": self.studio_url,
            "headers": {
                "Authorization": f"Bearer {api_key}",
                "X-Studio-Source": "mcp",
            },
            "timeout": timeout or self.timeout,
        }
        if self._http_transport is not None:
            kwargs["transport"] = self._http_transport
        return httpx.Client(**kwargs)

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        api_key: str | None = None,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        key = api_key or self._require_key()
        try:
            with self._client(key, timeout=timeout) as client:
                resp = client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise RuntimeError(
                f"Could not reach Studio Backend at {self.studio_url}: {exc}"
            ) from exc
        if resp.status_code >= 400:
            detail = _extract_http_error(resp)
            if resp.status_code in (401, 403):
                raise PermissionError(detail)
            raise RuntimeError(detail)
        return dict(resp.json())

    def _download_bytes(self, path: str, *, api_key: str | None = None) -> bytes:
        key = api_key or self._require_key()
        with self._client(key, timeout=60.0) as client:
            resp = client.get(path)
        if resp.status_code >= 400:
            raise RuntimeError(_extract_http_error(resp))
        return resp.content

    def verify_key(self, api_key: str) -> dict[str, Any] | None:
        try:
            return self._request_json("GET", "/api/auth/me", api_key=api_key, timeout=5.0)["user"]
        except PermissionError:
            return None

    def worker_health(self) -> dict[str, Any]:
        key = self._require_key()
        me = self._request_json("GET", "/api/auth/me", api_key=key, timeout=10.0)["user"]
        health = self._request_json("GET", "/api/worker/health", api_key=key, timeout=10.0)
        return {
            **health,
            "mode": "studio",
            "authenticated_user": me["username"],
            "role": me["role"],
        }

    def list_voices(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        data = self._request_json("GET", "/api/voices", timeout=15.0)
        voices = [
            {
                "id": v["id"],
                "name": v["display_name"],
                "scope": v["scope"],
                "gender": v.get("gender") or "",
                "region": v.get("region") or "",
                "description": v.get("description") or "",
                "is_default": bool(v.get("is_default")),
            }
            for v in data.get("voices", [])
        ]
        return voices, dict(data.get("quota") or {})

    def _resolve_voice_id(self, voice: str) -> str | None:
        query = voice.strip()
        if not query:
            return None
        voices, _ = self.list_voices()
        q_low = query.lower()
        for v in voices:
            if v["id"].lower() == q_low or v["name"].lower() == q_low:
                return str(v["id"])
        raise ValueError(
            f"Voice {query!r} not found or not accessible to your account. Call `list_voices` first."
        )

    def synthesize_speech_wav(
        self,
        *,
        text: str,
        voice: str,
        sample_rate: int,
        temperature: float,
        ref_audio_path: Path | None,
        denoise: bool,
    ) -> tuple[dict[str, Any], bytes]:
        if ref_audio_path is not None:
            if not ref_audio_path.is_file():
                raise FileNotFoundError(f"Reference audio file not found: {ref_audio_path}")
            if ref_audio_path.suffix.lower() not in ALLOWED_AUDIO_EXTS:
                raise ValueError(
                    f"Unsupported audio format {ref_audio_path.suffix}; "
                    f"use {', '.join(sorted(ALLOWED_AUDIO_EXTS))}."
                )
            ctype = mimetypes.guess_type(ref_audio_path.name)[0] or "application/octet-stream"
            with ref_audio_path.open("rb") as fh:
                res = self._request_json(
                    "POST",
                    "/api/tts/temp-clone",
                    data={
                        "text": text,
                        "denoise": "true" if denoise else "false",
                        "sample_rate": str(sample_rate),
                        "temperature": str(temperature),
                    },
                    files={"file": (ref_audio_path.name, fh, ctype)},
                )
        else:
            voice_id = self._resolve_voice_id(voice)
            res = self._request_json(
                "POST",
                "/api/tts/synthesize",
                json={
                    "text": text,
                    "voice_id": voice_id,
                    "sample_rate": sample_rate,
                    "temperature": temperature,
                },
            )
        gen = res["generation"]
        wav_bytes = self._download_bytes(f"/api/history/{gen['id']}/audio")
        return gen, wav_bytes

    def synthesize_srt_wav(
        self,
        *,
        srt_text: str,
        voice: str,
        keep_timing: bool,
        gap_seconds: float,
        sample_rate: int,
        temperature: float,
    ) -> tuple[dict[str, Any], bytes]:
        voice_id = self._resolve_voice_id(voice)
        res = self._request_json(
            "POST",
            "/api/tts/srt-sync",
            json={
                "srt_text": srt_text,
                "voice_id": voice_id,
                "keep_timing": keep_timing,
                "gap_s": gap_seconds,
                "sample_rate": sample_rate,
                "temperature": temperature,
            },
        )
        gen = res["generation"]
        wav_bytes = self._download_bytes(f"/api/history/{gen['id']}/audio")
        return gen, wav_bytes

    def clone_voice(
        self,
        *,
        name: str,
        ref_audio_path: Path,
        denoise: bool,
        preview_text: str,
    ) -> tuple[dict[str, Any], dict[str, Any] | None, bytes | None]:
        if not ref_audio_path.is_file():
            raise FileNotFoundError(f"Reference audio file not found: {ref_audio_path}")
        ctype = mimetypes.guess_type(ref_audio_path.name)[0] or "application/octet-stream"
        with ref_audio_path.open("rb") as fh:
            res = self._request_json(
                "POST",
                "/api/voices/clone",
                data={
                    "name": name.strip(),
                    "description": "Cloned via MCP",
                    "denoise": "true" if denoise else "false",
                    "scope": "private",
                    "preview_text": preview_text.strip(),
                    "consent_confirmed": "true",
                },
                files={"file": (ref_audio_path.name, fh, ctype)},
            )
        preview = res.get("preview_generation")
        preview_wav: bytes | None = None
        if preview and preview.get("id"):
            preview_wav = self._download_bytes(f"/api/history/{preview['id']}/audio")
        return res["voice"], preview, preview_wav


@dataclass
class _LocalVoice:
    display_name: str
    worker_voice_id: str
    scope: str
    audio_path: Path | None = None
    denoise: bool = True
    gender: str = ""
    region: str = ""
    description: str = ""


class DirectWorkerMCPAdapter:
    """Direct single-user adapter calling `voice-lab serve` without Studio tracking."""

    def __init__(self, settings: MCPSettings, worker: WorkerClientProtocol | None = None) -> None:
        self.settings = settings
        self.worker: WorkerClientProtocol = worker or HTTPWorkerClient(
            settings.worker_url,
            api_key=settings.worker_api_key,
            timeout=settings.worker_timeout,
        )
        self.registry = VoiceRegistry(settings.voices_dir)
        self._enrolled_lock = threading.Lock()
        self._enrolled: set[str] = set()

    def _catalog(self) -> list[_LocalVoice]:
        voices: list[_LocalVoice] = []
        seen: set[str] = set()
        for item in self.worker.list_voices():
            vid = str(item.get("id", "")).strip()
            if not vid or vid.startswith(TEMP_VOICE_PREFIX) or vid.startswith(CLONED_VOICE_PREFIX):
                continue
            desc = str(item.get("description", "")).strip()
            voices.append(
                _LocalVoice(
                    display_name=vid,
                    worker_voice_id=vid,
                    scope="preset",
                    gender=str(item.get("gender", "")).strip().lower(),
                    region=parse_region_from_description(desc),
                    description=desc,
                )
            )
            seen.add(vid.lower())
        for name in self.registry.names():
            clip = self.registry.get(name)
            if clip is None or not clip.is_file() or name.lower() in seen:
                continue
            wid = f"{CLONED_VOICE_PREFIX}local-{slugify(name)[:40]}"
            voices.append(
                _LocalVoice(
                    display_name=name,
                    worker_voice_id=wid,
                    scope="local",
                    audio_path=clip,
                    description=f"Local cloned voice ({clip.name})",
                )
            )
        return voices

    def _resolve(self, voice: str) -> _LocalVoice | None:
        q = voice.strip()
        if not q:
            return None
        q_low = q.lower()
        for v in self._catalog():
            if v.display_name.lower() == q_low or v.worker_voice_id.lower() == q_low:
                return v
        return _LocalVoice(display_name=q, worker_voice_id=q, scope="preset")

    def _ensure_enrolled(self, voice: _LocalVoice, *, force: bool = False) -> None:
        if voice.scope == "preset" or voice.audio_path is None:
            return
        with self._enrolled_lock:
            if not force and voice.worker_voice_id in self._enrolled:
                return
        self.worker.enroll_voice(voice.worker_voice_id, voice.audio_path, denoise=voice.denoise)
        with self._enrolled_lock:
            self._enrolled.add(voice.worker_voice_id)

    def synthesize_pcm(
        self,
        text: str,
        *,
        voice: _LocalVoice | None,
        sample_rate: int,
        temperature: float,
        ref_audio_path: Path | None = None,
        denoise: bool = True,
    ) -> np.ndarray:
        if sample_rate not in SUPPORTED_SAMPLE_RATES:
            raise ValueError(
                f"Unsupported sample_rate={sample_rate}; choose one of {SUPPORTED_SAMPLE_RATES}."
            )
        if ref_audio_path is not None:
            if not ref_audio_path.is_file():
                raise FileNotFoundError(f"Reference audio file not found: {ref_audio_path}")
            if ref_audio_path.suffix.lower() not in ALLOWED_AUDIO_EXTS:
                raise ValueError(
                    f"Unsupported audio format {ref_audio_path.suffix}; "
                    f"use {', '.join(sorted(ALLOWED_AUDIO_EXTS))}."
                )
            tmp_wid = f"{TEMP_VOICE_PREFIX}{uuid.uuid4().hex[:10]}"
            self.worker.enroll_voice(tmp_wid, ref_audio_path, denoise=denoise)
            return self.worker.synthesize_pcm(
                text, tmp_wid, sample_rate=sample_rate, temperature=temperature
            )
        if voice is not None:
            self._ensure_enrolled(voice, force=False)
            try:
                return self.worker.synthesize_pcm(
                    text, voice.worker_voice_id, sample_rate=sample_rate, temperature=temperature
                )
            except WorkerError as exc:
                if (
                    voice.scope != "preset"
                    and voice.audio_path is not None
                    and exc.status_code == 400
                    and "unknown voice" in exc.detail.lower()
                ):
                    self._ensure_enrolled(voice, force=True)
                    return self.worker.synthesize_pcm(
                        text,
                        voice.worker_voice_id,
                        sample_rate=sample_rate,
                        temperature=temperature,
                    )
                raise
        return self.worker.synthesize_pcm(
            text, None, sample_rate=sample_rate, temperature=temperature
        )


def _default_output_path(output_dir: Path, text: str, fmt: str, prefix: str = "") -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return output_dir / f"{prefix}{stamp}-{slugify(text)[:40]}.{fmt}"


def create_mcp_server(
    settings: MCPSettings | None = None,
    worker: WorkerClientProtocol | None = None,
    studio_http_transport: httpx.BaseTransport | None = None,
) -> MCPServer:
    cfg = settings or MCPSettings.from_env()
    studio: StudioMCPAdapter | None = None
    direct: DirectWorkerMCPAdapter | None = None
    if cfg.studio_url:
        studio = StudioMCPAdapter(
            cfg.studio_url,
            default_api_key=cfg.user_api_key,
            timeout=cfg.worker_timeout,
            http_transport=studio_http_transport,
        )
    else:
        direct = DirectWorkerMCPAdapter(cfg, worker=worker)

    mcp = MCPServer(
        name="voice-lab",
        title="Voice Lab TTS Studio (VieNeu-TTS v3 Turbo)",
        description="Generate 48 kHz Vietnamese TTS voiceovers, cloned voices, multi-scene narrations, and SRT audio tracks.",
        instructions=SERVER_INSTRUCTIONS,
        log_level="WARNING",
    )

    @mcp.tool()
    def worker_health() -> dict[str, Any]:
        """Check whether the VieNeu-TTS worker is online and report backend capacity (and authenticated user in Studio mode)."""
        if studio is not None:
            return studio.worker_health()
        assert direct is not None
        return {**direct.worker.health(), "mode": "direct"}

    @mcp.tool()
    def list_voices(
        region: str = "",
        gender: str = "",
        scope: str = "",
        search: str = "",
    ) -> dict[str, Any]:
        """List all preset and cloned voices accessible to the authenticated account.

        Args:
            region: Optional region filter ('Bắc', 'Trung', or 'Nam').
            gender: Optional gender filter ('male' or 'female').
            scope: Optional scope filter ('preset', 'shared', 'private', or 'local').
            search: Optional substring search over voice name and description.
        """
        quota: dict[str, Any] | None = None
        if studio is not None:
            raw_voices, quota = studio.list_voices()
        else:
            assert direct is not None
            raw_voices = [
                {
                    "name": v.display_name,
                    "scope": v.scope,
                    "gender": v.gender,
                    "region": v.region,
                    "description": v.description,
                }
                for v in direct._catalog()
            ]

        r_f = region.strip().lower()
        g_f = gender.strip().lower()
        s_f = scope.strip().lower()
        q_f = search.strip().lower()

        items = []
        for v in raw_voices:
            if r_f and str(v["region"]).lower() != r_f:
                continue
            if g_f and str(v["gender"]).lower() != g_f:
                continue
            if s_f and str(v["scope"]).lower() != s_f:
                continue
            if q_f and q_f not in f"{v['name']} {v['description']} {v['region']}".lower():
                continue
            items.append(
                {
                    "name": v["name"],
                    "scope": v["scope"],
                    "gender": v["gender"],
                    "region": v["region"],
                    "description": v["description"],
                }
            )
        out: dict[str, Any] = {
            "count": len(items),
            "voices": items,
            "emotion_cues": ["[cười]", "[thở dài]", "[hắng giọng]"],
            "default_sample_rate": 48_000,
            "recommended_temperature": 0.8,
        }
        if quota is not None:
            out["quota"] = quota
        return out

    @mcp.tool()
    def synthesize_speech(
        text: str,
        voice: str = "",
        output_path: str = "",
        format: str = "wav",
        sample_rate: int = 48_000,
        temperature: float = 0.8,
        ref_audio_path: str = "",
        denoise: bool = True,
        include_base64: bool = False,
    ) -> dict[str, Any]:
        """Synthesize Vietnamese (or mixed English) text to a local WAV or MP3 file.

        In Studio mode, enforces per-user quotas & voice isolation and records usage
        in the user's History and Admin Audit Logs.

        Args:
            text: Text to speak. Supports inline emotion cues like [cười], [thở dài], [hắng giọng].
            voice: Preset or cloned voice name (call `list_voices` first). Empty uses default voice.
            output_path: Destination file path (.wav or .mp3). Parent folders are created automatically.
            format: Output format ('wav' or 'mp3'). Inferred from output_path extension when provided.
            sample_rate: 48000 (native), 24000, 16000, or 8000 Hz.
            temperature: Sampling temperature (0.8 recommended).
            ref_audio_path: Optional 3–8 second reference clip path for one-off voice cloning (not saved).
            denoise: Denoise reference clip when using ref_audio_path.
            include_base64: Include base64-encoded audio in response (useful for remote HTTP MCP clients).
        """
        clean_text = text.strip()
        if not clean_text:
            raise ValueError("`text` must not be empty.")
        fmt = _resolve_format(output_path, format)
        dest = (
            Path(output_path)
            if output_path.strip()
            else _default_output_path(cfg.output_dir, clean_text, fmt)
        )
        ref_path = Path(ref_audio_path).expanduser() if ref_audio_path.strip() else None

        if studio is not None:
            gen, wav_bytes = studio.synthesize_speech_wav(
                text=clean_text,
                voice=voice,
                sample_rate=sample_rate,
                temperature=temperature,
                ref_audio_path=ref_path,
                denoise=denoise,
            )
            saved_path, duration, size_bytes = _save_wav_bytes_to_path(
                wav_bytes, output_path=dest, fmt=fmt
            )
            result: dict[str, Any] = {
                "path": str(saved_path),
                "generation_id": gen["id"],
                "format": fmt,
                "voice": gen["voice_name"],
                "duration_seconds": round(duration, 3),
                "sample_rate": int(gen["sample_rate"]),
                "elapsed_seconds": float(gen["elapsed_seconds"]),
                "rtf": float(gen["rtf"]),
                "size_bytes": size_bytes,
                "char_count": len(clean_text),
            }
        else:
            assert direct is not None
            resolved = None if ref_path is not None else direct._resolve(voice)
            t0 = time.perf_counter()
            samples = direct.synthesize_pcm(
                clean_text,
                voice=resolved,
                sample_rate=sample_rate,
                temperature=temperature,
                ref_audio_path=ref_path,
                denoise=denoise,
            )
            elapsed = time.perf_counter() - t0
            saved_path, duration, size_bytes = _save_samples_to_path(
                samples, sample_rate=sample_rate, output_path=dest, fmt=fmt
            )
            result = {
                "path": str(saved_path),
                "format": fmt,
                "voice": (
                    f"temp_clone:{ref_path.name}"
                    if ref_path is not None
                    else (resolved.display_name if resolved else "default")
                ),
                "duration_seconds": round(duration, 3),
                "sample_rate": sample_rate,
                "elapsed_seconds": round(elapsed, 3),
                "rtf": round(elapsed / duration, 3) if duration > 0 else 0.0,
                "size_bytes": size_bytes,
                "char_count": len(clean_text),
            }

        if include_base64:
            result["audio_base64"] = base64.b64encode(saved_path.read_bytes()).decode("ascii")
        return result

    @mcp.tool()
    def synthesize_scenes(
        scenes: list[SceneInput],
        voice: str = "",
        output_dir: str = "",
        format: str = "wav",
        sample_rate: int = 48_000,
        temperature: float = 0.8,
        merge_output_path: str = "",
        gap_seconds: float = 0.35,
        write_manifest: bool = True,
    ) -> dict[str, Any]:
        """Generate per-scene voiceover files and exact durations for multi-scene video projects (e.g. HyperFrames)."""
        if not scenes:
            raise ValueError("`scenes` must contain at least one scene.")
        fmt = format.lower().lstrip(".") or "wav"
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target_dir = (
            Path(output_dir).expanduser().resolve()
            if output_dir.strip()
            else (cfg.output_dir / f"scenes-{stamp}").resolve()
        )
        target_dir.mkdir(parents=True, exist_ok=True)

        clips: list[np.ndarray] = []
        scene_results: list[dict[str, Any]] = []
        cursor_s = 0.0
        has_explicit_starts = any(s.start_seconds is not None for s in scenes)

        for idx, scene in enumerate(scenes):
            clean_text = scene.text.strip()
            if not clean_text:
                raise ValueError(f"Scene {scene.id!r} has empty text.")
            scene_voice_name = scene.voice or voice
            safe_id = slugify(scene.id) or f"scene-{idx + 1:02d}"
            dest_file = target_dir / f"{safe_id}.{fmt}"

            if studio is not None:
                gen, wav_bytes = studio.synthesize_speech_wav(
                    text=clean_text,
                    voice=scene_voice_name,
                    sample_rate=sample_rate,
                    temperature=temperature,
                    ref_audio_path=None,
                    denoise=True,
                )
                clip_path, duration, size_bytes = _save_wav_bytes_to_path(
                    wav_bytes, output_path=dest_file, fmt=fmt
                )
                samples, _ = _wav_bytes_to_samples(wav_bytes)
                voice_label = str(gen["voice_name"])
                rtf = float(gen["rtf"])
                gen_id: str | None = str(gen["id"])
            else:
                assert direct is not None
                resolved = direct._resolve(scene_voice_name)
                t0 = time.perf_counter()
                samples = direct.synthesize_pcm(
                    clean_text,
                    voice=resolved,
                    sample_rate=sample_rate,
                    temperature=temperature,
                )
                elapsed = time.perf_counter() - t0
                clip_path, duration, size_bytes = _save_samples_to_path(
                    samples, sample_rate=sample_rate, output_path=dest_file, fmt=fmt
                )
                voice_label = resolved.display_name if resolved else "default"
                rtf = round(elapsed / duration, 3) if duration > 0 else 0.0
                gen_id = None

            clips.append(samples)
            if scene.start_seconds is not None:
                start_s = max(scene.start_seconds, cursor_s)
            else:
                start_s = cursor_s if idx == 0 else cursor_s + gap_seconds
            end_s = start_s + duration
            cursor_s = end_s

            item: dict[str, Any] = {
                "id": scene.id,
                "path": str(clip_path),
                "voice": voice_label,
                "duration_seconds": round(duration, 3),
                "start_seconds": round(start_s, 3),
                "end_seconds": round(end_s, 3),
                "char_count": len(clean_text),
                "size_bytes": size_bytes,
                "rtf": rtf,
            }
            if gen_id is not None:
                item["generation_id"] = gen_id
            scene_results.append(item)

        out: dict[str, Any] = {
            "output_dir": str(target_dir),
            "format": fmt,
            "sample_rate": sample_rate,
            "scene_count": len(scene_results),
            "total_duration_seconds": round(cursor_s, 3),
            "scenes": scene_results,
        }

        if merge_output_path.strip():
            merge_fmt = _resolve_format(merge_output_path, fmt)
            if has_explicit_starts:
                cues = [
                    Cue(
                        index=i + 1,
                        start_ms=int((s.start_seconds or 0.0) * 1000),
                        end_ms=int(((s.start_seconds or 0.0) + 0.5) * 1000),
                        text=s.text,
                    )
                    for i, s in enumerate(scenes)
                ]
                merged_samples, pushed, max_shift = lay_on_timeline(clips, cues, sample_rate)
                out["cues_pushed"] = pushed
                out["max_shift_seconds"] = round(max_shift, 3)
            else:
                merged_samples = concatenate_clips(clips, sample_rate, gap_s=gap_seconds)

            merged_path, merged_dur, merged_bytes = _save_samples_to_path(
                merged_samples,
                sample_rate=sample_rate,
                output_path=Path(merge_output_path),
                fmt=merge_fmt,
            )
            out["merged_path"] = str(merged_path)
            out["merged_duration_seconds"] = round(merged_dur, 3)
            out["merged_size_bytes"] = merged_bytes

        if write_manifest:
            manifest_path = target_dir / "voice_manifest.json"
            manifest_path.write_text(
                json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            out["manifest_path"] = str(manifest_path)

        return out

    @mcp.tool()
    def synthesize_srt(
        srt_text: str = "",
        srt_path: str = "",
        voice: str = "",
        output_path: str = "",
        keep_timing: bool = True,
        gap_seconds: float = 0.5,
        format: str = "wav",
        sample_rate: int = 48_000,
        temperature: float = 0.8,
    ) -> dict[str, Any]:
        """Synthesize a Vietnamese SubRip (.srt) subtitle file or string into one timed audio track."""
        raw = srt_text
        if srt_path.strip():
            p = Path(srt_path).expanduser()
            if not p.is_file():
                raise FileNotFoundError(f"SRT file not found: {p}")
            raw = p.read_text(encoding="utf-8-sig")
        cues = parse_srt(raw or "")
        if not cues:
            raise ValueError("No valid subtitle cues found in SRT input.")

        fmt = _resolve_format(output_path, format)
        dest = (
            Path(output_path)
            if output_path.strip()
            else _default_output_path(cfg.output_dir, cues[0].text, fmt, prefix="srt-")
        )

        if studio is not None:
            gen, wav_bytes = studio.synthesize_srt_wav(
                srt_text=raw,
                voice=voice,
                keep_timing=keep_timing,
                gap_seconds=gap_seconds,
                sample_rate=sample_rate,
                temperature=temperature,
            )
            saved_path, duration, size_bytes = _save_wav_bytes_to_path(
                wav_bytes, output_path=dest, fmt=fmt
            )
            meta = gen.get("meta") or {}
            return {
                "path": str(saved_path),
                "generation_id": gen["id"],
                "format": fmt,
                "voice": gen["voice_name"],
                "duration_seconds": round(duration, 3),
                "cues_count": int(meta.get("cues_count", len(cues))),
                "keep_timing": keep_timing,
                "cues_pushed": int(meta.get("cues_pushed", 0)),
                "max_shift_seconds": float(meta.get("max_shift_s", 0.0)),
                "elapsed_seconds": float(gen["elapsed_seconds"]),
                "rtf": float(gen["rtf"]),
                "size_bytes": size_bytes,
            }

        assert direct is not None
        resolved = direct._resolve(voice)
        t0 = time.perf_counter()
        clips = [
            direct.synthesize_pcm(
                cue.text, voice=resolved, sample_rate=sample_rate, temperature=temperature
            )
            for cue in cues
        ]
        cues_pushed = 0
        max_shift = 0.0
        if keep_timing:
            track, cues_pushed, max_shift = lay_on_timeline(clips, cues, sample_rate)
        else:
            track = concatenate_clips(clips, sample_rate, gap_s=gap_seconds)
        elapsed = time.perf_counter() - t0
        saved_path, duration, size_bytes = _save_samples_to_path(
            track, sample_rate=sample_rate, output_path=dest, fmt=fmt
        )
        speech_s = sum(len(c) for c in clips) / float(sample_rate)
        return {
            "path": str(saved_path),
            "format": fmt,
            "voice": resolved.display_name if resolved else "default",
            "duration_seconds": round(duration, 3),
            "cues_count": len(cues),
            "keep_timing": keep_timing,
            "cues_pushed": cues_pushed,
            "max_shift_seconds": round(max_shift, 3),
            "elapsed_seconds": round(elapsed, 3),
            "rtf": round(elapsed / speech_s, 3) if speech_s > 0 else 0.0,
            "size_bytes": size_bytes,
        }

    @mcp.tool()
    def clone_voice(
        name: str,
        ref_audio_path: str,
        denoise: bool = True,
        preview_text: str = "",
        preview_output_path: str = "",
    ) -> dict[str, Any]:
        """Persist a 3–8 second reference clip as a reusable cloned voice (private to your account in Studio mode).

        Only clone your own voice or a voice whose owner has explicitly consented.
        """
        clip_src = Path(ref_audio_path).expanduser()
        if studio is not None:
            voice_obj, preview_gen, preview_wav = studio.clone_voice(
                name=name,
                ref_audio_path=clip_src,
                denoise=denoise,
                preview_text=preview_text,
            )
            out: dict[str, Any] = {
                "id": voice_obj["id"],
                "name": voice_obj["display_name"],
                "scope": voice_obj["scope"],
                "denoise": denoise,
            }
            if preview_gen and preview_wav:
                prev_dest = (
                    Path(preview_output_path)
                    if preview_output_path.strip()
                    else _default_output_path(
                        cfg.output_dir, preview_text, "wav", prefix="preview-"
                    )
                )
                p_path, p_dur, p_bytes = _save_wav_bytes_to_path(
                    preview_wav, output_path=prev_dest, fmt="wav"
                )
                out["preview"] = {
                    "path": str(p_path),
                    "generation_id": preview_gen["id"],
                    "duration_seconds": round(p_dur, 3),
                    "size_bytes": p_bytes,
                }
            return out

        assert direct is not None
        saved_clip = direct.registry.add(name, clip_src)
        wid = f"{CLONED_VOICE_PREFIX}local-{slugify(name)[:40]}"
        direct.worker.enroll_voice(wid, saved_clip, denoise=denoise)
        with direct._enrolled_lock:
            direct._enrolled.add(wid)

        out = {
            "name": name.strip(),
            "worker_voice_id": wid,
            "saved_clip_path": str(saved_clip.resolve()),
            "denoise": denoise,
        }
        if preview_text.strip():
            prev_dest = (
                Path(preview_output_path)
                if preview_output_path.strip()
                else _default_output_path(cfg.output_dir, preview_text, "wav", prefix="preview-")
            )
            t0 = time.perf_counter()
            samples = direct.worker.synthesize_pcm(
                preview_text.strip(), wid, sample_rate=48_000, temperature=0.8
            )
            elapsed = time.perf_counter() - t0
            p_path, p_dur, p_bytes = _save_samples_to_path(
                samples, sample_rate=48_000, output_path=prev_dest, fmt="wav"
            )
            out["preview"] = {
                "path": str(p_path),
                "duration_seconds": round(p_dur, 3),
                "elapsed_seconds": round(elapsed, 3),
                "size_bytes": p_bytes,
            }
        return out

    return mcp


class _MCPAuthMiddleware:
    """ASGI middleware extracting per-request API key (`Bearer` header or `?api_key=`)."""

    def __init__(
        self,
        app: Any,
        *,
        studio: StudioMCPAdapter | None,
        auth_required: bool,
        fallback_key: str | None,
    ) -> None:
        self.app = app
        self.studio = studio
        self.auth_required = auth_required
        self.fallback_key = fallback_key

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope.get("path") == "/health":
            await self.app(scope, receive, send)
            return

        api_key = self._extract_key(scope) or self.fallback_key
        if self.studio is not None and self.auth_required:
            if not api_key:
                await self._send_json(
                    send,
                    401,
                    {
                        "error": (
                            "Missing Voice Lab API key. Generate a personal key (vlk_...) in "
                            "Studio -> API Keys & MCP and pass via `Authorization: Bearer vlk_...` "
                            "or `?api_key=vlk_...`."
                        )
                    },
                )
                return
            user = self.studio.verify_key(api_key)
            if user is None:
                await self._send_json(
                    send,
                    401,
                    {"error": "Invalid or revoked Voice Lab API key, or account disabled."},
                )
                return

        tok = _REQUEST_API_KEY.set(api_key)
        try:
            await self.app(scope, receive, send)
        finally:
            _REQUEST_API_KEY.reset(tok)

    @staticmethod
    def _extract_key(scope: dict[str, Any]) -> str | None:
        for raw_name, raw_val in scope.get("headers") or []:
            if raw_name.lower() == b"authorization":
                val = raw_val.decode("latin1").strip()
                if val.lower().startswith("bearer "):
                    return val[7:].strip() or None
        qs = (scope.get("query_string") or b"").decode("latin1")
        if qs:
            parsed = urllib.parse.parse_qs(qs)
            for param in ("api_key", "token"):
                vals = parsed.get(param)
                if vals and vals[0].strip():
                    return vals[0].strip()
        return None

    @staticmethod
    async def _send_json(send: Any, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})


def create_http_app(
    settings: MCPSettings | None = None,
    worker: WorkerClientProtocol | None = None,
    studio_http_transport: httpx.BaseTransport | None = None,
    host: str = "0.0.0.0",
) -> Any:
    """Build a Starlette ASGI app serving Streamable HTTP MCP at `/mcp` plus `/health`."""
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    cfg = settings or MCPSettings.from_env()
    mcp = create_mcp_server(
        settings=cfg,
        worker=worker,
        studio_http_transport=studio_http_transport,
    )
    allowed_raw = _env_str("VOICE_LAB_MCP_ALLOWED_HOSTS")
    if allowed_raw:
        transport_security = TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[h.strip() for h in allowed_raw.split(",") if h.strip()],
        )
    else:
        transport_security = TransportSecuritySettings(enable_dns_rebinding_protection=False)

    inner = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=True,
        transport_security=transport_security,
        host=host,
    )

    async def _health(_request: Any) -> JSONResponse:
        return JSONResponse(
            {
                "status": "ok",
                "service": "voice-lab-mcp",
                "endpoint": "/mcp",
                "mode": "studio" if cfg.studio_url else "direct",
                "auth_required": bool(cfg.studio_url and cfg.auth_required),
            }
        )

    inner.router.routes.append(Route("/health", _health, methods=["GET"]))

    studio_verifier = (
        StudioMCPAdapter(
            cfg.studio_url,
            default_api_key=cfg.user_api_key,
            timeout=cfg.worker_timeout,
            http_transport=studio_http_transport,
        )
        if cfg.studio_url
        else None
    )

    # Preserve Starlette `.router` lifespan attribute by mounting auth middleware via Starlette's middleware stack
    inner.add_middleware(
        _MCPAuthMiddleware,
        studio=studio_verifier,
        auth_required=cfg.auth_required,
        fallback_key=cfg.user_api_key,
    )
    return inner


def run_mcp_server(
    *,
    transport: str = "stdio",
    host: str = "127.0.0.1",
    port: int = 8090,
    worker_url: str | None = None,
) -> int:
    logging.basicConfig(
        level=logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    cfg = MCPSettings.from_env()
    if worker_url:
        from dataclasses import replace

        cfg = replace(cfg, worker_url=worker_url.rstrip("/"))

    if transport == "stdio":
        mcp = create_mcp_server(settings=cfg)
        mcp.run(transport="stdio")
        return 0

    if transport in ("http", "streamable-http"):
        import uvicorn

        app = create_http_app(settings=cfg, host=host)
        uvicorn.run(app, host=host, port=port, log_level="info")
        return 0

    raise ValueError(f"Unsupported MCP transport {transport!r} (use 'stdio' or 'http').")


def main() -> None:
    """Dedicated entry point (`voice-lab-mcp`) defaulting to stdio transport."""
    import argparse

    parser = argparse.ArgumentParser(prog="voice-lab-mcp", description="Voice Lab MCP Server")
    parser.add_argument(
        "--transport",
        choices=["stdio", "http", "streamable-http"],
        default=_env_str("VOICE_LAB_MCP_TRANSPORT", "stdio"),
    )
    parser.add_argument("--host", default=_env_str("VOICE_LAB_MCP_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(_env_str("VOICE_LAB_MCP_PORT", "8090")))
    parser.add_argument("--worker-url", help="Override TTS worker URL")
    args = parser.parse_args()
    with contextlib.suppress(KeyboardInterrupt):
        run_mcp_server(
            transport=args.transport,
            host=args.host,
            port=args.port,
            worker_url=args.worker_url,
        )


if __name__ == "__main__":
    main()
