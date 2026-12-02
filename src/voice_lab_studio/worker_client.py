"""HTTP client, multi-worker pool, and voice synchronization for `voice-lab serve` workers."""

from __future__ import annotations

import logging
import mimetypes
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlparse

import httpx
import numpy as np

from voice_lab_studio.audio_utils import (
    parse_region_from_description,
    pcm16_bytes_to_float32,
)
from voice_lab_studio.db import StudioDB, new_id, utc_now

log = logging.getLogger(__name__)

MODEL_ID = "vieneu-v3-turbo"
TEMP_VOICE_PREFIX = "tmp-"
CLONED_VOICE_PREFIX = "vc-"

_BLOCKED_METADATA_HOSTS = frozenset(
    {
        "169.254.169.254",
        "fd00:ec2::254",
        "metadata.google.internal",
        "metadata.goog",
    }
)


def normalize_worker_url(raw: str) -> str:
    """Validate and normalize a TTS worker base URL (basic SSRF & syntax checks)."""
    text = (raw or "").strip()
    if not text:
        raise ValueError("URL của worker không được để trống.")
    parsed = urlparse(text)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("URL của worker phải bắt đầu bằng http:// hoặc https://.")
    if not parsed.hostname:
        raise ValueError("URL của worker thiếu tên miền hoặc địa chỉ IP hợp lệ.")
    if parsed.username or parsed.password:
        raise ValueError("Không đặt username/password trong URL; hãy dùng ô Worker API Key.")
    if parsed.query or parsed.fragment:
        raise ValueError("URL của worker không được chứa query string hoặc fragment.")
    host_lower = parsed.hostname.lower()
    if host_lower in _BLOCKED_METADATA_HOSTS:
        raise ValueError("Địa chỉ metadata nội bộ không được phép làm TTS worker.")
    try:
        _ = parsed.port
    except ValueError as exc:
        raise ValueError("Cổng (port) trong URL của worker không hợp lệ.") from exc
    return text.rstrip("/")


