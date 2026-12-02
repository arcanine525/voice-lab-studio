"""End-to-end API tests for Voice Lab Studio backend using an in-memory FakeWorker."""

from __future__ import annotations

import io
import time
import wave
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

from voice_lab_studio.app import create_app
from voice_lab_studio.config import StudioSettings
from voice_lab_studio.srt import format_ms, lay_on_timeline, parse_srt
from voice_lab_studio.worker_client import WorkerError


def _make_wav_bytes(seconds: float = 0.25, sample_rate: int = 16_000) -> bytes:
    n = int(seconds * sample_rate)
    t = np.linspace(0, seconds, n, endpoint=False)
    pcm = (np.sin(2 * np.pi * 440 * t) * 10000).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


class FakeWorker:
    def __init__(
        self,
        *,
        url: str = "http://fake-worker",
        expected_api_key: str | None = None,
        max_streams: int = 1,
    ) -> None:
        self.url = url
        self.expected_api_key = expected_api_key
        self.provided_api_key: str | None = None
        self.max_streams = max_streams
        self.online = True
        self.busy_429 = False
        self.presets = [
            {"id": "Hải Đăng", "description": "Nam · Bắc · Phong cách tự nhiên", "gender": "male"},
            {"id": "Mai Anh", "description": "Nữ · Bắc · Phong cách tin tức", "gender": "female"},
            {"id": "Thùy Dung", "description": "Nữ · Nam · Phong cách tin tức", "gender": "female"},
        ]
        self.enrolled: dict[str, Path] = {}
        self.calls: list[tuple[str, str | None]] = []

    def simulate_restart(self) -> None:
        self.enrolled.clear()

    def _check_auth(self) -> None:
        if self.expected_api_key and self.provided_api_key != self.expected_api_key:
            raise WorkerError("Invalid API key (HTTP 401)", status_code=502)

    def health(self) -> dict[str, Any]:
        if not self.online:
            return {"online": False, "url": self.url, "error": "offline"}
        return {
            "online": True,
            "url": self.url,
            "status": "ok",
            "backend": "onnx",
            "max_streams": self.max_streams,
            "active": 0,
            "waiting": 0,
            "sample_rate": 48_000,
        }

    def list_voices(self) -> list[dict[str, Any]]:
        if not self.online:
            raise WorkerError("offline", status_code=503)
        self._check_auth()
        return list(self.presets)

    def enroll_voice(self, worker_voice_id: str, audio_path: Path, *, denoise: bool = True) -> None:
        if not self.online:
            raise WorkerError("offline", status_code=503)
        self._check_auth()
        if self.busy_429:
            raise WorkerError("busy", status_code=429)
        assert audio_path.is_file()
        self.enrolled[worker_voice_id] = audio_path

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
        if not self.online:
            raise WorkerError("offline", status_code=503)
        self._check_auth()
        if self.busy_429:
            raise WorkerError("busy", status_code=429)
        preset_ids = {p["id"] for p in self.presets}
        if voice and voice not in preset_ids and voice not in self.enrolled:
            raise WorkerError(f"unknown voice '{voice}'", status_code=400)
        self.calls.append((text, voice))
        # Generate short deterministic sine wave (~0.25s)
        n = max(sample_rate // 4, min(sample_rate, len(text) * (sample_rate // 40)))
        return (np.sin(np.linspace(0, 12, n)) * 0.25).astype(np.float32)


@pytest.fixture
def studio(tmp_path: Path) -> tuple[TestClient, FakeWorker]:
    worker = FakeWorker()
    settings = StudioSettings(
        worker_url="http://fake-worker",
        data_dir=tmp_path / "studio_data",
        jwt_secret="test-secret-key-for-unit-tests",
        admin_username="admin",
        admin_email="admin@example.com",
        admin_password="secret-password",
        default_max_voices=2,
        default_max_chars=500,
        web_dist_dir=tmp_path / "nonexistent_dist",
    )
    app = create_app(settings=settings, worker=worker)
    with TestClient(app) as client:
        yield client, worker


def _auth_header(client: TestClient, identifier: str, password: str) -> dict[str, str]:
    resp = client.post("/api/auth/login", json={"identifier": identifier, "password": password})
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_register_pending_approval_and_login_flow(studio: tuple[TestClient, FakeWorker]) -> None:
    client, _ = studio

    # Self-register creates a pending account
    reg = client.post(
        "/api/auth/register",
        json={
            "username": "alice",
            "email": "alice@example.com",
            "display_name": "Alice Nguyen",
            "password": "password123",
        },
    )
    assert reg.status_code == 201
    assert reg.json()["status"] == "pending"
    alice_id = reg.json()["user"]["id"]

    # Pending account cannot log in yet
    blocked = client.post(
        "/api/auth/login", json={"identifier": "alice", "password": "password123"}
    )
    assert blocked.status_code == 403
    assert "phê duyệt" in blocked.json()["detail"]

    # Admin logs in and sees pending user count
    admin_hdr = _auth_header(client, "admin", "secret-password")
    me = client.get("/api/auth/me", headers=admin_hdr)
    assert me.status_code == 200
    assert me.json()["pending_users_count"] == 1

    # Admin approves Alice
    approved = client.post(f"/api/admin/users/{alice_id}/approve", headers=admin_hdr)
    assert approved.status_code == 200
    assert approved.json()["user"]["status"] == "active"

    # Alice can now log in by email or username
    alice_hdr = _auth_header(client, "alice@example.com", "password123")
    alice_me = client.get("/api/auth/me", headers=alice_hdr)
    assert alice_me.status_code == 200
    assert alice_me.json()["user"]["username"] == "alice"

    # Member cannot access admin endpoints
    forbidden = client.get("/api/admin/overview", headers=alice_hdr)
    assert forbidden.status_code == 403


def test_voices_clone_isolation_quota_and_worker_restart_recovery(
    studio: tuple[TestClient, FakeWorker],
) -> None:
    client, worker = studio
    admin_hdr = _auth_header(client, "admin", "secret-password")

    # Create two active members
    for uname in ("bob", "carol"):
        res = client.post(
            "/api/admin/users",
            headers=admin_hdr,
            json={
                "username": uname,
                "email": f"{uname}@example.com",
                "display_name": uname.title(),
                "password": "password123",
                "role": "member",
                "max_cloned_voices": 1,
                "max_chars_per_request": 200,
            },
        )
        assert res.status_code == 201

    bob_hdr = _auth_header(client, "bob", "password123")
    carol_hdr = _auth_header(client, "carol", "password123")

    # Presets synced on startup
    voices_resp = client.get("/api/voices", headers=bob_hdr)
    assert voices_resp.status_code == 200
    voices = voices_resp.json()["voices"]
    assert len(voices) == 3
    assert any(
        v["display_name"] == "Hải Đăng" and v["is_default"] and v["region"] == "Bắc" for v in voices
    )
    assert any(v["display_name"] == "Thùy Dung" and v["region"] == "Nam" for v in voices)

    # Consent required for cloning
    wav = _make_wav_bytes()
    no_consent = client.post(
        "/api/voices/clone",
        headers=bob_hdr,
        data={"name": "Giọng Bob", "consent_confirmed": "false"},
        files={"file": ("bob.wav", wav, "audio/wav")},
    )
    assert no_consent.status_code == 400

    # Bob clones a private voice with preview text
    cloned = client.post(
        "/api/voices/clone",
        headers=bob_hdr,
        data={
            "name": "Giọng Bob",
            "description": "Thu bằng micro",
            "denoise": "true",
            "consent_confirmed": "true",
            "preview_text": "Xin chào từ giọng clone của Bob.",
        },
        files={"file": ("bob.wav", wav, "audio/wav")},
    )
    assert cloned.status_code == 201, cloned.text
    bob_voice = cloned.json()["voice"]
    assert bob_voice["scope"] == "private"
    assert cloned.json()["preview_generation"] is not None

    # Bob's quota (max_cloned_voices=1) blocks a second voice
    over_quota = client.post(
        "/api/voices/clone",
        headers=bob_hdr,
        data={"name": "Giọng Bob 2", "consent_confirmed": "true"},
        files={"file": ("bob2.wav", wav, "audio/wav")},
    )
    assert over_quota.status_code == 403

    # Carol cannot see or use Bob's private voice
    carol_voices = client.get("/api/voices", headers=carol_hdr).json()["voices"]
    assert all(v["id"] != bob_voice["id"] for v in carol_voices)
    carol_try = client.post(
        "/api/tts/synthesize",
        headers=carol_hdr,
        json={"text": "Xin chào", "voice_id": bob_voice["id"]},
    )
    assert carol_try.status_code == 403

    # Simulate worker restart (enrolled voices wiped from worker RAM)
    worker.simulate_restart()
    assert not worker.enrolled

    # Bob synthesizes with his cloned voice — Studio auto re-enrolls seamlessly!
    tts_res = client.post(
        "/api/tts/synthesize",
        headers=bob_hdr,
        json={"text": "Thử lại sau khi worker restart.", "voice_id": bob_voice["id"]},
    )
    assert tts_res.status_code == 200, tts_res.text
    assert bob_voice["worker_voice_id"] in worker.enrolled

    # Admin promotes Bob's voice to shared — now Carol sees and can use it!
    promo = client.patch(
        f"/api/admin/voices/{bob_voice['id']}",
        headers=admin_hdr,
        json={"scope": "shared"},
    )
    assert promo.status_code == 200
    assert promo.json()["voice"]["scope"] == "shared"
    carol_ok = client.post(
        "/api/tts/synthesize",
        headers=carol_hdr,
        json={"text": "Carol dùng giọng chung.", "voice_id": bob_voice["id"]},
    )
    assert carol_ok.status_code == 200


def test_tts_char_quota_temp_clone_and_history_isolation(
    studio: tuple[TestClient, FakeWorker],
) -> None:
    client, _ = studio
    admin_hdr = _auth_header(client, "admin", "secret-password")

    client.post(
        "/api/admin/users",
        headers=admin_hdr,
        json={
            "username": "dan",
            "email": "dan@example.com",
            "display_name": "Dan",
            "password": "password123",
            "max_chars_per_request": 100,
        },
    )
    dan_hdr = _auth_header(client, "dan", "password123")

    # Exceeding character limit fails with 400
    too_long = client.post(
        "/api/tts/synthesize",
        headers=dan_hdr,
        json={"text": "a" * 101},
    )
    assert too_long.status_code == 400

    # One-off temporary clone synthesizes without adding a voice to library
    wav = _make_wav_bytes()
    temp_res = client.post(
        "/api/tts/temp-clone",
        headers=dan_hdr,
        data={"text": "Clone tạm một lần duy nhất.", "temperature": "0.8", "sample_rate": "48000"},
        files={"file": ("sample.wav", wav, "audio/wav")},
    )
    assert temp_res.status_code == 200, temp_res.text
    gen = temp_res.json()["generation"]
    assert gen["kind"] == "temp_clone"
    assert gen["has_audio"] is True

    # No custom voices added to library
    voices = client.get("/api/voices", headers=dan_hdr).json()["voices"]
    assert all(v["scope"] == "preset" for v in voices)

    # Audio downloadable by Dan
    audio_resp = client.get(f"/api/history/{gen['id']}/audio", headers=dan_hdr)
    assert audio_resp.status_code == 200
    assert audio_resp.content[:4] == b"RIFF"


def test_async_batch_and_srt_jobs(studio: tuple[TestClient, FakeWorker]) -> None:
    client, _ = studio
    admin_hdr = _auth_header(client, "admin", "secret-password")

    # Start batch job
    batch_resp = client.post(
        "/api/jobs/batch",
        headers=admin_hdr,
        json={"text": "# comment line\nXin chào dòng một.\n\nXin chào dòng hai."},
    )
    assert batch_resp.status_code == 202
    job_id = batch_resp.json()["job"]["id"]

    # Wait until finished
    job = None
    for _ in range(50):
        job = client.get(f"/api/jobs/{job_id}", headers=admin_hdr).json()["job"]
        if job["status"] in ("completed", "failed", "cancelled"):
            break
        time.sleep(0.05)
    assert job is not None and job["status"] == "completed", job
    assert job["completed_items"] == 2
    gen_id = job["generation_id"]
    assert gen_id

    # Zip and individual item audio downloadable
    zip_resp = client.get(f"/api/history/{gen_id}/zip", headers=admin_hdr)
    assert zip_resp.status_code == 200
    assert zip_resp.content[:2] == b"PK"
    item1 = client.get(f"/api/history/{gen_id}/items/1", headers=admin_hdr)
    assert item1.status_code == 200
    assert item1.content[:4] == b"RIFF"

    # SRT preview & job
    srt_text = (
        "1\n00:00:00,000 --> 00:00:01,500\nXin chào các bạn.\n\n"
        "2\n00:00:02,000 --> 00:00:04,000\nĐây là bản đọc từ file phụ đề.\n"
    )
    parsed = client.post("/api/jobs/srt/parse", headers=admin_hdr, json={"srt_text": srt_text})
    assert parsed.status_code == 200
    assert parsed.json()["count"] == 2

    srt_resp = client.post(
        "/api/jobs/srt",
        headers=admin_hdr,
        json={"srt_text": srt_text, "keep_timing": True},
    )
    assert srt_resp.status_code == 202
    srt_job_id = srt_resp.json()["job"]["id"]
    srt_job = None
    for _ in range(50):
        srt_job = client.get(f"/api/jobs/{srt_job_id}", headers=admin_hdr).json()["job"]
        if srt_job["status"] in ("completed", "failed", "cancelled"):
            break
        time.sleep(0.05)
    assert srt_job is not None and srt_job["status"] == "completed", srt_job
    srt_audio = client.get(f"/api/history/{srt_job['generation_id']}/audio", headers=admin_hdr)
    assert srt_audio.status_code == 200
    assert srt_audio.content[:4] == b"RIFF"

    # Admin overview & audit logs reflect activity
    overview = client.get("/api/admin/overview", headers=admin_hdr).json()
    assert overview["worker"]["online"] is True
    assert overview["generations_total"]["count"] >= 2
    logs = client.get("/api/admin/audit-logs", headers=admin_hdr).json()
    actions = {item["action"] for item in logs["items"]}
    assert "tts.batch" in actions and "tts.srt" in actions


def test_srt_timeline_push_on_overrun() -> None:
    cues = parse_srt(
        "1\n00:00:00,000 --> 00:00:00,500\nCâu một\n\n2\n00:00:00,500 --> 00:00:01,000\nCâu hai\n"
    )
    assert len(cues) == 2
    assert format_ms(cues[1].start_ms) == "00:00:00,500"
    # First clip is 1.0s long while second starts at 0.5s -> pushed by 0.5s
    clips = [np.ones(1000, dtype=np.float32), np.ones(500, dtype=np.float32)]
    track, pushed, max_shift = lay_on_timeline(clips, cues, sample_rate=1000)
    assert pushed == 1
    assert abs(max_shift - 0.5) < 0.01
    assert len(track) >= 1500


def test_admin_workers_crud_probe_and_validation(tmp_path: Path) -> None:
    worker_a = FakeWorker(url="http://worker-a:8000")
    worker_b = FakeWorker(url="http://worker-b:8000", expected_api_key="wk_secret_999")
    workers_by_url = {"http://worker-a:8000": worker_a, "http://worker-b:8000": worker_b}

    def factory(url: str, key: str | None, _timeout: float) -> FakeWorker:
        w = workers_by_url[url]
        w.provided_api_key = key
        return w

    settings = StudioSettings(
        worker_url="http://worker-a:8000",
        data_dir=tmp_path / "studio_data",
        jwt_secret="test-secret-workers",
        admin_username="admin",
        admin_email="admin@example.com",
        admin_password="secret-password",
        web_dist_dir=tmp_path / "nonexistent_dist",
    )
    app = create_app(settings=settings, worker_factory=factory)

    with TestClient(app) as client:
        admin_hdr = _auth_header(client, "admin", "secret-password")

        # Seeded default worker exists
        listed = client.get("/api/admin/workers", headers=admin_hdr)
        assert listed.status_code == 200
        assert len(listed.json()["workers"]) == 1
        assert listed.json()["workers"][0]["base_url"] == "http://worker-a:8000"

        # Invalid URLs / SSRF metadata host rejected
        for bad_url in [
            "ftp://worker-b:8000",
            "http://169.254.169.254/latest/meta-data",
            "http://user:pass@worker-b:8000",
            "http://worker-b:8000?foo=bar",
        ]:
            resp = client.post(
                "/api/admin/workers",
                headers=admin_hdr,
                json={"name": "Bad", "base_url": bad_url},
            )
            assert resp.status_code == 400, (bad_url, resp.text)

        # Test probe catches bad API key vs valid API key
        bad_probe = client.post(
            "/api/admin/workers/test",
            headers=admin_hdr,
            json={"base_url": "http://worker-b:8000", "api_key": "wrong-key"},
        )
        assert bad_probe.status_code == 200
        assert bad_probe.json()["online"] is True
        assert bad_probe.json()["auth_ok"] is False

        ok_probe = client.post(
            "/api/admin/workers/test",
            headers=admin_hdr,
            json={"base_url": "http://worker-b:8000/", "api_key": "wk_secret_999"},
        )
        assert ok_probe.status_code == 200
        assert ok_probe.json()["online"] is True
        assert ok_probe.json()["auth_ok"] is True

        # Create Worker B dynamically with trailing slash normalized & secret masked
        created = client.post(
            "/api/admin/workers",
            headers=admin_hdr,
            json={
                "name": "Mac Studio Remote",
                "base_url": "http://worker-b:8000/",
                "api_key": "wk_secret_999",
                "is_enabled": True,
            },
        )
        assert created.status_code == 201, created.text
        wb = created.json()["worker"]
        assert wb["base_url"] == "http://worker-b:8000"
        assert wb["has_api_key"] is True
        assert wb["api_key_preview"] == "••••_999"
        assert "wk_secret_999" not in str(wb)

        # Duplicate URL rejected with 409
        dup = client.post(
            "/api/admin/workers",
            headers=admin_hdr,
            json={"name": "Dup", "base_url": "http://worker-b:8000"},
        )
        assert dup.status_code == 409

        # Overview aggregates 2/2 online workers & 2 streams
        overview = client.get("/api/admin/overview", headers=admin_hdr).json()
        assert overview["worker"]["online_workers"] == 2
        assert overview["worker"]["enabled_workers"] == 2
        assert overview["worker"]["max_streams"] == 2

        # Patch: disable then re-enable without wiping saved API key
        upd = client.patch(
            f"/api/admin/workers/{wb['id']}",
            headers=admin_hdr,
            json={"name": "Mac M3 Pro", "is_enabled": False},
        )
        assert upd.status_code == 200
        assert upd.json()["worker"]["name"] == "Mac M3 Pro"
        assert upd.json()["worker"]["is_enabled"] is False
        assert upd.json()["worker"]["has_api_key"] is True

        # Clear API key explicitly
        cleared = client.patch(
            f"/api/admin/workers/{wb['id']}",
            headers=admin_hdr,
            json={"clear_api_key": True},
        )
        assert cleared.status_code == 200
        assert cleared.json()["worker"]["has_api_key"] is False

        # Delete Worker B
        deleted = client.delete(f"/api/admin/workers/{wb['id']}", headers=admin_hdr)
        assert deleted.status_code == 200
        assert len(client.get("/api/admin/workers", headers=admin_hdr).json()["workers"]) == 1


def test_multi_worker_routing_failover_reenroll_temp_clone_and_parallel_batch(
    tmp_path: Path,
) -> None:
    worker_a = FakeWorker(url="http://worker-a:8000")
    worker_b = FakeWorker(url="http://worker-b:8000")
    workers_by_url = {"http://worker-a:8000": worker_a, "http://worker-b:8000": worker_b}

    def factory(url: str, key: str | None, _timeout: float) -> FakeWorker:
        w = workers_by_url[url]
        w.provided_api_key = key
        return w

    settings = StudioSettings(
        worker_url="http://worker-a:8000",
        data_dir=tmp_path / "studio_data",
        jwt_secret="test-secret-multi",
        admin_username="admin",
        admin_email="admin@example.com",
        admin_password="secret-password",
        web_dist_dir=tmp_path / "nonexistent_dist",
    )
    app = create_app(settings=settings, worker_factory=factory)

    with TestClient(app) as client:
        admin_hdr = _auth_header(client, "admin", "secret-password")

        # Add Worker B dynamically at runtime (no restart)
        res = client.post(
            "/api/admin/workers",
            headers=admin_hdr,
            json={"name": "Worker B", "base_url": "http://worker-b:8000"},
        )
        assert res.status_code == 201

        # 1. Round-robin distributes across both workers
        r1 = client.post("/api/tts/synthesize", headers=admin_hdr, json={"text": "Câu một."})
        r2 = client.post("/api/tts/synthesize", headers=admin_hdr, json={"text": "Câu hai."})
        assert r1.status_code == 200 and r2.status_code == 200
        assert len(worker_a.calls) >= 1 and len(worker_b.calls) >= 1

        # 2. Cloned voice auto-enrolls independently on BOTH workers & survives individual restart
        clone_resp = client.post(
            "/api/voices/clone",
            headers=admin_hdr,
            data={"name": "Giọng đa máy", "scope": "shared", "consent_confirmed": "true"},
            files={"file": ("sample.wav", _make_wav_bytes(), "audio/wav")},
        )
        assert clone_resp.status_code == 201
        vid = clone_resp.json()["voice"]["id"]
        wid = clone_resp.json()["voice"]["worker_voice_id"]

        # Synthesize twice so both A and B serve it
        s1 = client.post(
            "/api/tts/synthesize", headers=admin_hdr, json={"text": "Test clone 1", "voice_id": vid}
        )
        s2 = client.post(
            "/api/tts/synthesize", headers=admin_hdr, json={"text": "Test clone 2", "voice_id": vid}
        )
        assert s1.status_code == 200 and s2.status_code == 200
        assert wid in worker_a.enrolled and wid in worker_b.enrolled

        # Simulate restart on Worker B only -> auto re-enroll still recovers transparently
        worker_b.simulate_restart()
        worker_a.online = False
        s3 = client.post(
            "/api/tts/synthesize",
            headers=admin_hdr,
            json={"text": "Test after B restart", "voice_id": vid},
        )
        assert s3.status_code == 200
        assert wid in worker_b.enrolled
        worker_a.online = True

        # 3. Failover on 429 busy -> immediately succeeds on the other worker
        worker_a.busy_429 = True
        calls_b_before = len(worker_b.calls)
        s4 = client.post("/api/tts/synthesize", headers=admin_hdr, json={"text": "Failover 429"})
        assert s4.status_code == 200
        assert len(worker_b.calls) == calls_b_before + 1
        worker_a.busy_429 = False

        # 4. Temp-clone pins BOTH enroll and synthesize on the exact same worker node
        tmp_resp = client.post(
            "/api/tts/temp-clone",
            headers=admin_hdr,
            data={"text": "Đọc thử giọng tạm trên đa worker"},
            files={"file": ("ref.wav", _make_wav_bytes(), "audio/wav")},
        )
        assert tmp_resp.status_code == 200
        all_tmp_calls = [
            (w, voice)
            for w in (worker_a, worker_b)
            for (_txt, voice) in w.calls
            if voice and voice.startswith("tmp-")
        ]
        assert len(all_tmp_calls) == 1
        used_worker, tmp_voice_id = all_tmp_calls[0]
        assert tmp_voice_id in used_worker.enrolled

        # 5. Admin sync pushes cloned voices to ALL online workers
        worker_a.simulate_restart()
        worker_b.simulate_restart()
        sync_res = client.post("/api/admin/voices/sync", headers=admin_hdr)
        assert sync_res.status_code == 200
        assert sync_res.json()["workers_synced"] == 2
        assert wid in worker_a.enrolled and wid in worker_b.enrolled

        # 6. Parallel Batch job across 2 workers preserves exact item ordering
        batch = client.post(
            "/api/jobs/batch",
            headers=admin_hdr,
            json={"text": "Dòng 1\nDòng 2\nDòng 3\nDòng 4"},
        )
        assert batch.status_code == 202
        job_id = batch.json()["job"]["id"]
        job = None
        for _ in range(80):
            job = client.get(f"/api/jobs/{job_id}", headers=admin_hdr).json()["job"]
            if job["status"] in ("completed", "failed", "cancelled"):
                break
            time.sleep(0.05)
        assert job is not None and job["status"] == "completed", job
        items = job["result_meta"]["items"]
        assert [it["text"] for it in items] == ["Dòng 1", "Dòng 2", "Dòng 3", "Dòng 4"]