class WorkerError(RuntimeError):
    def __init__(self, message: str, *, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.detail = message


class WorkerClientProtocol(Protocol):
    def health(self) -> dict[str, Any]: ...

    def list_voices(self) -> list[dict[str, Any]]: ...

    def enroll_voice(
        self, worker_voice_id: str, audio_path: Path, *, denoise: bool = True
    ) -> None: ...

    def synthesize_pcm(
        self,
        text: str,
        voice: str | None,
        *,
        sample_rate: int = 48_000,
        temperature: float = 0.8,
        top_k: int = 25,
        top_p: float = 0.95,
        repetition_penalty: float = 1.2,
        max_chars: int = 256,
    ) -> np.ndarray: ...


class HTTPWorkerClient:
    """Calls a single `voice-lab serve` (OpenAI-compatible FastAPI worker) over HTTP."""

    def __init__(
        self,
        base_url: str,
        api_key: str | None = None,
        timeout: float = 300.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = (api_key or "").strip() or None
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _client(self, timeout: float | None = None) -> httpx.Client:
        return httpx.Client(
            base_url=self.base_url,
            headers=self._headers(),
            timeout=timeout or self.timeout,
        )

    def health(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        try:
            with self._client(timeout=4.0) as client:
                resp = client.get("/health")
            latency_ms = round((time.perf_counter() - t0) * 1000)
            if resp.status_code == 200:
                payload = resp.json()
                return {
                    "online": True,
                    "url": self.base_url,
                    "status": payload.get("status", "ok"),
                    "backend": payload.get("backend", "unknown"),
                    "max_streams": int(payload.get("max_streams", 1) or 1),
                    "active": int(payload.get("active", 0) or 0),
                    "waiting": int(payload.get("waiting", 0) or 0),
                    "sample_rate": int(payload.get("sample_rate", 48_000) or 48_000),
                    "latency_ms": latency_ms,
                }
            return {
                "online": False,
                "url": self.base_url,
                "latency_ms": latency_ms,
                "error": f"HTTP {resp.status_code}",
            }
        except Exception as exc:  # noqa: BLE001
            latency_ms = round((time.perf_counter() - t0) * 1000)
            return {
                "online": False,
                "url": self.base_url,
                "latency_ms": latency_ms,
                "error": str(exc),
            }

    def probe(self) -> dict[str, Any]:
        """Check both `/health` reachability and `/v1/voices` API key validity."""
        info = self.health()
        if not info.get("online"):
            return {**info, "auth_ok": False}
        try:
            with self._client(timeout=8.0) as client:
                resp = client.get("/v1/voices")
            if resp.status_code == 200:
                data = resp.json().get("data", [])
                return {**info, "auth_ok": True, "voices_count": len(data)}
            if resp.status_code in (401, 403):
                return {
                    **info,
                    "auth_ok": False,
                    "error": f"Kết nối được worker nhưng API Key không hợp lệ (HTTP {resp.status_code}).",
                }
            return {
                **info,
                "auth_ok": False,
                "error": f"Worker trả lỗi khi kiểm tra /v1/voices (HTTP {resp.status_code}).",
            }
        except Exception as exc:  # noqa: BLE001
            return {
                **info,
                "auth_ok": False,
                "error": f"Lỗi khi xác thực /v1/voices: {exc}",
            }

    def list_voices(self) -> list[dict[str, Any]]:
        try:
            with self._client(timeout=15.0) as client:
                resp = client.get("/v1/voices")
        except httpx.HTTPError as exc:
            raise WorkerError(
                f"Không kết nối được TTS worker tại {self.base_url}: {exc}",
                status_code=503,
            ) from exc
        if resp.status_code in (401, 403):
            raise WorkerError(
                f"Worker tại {self.base_url} từ chối xác thực (HTTP {resp.status_code}). Hãy kiểm tra Worker API Key.",
                status_code=502,
            )
        if resp.status_code >= 400:
            raise WorkerError(
                f"TTS worker lỗi khi lấy danh sách giọng (HTTP {resp.status_code}): {resp.text[:300]}",
                status_code=502,
            )
        data = resp.json().get("data", [])
        return [
            v
            for v in data
            if isinstance(v, dict) and not str(v.get("id", "")).startswith(TEMP_VOICE_PREFIX)
        ]

    def enroll_voice(self, worker_voice_id: str, audio_path: Path, *, denoise: bool = True) -> None:
        if not audio_path.is_file():
            raise WorkerError(f"Không tìm thấy file mẫu giọng: {audio_path.name}", status_code=404)
        ctype = mimetypes.guess_type(audio_path.name)[0] or "application/octet-stream"
        try:
            with (
                audio_path.open("rb") as fh,
                self._client(timeout=60.0) as client,
            ):
                resp = client.post(
                    "/v1/voices",
                    data={
                        "name": worker_voice_id,
                        "denoise": "true" if denoise else "false",
                        "description": "",
                    },
                    files={"file": (audio_path.name, fh, ctype)},
                )
        except httpx.HTTPError as exc:
            raise WorkerError(
                f"Không kết nối được TTS worker để đăng ký giọng: {exc}",
                status_code=503,
            ) from exc
        if resp.status_code >= 400:
            detail = _extract_error(resp)
            raise WorkerError(
                f"Worker từ chối đăng ký giọng (HTTP {resp.status_code}): {detail}",
                status_code=400 if resp.status_code == 400 else 502,
            )

    def synthesize_pcm(
        self,
        text: str,
        voice: str | None,
        *,
        sample_rate: int = 48_000,
        temperature: float = 0.8,
        top_k: int = 25,
        top_p: float = 0.95,
        repetition_penalty: float = 1.2,
        max_chars: int = 256,
        retry_429: bool = True,
    ) -> np.ndarray:
        body: dict[str, Any] = {
            "model": MODEL_ID,
            "input": text,
            "response_format": "pcm",
            "stream_format": "audio",
            "sample_rate": sample_rate,
            "temperature": temperature,
            "top_k": top_k,
            "top_p": top_p,
            "repetition_penalty": repetition_penalty,
            "max_chars": max_chars,
        }
        if voice:
            body["voice"] = voice

        max_attempts = 3 if retry_429 else 1
        last_err: WorkerError | None = None
        for attempt in range(max_attempts):
            try:
                with self._client() as client:
                    resp = client.post("/v1/audio/speech", json=body)
            except httpx.HTTPError as exc:
                raise WorkerError(
                    f"Không kết nối được TTS worker tại {self.base_url}: {exc}",
                    status_code=503,
                ) from exc

            if resp.status_code == 200:
                return pcm16_bytes_to_float32(resp.content)

            if resp.status_code == 429:
                retry_after = min(float(resp.headers.get("Retry-After", "1.5")), 5.0)
                last_err = WorkerError(
                    "TTS worker đang bận xử lý các luồng khác. Vui lòng thử lại sau giây lát.",
                    status_code=429,
                )
                if attempt + 1 < max_attempts:
                    time.sleep(retry_after)
                    continue
                raise last_err

            detail = _extract_error(resp)
            status = 400 if resp.status_code == 400 else 502
            raise WorkerError(detail or f"Worker HTTP {resp.status_code}", status_code=status)

        raise last_err or WorkerError("TTS worker không phản hồi", status_code=503)


def _extract_error(resp: httpx.Response) -> str:
    try:
        data = resp.json()
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict) and err.get("message"):
                return str(err["message"])
            if data.get("detail"):
                return str(data["detail"])
    except Exception:  # noqa: BLE001
        pass
    return resp.text[:300]


def probe_worker_client(client: WorkerClientProtocol) -> dict[str, Any]:
    """Probe any worker client implementation for both `/health` and `/v1/voices` auth."""
    if hasattr(client, "probe") and callable(client.probe):
        return dict(client.probe())
    info = dict(client.health())
    if not info.get("online"):
        return {**info, "auth_ok": False}
    try:
        voices = client.list_voices()
        return {**info, "auth_ok": True, "voices_count": len(voices)}
    except Exception as exc:  # noqa: BLE001
        return {**info, "auth_ok": False, "error": str(exc)}


@dataclass(frozen=True)
class PoolWorkerNode:
    id: str
    name: str
    base_url: str
    api_key: str | None
    is_enabled: bool
    client: WorkerClientProtocol

    @property
    def cache_key(self) -> str:
        return f"{self.id}:{self.base_url}"


def _synthesize_on_client(
    client: WorkerClientProtocol,
    text: str,
    voice: str | None,
    *,
    sample_rate: int,
    temperature: float,
    top_k: int,
    top_p: float,
    repetition_penalty: float,
    max_chars: int,
    retry_429: bool,
) -> np.ndarray:
    if isinstance(client, HTTPWorkerClient):
        return client.synthesize_pcm(
            text,
            voice,
            sample_rate=sample_rate,
            temperature=temperature,
            top_k=top_k,
            top_p=top_p,
            repetition_penalty=repetition_penalty,
            max_chars=max_chars,
            retry_429=retry_429,
        )
    return client.synthesize_pcm(
        text,
        voice,
        sample_rate=sample_rate,
        temperature=temperature,
        top_k=top_k,
        top_p=top_p,
        repetition_penalty=repetition_penalty,
        max_chars=max_chars,
    )


class WorkerPoolClient:
    """Dynamic DB-backed pool of TTS workers with least-busy routing and failover."""

    def __init__(
        self,
        db: StudioDB,
        *,
        timeout: float = 300.0,
        client_factory: Callable[[str, str | None, float], WorkerClientProtocol] | None = None,
        cooldown_seconds: float = 20.0,
        fail_threshold: int = 2,
    ) -> None:
        self.db = db
        self.timeout = timeout
        self._client_factory = client_factory or (
            lambda url, key, to: HTTPWorkerClient(url, api_key=key, timeout=to)
        )
        self._cooldown_seconds = cooldown_seconds
        self._fail_threshold = fail_threshold

        self._lock = threading.Lock()
        self._clients: dict[tuple[str, str], WorkerClientProtocol] = {}
        self._in_flight: dict[str, int] = {}
        self._failures: dict[str, int] = {}
        self._cooldown_until: dict[str, float] = {}
        self._last_max_streams: dict[str, int] = {}
        self._rr_cursor = 0

    def _get_or_create_client(self, base_url: str, api_key: str | None) -> WorkerClientProtocol:
        key = (base_url.rstrip("/"), (api_key or "").strip())
        with self._lock:
            existing = self._clients.get(key)
            if existing is not None:
                return existing
        created = self._client_factory(key[0], key[1] or None, self.timeout)
        with self._lock:
            self._clients.setdefault(key, created)
            return self._clients[key]

    def _row_to_node(self, row: dict[str, Any]) -> PoolWorkerNode:
        url = str(row["base_url"]).rstrip("/")
        api_key = str(row.get("api_key") or "").strip() or None
        return PoolWorkerNode(
            id=str(row["id"]),
            name=str(row["name"]),
            base_url=url,
            api_key=api_key,
            is_enabled=bool(row["is_enabled"]),
            client=self._get_or_create_client(url, api_key),
        )

    def get_all_nodes(self) -> list[PoolWorkerNode]:
        return [self._row_to_node(r) for r in self.db.list_workers(enabled_only=False)]

    def get_enabled_nodes(self) -> list[PoolWorkerNode]:
        return [self._row_to_node(r) for r in self.db.list_workers(enabled_only=True)]

    def invalidate(self, worker_id: str | None = None) -> None:
        with self._lock:
            if worker_id is None:
                self._clients.clear()
                self._failures.clear()
                self._cooldown_until.clear()
                self._last_max_streams.clear()
            else:
                self._failures.pop(worker_id, None)
                self._cooldown_until.pop(worker_id, None)
                self._last_max_streams.pop(worker_id, None)

    def ranked_nodes(self) -> list[PoolWorkerNode]:
        """Return enabled nodes ordered by (not_cooling, in_flight, round_robin)."""
        nodes = self.get_enabled_nodes()
        if not nodes:
            raise WorkerError(
                "Chưa có TTS worker nào đang bật. Hãy thêm hoặc bật worker trong Admin → Workers.",
                status_code=503,
            )
        now = time.monotonic()
        with self._lock:
            n = len(nodes)
            start = self._rr_cursor % n
            self._rr_cursor = (self._rr_cursor + 1) % max(n, 1)
            scored = []
            for idx, node in enumerate(nodes):
                cooling = 1 if self._cooldown_until.get(node.id, 0.0) > now else 0
                in_flight = self._in_flight.get(node.id, 0)
                rr_dist = (idx - start) % n
                scored.append((cooling, in_flight, rr_dist, node))
        scored.sort(key=lambda item: (item[0], item[1], item[2]))
        return [item[3] for item in scored]

    @contextmanager
    def track(self, worker_id: str) -> Iterator[None]:
        with self._lock:
            self._in_flight[worker_id] = self._in_flight.get(worker_id, 0) + 1
        try:
            yield
        finally:
            with self._lock:
                cur = self._in_flight.get(worker_id, 1) - 1
                if cur <= 0:
                    self._in_flight.pop(worker_id, None)
                else:
                    self._in_flight[worker_id] = cur

    def record_success(self, worker_id: str) -> None:
        with self._lock:
            self._failures.pop(worker_id, None)
            self._cooldown_until.pop(worker_id, None)

    def record_failure(self, worker_id: str, *, status_code: int) -> None:
        if status_code not in (502, 503, 504):
            return
        with self._lock:
            count = self._failures.get(worker_id, 0) + 1
            self._failures[worker_id] = count
            if count >= self._fail_threshold:
                self._cooldown_until[worker_id] = time.monotonic() + self._cooldown_seconds

    def effective_parallelism(self) -> int:
        """How many concurrent items Batch/SRT jobs should dispatch across enabled workers."""
        nodes = self.get_enabled_nodes()
        if not nodes:
            return 1
        with self._lock:
            total = sum(max(1, self._last_max_streams.get(n.id, 1)) for n in nodes)
        return max(1, min(total, 8))

    def probe_url(self, base_url: str, api_key: str | None = None) -> dict[str, Any]:
        norm = normalize_worker_url(base_url)
        client = self._client_factory(norm, (api_key or "").strip() or None, self.timeout)
        return probe_worker_client(client)

    def list_nodes_with_health(self) -> list[dict[str, Any]]:
        """Query live `/health` concurrently for every enabled worker row in DB."""
        rows = self.db.list_workers(enabled_only=False)
        if not rows:
            return []

        enabled_nodes = [self._row_to_node(r) for r in rows if r["is_enabled"]]
        health_map: dict[str, dict[str, Any]] = {}

        if enabled_nodes:
            max_workers = min(8, len(enabled_nodes))
            with ThreadPoolExecutor(max_workers=max_workers) as ex:
                futures = {ex.submit(node.client.health): node for node in enabled_nodes}
                for fut, node in futures.items():
                    try:
                        h = dict(fut.result())
                    except Exception as exc:  # noqa: BLE001
                        h = {"online": False, "url": node.base_url, "error": str(exc)}
                    health_map[node.id] = h
                    if h.get("online"):
                        with self._lock:
                            self._last_max_streams[node.id] = max(1, int(h.get("max_streams") or 1))
                        self.record_success(node.id)

        out: list[dict[str, Any]] = []
        now_mono = time.monotonic()
        with self._lock:
            in_flight_snap = dict(self._in_flight)
            cooldown_snap = dict(self._cooldown_until)

        for r in rows:
            wid = str(r["id"])
            enabled = bool(r["is_enabled"])
            h = health_map.get(wid) if enabled else None
            raw_key = str(r.get("api_key") or "")
            if len(raw_key) >= 6:
                key_preview = f"••••{raw_key[-4:]}"
            elif raw_key:
                key_preview = "••••"
            else:
                key_preview = ""
            out.append(
                {
                    "id": wid,
                    "name": r["name"],
                    "base_url": r["base_url"],
                    "is_enabled": enabled,
                    "has_api_key": bool(raw_key),
                    "api_key_preview": key_preview,
                    "in_flight": in_flight_snap.get(wid, 0),
                    "in_cooldown": cooldown_snap.get(wid, 0.0) > now_mono,
                    "online": bool(h.get("online")) if h else False,
                    "status": h.get("status") if h else ("disabled" if not enabled else "offline"),
                    "backend": h.get("backend") if h else None,
                    "max_streams": int(h.get("max_streams") or 0) if h and h.get("online") else 0,
                    "active": int(h.get("active") or 0) if h and h.get("online") else 0,
                    "waiting": int(h.get("waiting") or 0) if h and h.get("online") else 0,
                    "sample_rate": int(h.get("sample_rate") or 48_000) if h else 48_000,
                    "latency_ms": h.get("latency_ms") if h else None,
                    "error": h.get("error") if h else None,
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                }
            )
        return out

    def health(self) -> dict[str, Any]:
        """Aggregated cluster health (backwards-compatible with single-worker shape)."""
        nodes = self.list_nodes_with_health()
        enabled = [n for n in nodes if n["is_enabled"]]
        online = [n for n in enabled if n["online"]]

        if not enabled:
            return {
                "online": False,
                "url": "",
                "status": "offline",
                "backend": "unknown",
                "max_streams": 0,
                "active": 0,
                "waiting": 0,
                "sample_rate": 48_000,
                "total_workers": len(nodes),
                "enabled_workers": 0,
                "online_workers": 0,
                "workers": nodes,
                "error": "Chưa có TTS worker nào đang bật.",
            }

        if len(enabled) == 1:
            url_summary = str(enabled[0]["base_url"])
        else:
            url_summary = f"{len(online)}/{len(enabled)} workers online"

        if not online:
            first_err = next((n["error"] for n in enabled if n.get("error")), "offline")
            return {
                "online": False,
                "url": url_summary,
                "status": "offline",
                "backend": "unknown",
                "max_streams": 0,
                "active": 0,
                "waiting": 0,
                "sample_rate": 48_000,
                "total_workers": len(nodes),
                "enabled_workers": len(enabled),
                "online_workers": 0,
                "workers": nodes,
                "error": first_err,
            }

        backends = sorted({str(n["backend"]) for n in online if n.get("backend")})
        return {
            "online": True,
            "url": url_summary,
            "status": "ok",
            "backend": ", ".join(backends) if backends else "onnx",
            "max_streams": sum(int(n["max_streams"] or 0) for n in online),
            "active": sum(int(n["active"] or 0) for n in online),
            "waiting": sum(int(n["waiting"] or 0) for n in online),
            "sample_rate": int(online[0]["sample_rate"] or 48_000),
            "total_workers": len(nodes),
            "enabled_workers": len(enabled),
            "online_workers": len(online),
            "workers": nodes,
        }

    def list_voices(self) -> list[dict[str, Any]]:
        nodes = self.ranked_nodes()
        last_err: WorkerError | None = None
        for node in nodes:
            try:
                voices = node.client.list_voices()
                self.record_success(node.id)
                return voices
            except WorkerError as exc:
                self.record_failure(node.id, status_code=exc.status_code)
                last_err = exc
        raise last_err or WorkerError("Không kết nối được TTS worker nào.", status_code=503)

    def enroll_voice(self, worker_voice_id: str, audio_path: Path, *, denoise: bool = True) -> None:
        self.enroll_voice_on_any(worker_voice_id, audio_path, denoise=denoise)

    def enroll_voice_on_any(
        self, worker_voice_id: str, audio_path: Path, *, denoise: bool = True
    ) -> PoolWorkerNode:
        nodes = self.ranked_nodes()
        last_err: WorkerError | None = None
        for node in nodes:
            try:
                node.client.enroll_voice(worker_voice_id, audio_path, denoise=denoise)
                self.record_success(node.id)
                return node
            except WorkerError as exc:
                if exc.status_code in (400, 404):
                    raise
                self.record_failure(node.id, status_code=exc.status_code)
                last_err = exc
        raise last_err or WorkerError(
            "Không có TTS worker khả dụng để đăng ký giọng.", status_code=503
        )

    def synthesize_pcm(
        self,
        text: str,
        voice: str | None,
        *,
        sample_rate: int = 48_000,
        temperature: float = 0.8,
        top_k: int = 25,
        top_p: float = 0.95,
        repetition_penalty: float = 1.2,
        max_chars: int = 256,
    ) -> np.ndarray:
        nodes = self.ranked_nodes()
        last_err: WorkerError | None = None
        single = len(nodes) == 1
        for pass_idx in range(2):
            saw_429 = False
            for node in nodes:
                with self.track(node.id):
                    try:
                        samples = _synthesize_on_client(
                            node.client,
                            text,
                            voice,
                            sample_rate=sample_rate,
                            temperature=temperature,
                            top_k=top_k,
                            top_p=top_p,
                            repetition_penalty=repetition_penalty,
                            max_chars=max_chars,
                            retry_429=single,
                        )
                        self.record_success(node.id)
                        return samples
                    except WorkerError as exc:
                        if exc.status_code == 400:
                            raise
                        if exc.status_code == 429:
                            saw_429 = True
                            last_err = exc
                            continue
                        if exc.status_code in (502, 503, 504):
                            self.record_failure(node.id, status_code=exc.status_code)
                            last_err = exc
                            continue
                        raise
            if not single and saw_429 and pass_idx == 0:
                time.sleep(1.5)
                continue
            break
        raise last_err or WorkerError("Không có TTS worker khả dụng.", status_code=503)


class VoiceSyncService:
    """Keeps SQLite voice catalog and one or more stateless TTS workers in sync."""

    def __init__(self, db: StudioDB, worker: WorkerClientProtocol) -> None:
        self.db = db
        self.worker = worker
        self._enrolled_lock = threading.Lock()
        self._enrolled_by_worker: dict[str, set[str]] = {}

    def clear_worker_cache(self, worker_id: str | None = None) -> None:
        with self._enrolled_lock:
            if worker_id is None:
                self._enrolled_by_worker.clear()
                return
            prefix = f"{worker_id}:"
            for key in [k for k in self._enrolled_by_worker if k.startswith(prefix)]:
                self._enrolled_by_worker.pop(key, None)

    def _is_enrolled(self, worker_key: str, wid: str) -> bool:
        with self._enrolled_lock:
            return wid in self._enrolled_by_worker.get(worker_key, set())

    def _mark_enrolled(self, worker_key: str, wid: str) -> None:
        with self._enrolled_lock:
            self._enrolled_by_worker.setdefault(worker_key, set()).add(wid)

    def _ensure_enrolled_on(
        self,
        worker_key: str,
        client: WorkerClientProtocol,
        voice_row: dict[str, Any],
        *,
        force: bool = False,
    ) -> None:
        if voice_row["scope"] == "preset":
            return
        wid = voice_row["worker_voice_id"]
        if not force and self._is_enrolled(worker_key, wid):
            return
        audio_path = voice_row.get("audio_path")
        if not audio_path:
            raise WorkerError("Giọng clone không còn file mẫu trên máy chủ.", status_code=404)
        client.enroll_voice(wid, Path(audio_path), denoise=bool(voice_row["denoise"]))
        self._mark_enrolled(worker_key, wid)

    def enroll_cloned_voice(
        self, worker_voice_id: str, audio_path: Path, *, denoise: bool = True
    ) -> None:
        """Enroll a newly cloned voice on a healthy worker and record its enrollment state."""
        if isinstance(self.worker, WorkerPoolClient):
            node = self.worker.enroll_voice_on_any(worker_voice_id, audio_path, denoise=denoise)
            self._mark_enrolled(node.cache_key, worker_voice_id)
            return
        self.worker.enroll_voice(worker_voice_id, audio_path, denoise=denoise)
        self._mark_enrolled("default", worker_voice_id)

    def sync_presets(self) -> int:
        """Pull preset voices from worker and upsert into DB without overriding admin flags."""
        worker_voices = self.worker.list_voices()
        now = utc_now()
        synced = 0
        with self.db.tx() as conn:
            existing_non_presets = {
                row["worker_voice_id"]
                for row in conn.execute(
                    "SELECT worker_voice_id FROM voices WHERE scope != 'preset'"
                ).fetchall()
            }
            for item in worker_voices:
                vid = str(item.get("id", "")).strip()
                if (
                    not vid
                    or vid.startswith(TEMP_VOICE_PREFIX)
                    or vid.startswith(CLONED_VOICE_PREFIX)
                ):
                    continue
                if vid in existing_non_presets:
                    continue
                desc = str(item.get("description", "")).strip()
                gender = str(item.get("gender", "")).strip().lower()
                region = parse_region_from_description(desc)
                existing = conn.execute(
                    "SELECT id FROM voices WHERE worker_voice_id = ?", (vid,)
                ).fetchone()
                if existing is None:
                    conn.execute(
                        """
                        INSERT INTO voices (
                            id, worker_voice_id, display_name, description, scope,
                            owner_user_id, audio_path, gender, region, denoise,
                            is_enabled, is_default, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, 'preset', NULL, NULL, ?, ?, 0, 1, 0, ?, ?)
                        """,
                        (new_id("vp"), vid, vid, desc, gender, region, now, now),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE voices
                        SET gender = COALESCE(NULLIF(?, ''), gender),
                            region = COALESCE(NULLIF(?, ''), region),
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (gender, region, now, existing["id"]),
                    )
                synced += 1

            has_default = conn.execute(
                "SELECT id FROM voices WHERE is_default = 1 AND is_enabled = 1 LIMIT 1"
            ).fetchone()
            if has_default is None:
                preferred = conn.execute(
                    """
                    SELECT id FROM voices
                    WHERE scope = 'preset' AND is_enabled = 1
                    ORDER BY CASE WHEN worker_voice_id = 'Hải Đăng' THEN 0 ELSE 1 END, display_name
                    LIMIT 1
                    """
                ).fetchone()
                if preferred is not None:
                    conn.execute(
                        "UPDATE voices SET is_default = 1 WHERE id = ?", (preferred["id"],)
                    )
        return synced

    def sync_all_cloned(self) -> tuple[int, list[str]]:
        """Re-enroll every persisted cloned voice across all enabled TTS workers."""
        ok, _workers_synced, errors = self.sync_all_cloned_detailed()
        return ok, errors

    def sync_all_cloned_detailed(self) -> tuple[int, int, list[str]]:
        """Re-enroll cloned voices across all enabled workers, returning (voices_ok, workers_ok, errors)."""
        rows = self.db.query_all(
            "SELECT * FROM voices WHERE scope IN ('shared', 'private') AND audio_path IS NOT NULL"
        )
        if isinstance(self.worker, WorkerPoolClient):
            nodes = self.worker.get_enabled_nodes()
            if not nodes:
                return 0, 0, ["Chưa có TTS worker nào đang bật."]
            total_ok = 0
            workers_ok = 0
            errors: list[str] = []
            for node in nodes:
                node_had_success = False
                for row in rows:
                    path = Path(row["audio_path"])
                    try:
                        node.client.enroll_voice(
                            row["worker_voice_id"], path, denoise=bool(row["denoise"])
                        )
                        self._mark_enrolled(node.cache_key, row["worker_voice_id"])
                        self.worker.record_success(node.id)
                        total_ok += 1
                        node_had_success = True
                    except Exception as exc:  # noqa: BLE001
                        errors.append(f"[{node.name}] {row['display_name']}: {exc}")
                if node_had_success or not rows:
                    workers_ok += 1
            return total_ok, workers_ok, errors

        ok = 0
        errors = []
        for row in rows:
            path = Path(row["audio_path"])
            try:
                self.worker.enroll_voice(row["worker_voice_id"], path, denoise=bool(row["denoise"]))
                self._mark_enrolled("default", row["worker_voice_id"])
                ok += 1
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{row['display_name']}: {exc}")
        return ok, 1 if ok or not rows else 0, errors

    def ensure_enrolled(self, voice_row: dict[str, Any], *, force: bool = False) -> None:
        self._ensure_enrolled_on("default", self.worker, voice_row, force=force)

    def _synthesize_on_node(
        self,
        worker_key: str,
        client: WorkerClientProtocol,
        voice_row: dict[str, Any],
        text: str,
        *,
        sample_rate: int,
        temperature: float,
        top_k: int,
        top_p: float,
        repetition_penalty: float,
        max_chars: int,
        retry_429: bool,
    ) -> np.ndarray:
        self._ensure_enrolled_on(worker_key, client, voice_row, force=False)
        wid = voice_row["worker_voice_id"]
        try:
            return _synthesize_on_client(
                client,
                text,
                wid,
                sample_rate=sample_rate,
                temperature=temperature,
                top_k=top_k,
                top_p=top_p,
                repetition_penalty=repetition_penalty,
                max_chars=max_chars,
                retry_429=retry_429,
            )
        except WorkerError as exc:
            # If this worker restarted, cloned voices disappeared from its RAM: re-enroll once on this same node.
            if (
                voice_row["scope"] != "preset"
                and exc.status_code == 400
                and "unknown voice" in exc.detail.lower()
            ):
                log.info("Worker (%s) forgot cloned voice %s; re-enrolling...", worker_key, wid)
                self._ensure_enrolled_on(worker_key, client, voice_row, force=True)
                return _synthesize_on_client(
                    client,
                    text,
                    wid,
                    sample_rate=sample_rate,
                    temperature=temperature,
                    top_k=top_k,
                    top_p=top_p,
                    repetition_penalty=repetition_penalty,
                    max_chars=max_chars,
                    retry_429=retry_429,
                )
            raise

    def synthesize_voice(
        self,
        voice_row: dict[str, Any],
        text: str,
        *,
        sample_rate: int = 48_000,
        temperature: float = 0.8,
        top_k: int = 25,
        top_p: float = 0.95,
        repetition_penalty: float = 1.2,
        max_chars: int = 256,
    ) -> np.ndarray:
        if not isinstance(self.worker, WorkerPoolClient):
            return self._synthesize_on_node(
                "default",
                self.worker,
                voice_row,
                text,
                sample_rate=sample_rate,
                temperature=temperature,
                top_k=top_k,
                top_p=top_p,
                repetition_penalty=repetition_penalty,
                max_chars=max_chars,
                retry_429=True,
            )

        pool = self.worker
        nodes = pool.ranked_nodes()
        single = len(nodes) == 1
        last_err: WorkerError | None = None
        for pass_idx in range(2):
            saw_429 = False
            for node in nodes:
                with pool.track(node.id):
                    try:
                        samples = self._synthesize_on_node(
                            node.cache_key,
                            node.client,
                            voice_row,
                            text,
                            sample_rate=sample_rate,
                            temperature=temperature,
                            top_k=top_k,
                            top_p=top_p,
                            repetition_penalty=repetition_penalty,
                            max_chars=max_chars,
                            retry_429=single,
                        )
                        pool.record_success(node.id)
                        return samples
                    except WorkerError as exc:
                        if exc.status_code in (400, 404):
                            raise
                        if exc.status_code == 429:
                            saw_429 = True
                            last_err = exc
                            continue
                        if exc.status_code in (502, 503, 504):
                            pool.record_failure(node.id, status_code=exc.status_code)
                            last_err = exc
                            continue
                        raise
            if not single and saw_429 and pass_idx == 0:
                time.sleep(1.5)
                continue
            break
        raise last_err or WorkerError("Không có TTS worker khả dụng.", status_code=503)

    def synthesize_temp_clone(
        self,
        text: str,
        temp_audio_path: Path,
        *,
        denoise: bool = True,
        sample_rate: int = 48_000,
        temperature: float = 0.8,
        top_k: int = 25,
        top_p: float = 0.95,
        repetition_penalty: float = 1.2,
        max_chars: int = 256,
    ) -> np.ndarray:
        tmp_wid = f"{TEMP_VOICE_PREFIX}{uuid.uuid4().hex[:10]}"
        if not isinstance(self.worker, WorkerPoolClient):
            self.worker.enroll_voice(tmp_wid, temp_audio_path, denoise=denoise)
            return self.worker.synthesize_pcm(
                text,
                tmp_wid,
                sample_rate=sample_rate,
                temperature=temperature,
                top_k=top_k,
                top_p=top_p,
                repetition_penalty=repetition_penalty,
                max_chars=max_chars,
            )

        pool = self.worker
        nodes = pool.ranked_nodes()
        single = len(nodes) == 1
        last_err: WorkerError | None = None
        for pass_idx in range(2):
            saw_429 = False
            for node in nodes:
                with pool.track(node.id):
                    try:
                        # Pin both enroll and synthesize onto the exact same worker node.
                        node.client.enroll_voice(tmp_wid, temp_audio_path, denoise=denoise)
                        samples = _synthesize_on_client(
                            node.client,
                            text,
                            tmp_wid,
                            sample_rate=sample_rate,
                            temperature=temperature,
                            top_k=top_k,
                            top_p=top_p,
                            repetition_penalty=repetition_penalty,
                            max_chars=max_chars,
                            retry_429=single,
                        )
                        pool.record_success(node.id)
                        return samples
                    except WorkerError as exc:
                        if exc.status_code in (400, 404):
                            raise
                        if exc.status_code == 429:
                            saw_429 = True
                            last_err = exc
                            continue
                        if exc.status_code in (502, 503, 504):
                            pool.record_failure(node.id, status_code=exc.status_code)
                            last_err = exc
                            continue
                        raise
            if not single and saw_429 and pass_idx == 0:
                time.sleep(1.5)
                continue
            break
        raise last_err or WorkerError("Không có TTS worker khả dụng.", status_code=503)
