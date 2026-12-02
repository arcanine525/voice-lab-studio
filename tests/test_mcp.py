"""Tests for Voice Lab MCP Server (direct worker mode + per-user tracked Studio mode)."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import wave
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from fastapi.testclient import TestClient

from voice_lab_studio.app import create_app
from voice_lab_studio.config import StudioSettings
from voice_lab_studio.mcp_server import MCPSettings, create_http_app, create_mcp_server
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
    def __init__(self) -> None:
        self.presets = [
            {"id": "Hải Đăng", "description": "Nam · Bắc · Phong cách tự nhiên", "gender": "male"},
            {"id": "Mai Anh", "description": "Nữ · Bắc · Phong cách tin tức", "gender": "female"},
            {"id": "Thùy Dung", "description": "Nữ · Nam · Phong cách tin tức", "gender": "female"},
        ]
        self.enrolled: dict[str, Path] = {}

    def simulate_restart(self) -> None:
        self.enrolled.clear()

    def health(self) -> dict[str, Any]:
        return {
            "online": True,
            "url": "http://fake",
            "status": "ok",
            "backend": "onnx",
            "max_streams": 1,
            "active": 0,
            "waiting": 0,
            "sample_rate": 48_000,
        }

    def list_voices(self) -> list[dict[str, Any]]:
        return list(self.presets)

    def enroll_voice(self, worker_voice_id: str, audio_path: Path, *, denoise: bool = True) -> None:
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
        preset_ids = {p["id"] for p in self.presets}
        if voice and voice not in preset_ids and voice not in self.enrolled:
            raise WorkerError(f"unknown voice '{voice}'", status_code=400)
        n = max(sample_rate // 4, min(sample_rate, len(text) * (sample_rate // 40)))
        return (np.sin(np.linspace(0, 12, n)) * 0.25).astype(np.float32)


def _call_tool_sync(mcp: Any, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    async def _run() -> dict[str, Any]:
        result = await mcp.call_tool(name, args or {})
        assert not getattr(result, "is_error", False), result
        if getattr(result, "structured_content", None) is not None:
            return dict(result.structured_content)
        return json.loads(result.content[0].text)

    return asyncio.run(_run())


class _TestClientTransport(httpx.BaseTransport):
    """Bridges synchronous httpx.Client calls inside StudioMCPAdapter to a FastAPI TestClient."""

    def __init__(self, client: TestClient) -> None:
        self._client = client

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode("ascii")
        resp = self._client.request(
            request.method,
            path,
            headers=dict(request.headers),
            content=request.read(),
        )
        return httpx.Response(
            status_code=resp.status_code,
            headers=resp.headers,
            content=resp.content,
            request=request,
        )


def test_mcp_direct_worker_mode_scenes_and_srt(tmp_path: Path) -> None:
    worker = FakeWorker()
    settings = MCPSettings(
        studio_url=None,
        worker_url="http://fake",
        output_dir=tmp_path / "mcp_out",
        voices_dir=tmp_path / "local_voices",
    )
    mcp = create_mcp_server(settings=settings, worker=worker)

    tools = asyncio.run(mcp.list_tools())
    assert {
        "worker_health",
        "list_voices",
        "synthesize_speech",
        "synthesize_scenes",
        "synthesize_srt",
        "clone_voice",
    }.issubset({t.name for t in tools})

    north_female = _call_tool_sync(mcp, "list_voices", {"region": "Bắc", "gender": "female"})
    assert [v["name"] for v in north_female["voices"]] == ["Mai Anh"]

    assets_dir = tmp_path / "video" / "assets" / "voice"
    merged_wav = tmp_path / "video" / "assets" / "master-vo.wav"
    res = _call_tool_sync(
        mcp,
        "synthesize_scenes",
        {
            "voice": "Mai Anh",
            "output_dir": str(assets_dir),
            "merge_output_path": str(merged_wav),
            "gap_seconds": 0.25,
            "scenes": [
                {"id": "scene-01-hook", "text": "Giới thiệu nhanh tính năng mới."},
                {
                    "id": "scene-02-demo",
                    "text": "Mọi thao tác hoàn tất trong vài giây.",
                    "voice": "Hải Đăng",
                },
            ],
        },
    )
    assert res["scene_count"] == 2
    assert Path(res["merged_path"]) == merged_wav.resolve()
    assert Path(res["manifest_path"]).is_file()

    srt_wav = tmp_path / "video" / "assets" / "subs.wav"
    srt_res = _call_tool_sync(
        mcp,
        "synthesize_srt",
        {
            "srt_text": "1\n00:00:00,000 --> 00:00:01,000\nCâu một.\n\n2\n00:00:01,200 --> 00:00:02,000\nCâu hai.\n",
            "voice": "Thùy Dung",
            "output_path": str(srt_wav),
        },
    )
    assert srt_res["cues_count"] == 2
    assert srt_wav.is_file()


def test_mcp_studio_per_user_auth_isolation_quota_and_usage_tracking(tmp_path: Path) -> None:
    worker = FakeWorker()
    studio_cfg = StudioSettings(
        worker_url="http://fake-worker",
        data_dir=tmp_path / "studio_data",
        jwt_secret="mcp-tracking-test-secret",
        admin_username="admin",
        admin_email="admin@example.com",
        admin_password="secret-password",
        default_max_voices=2,
        default_max_chars=120,
        web_dist_dir=tmp_path / "no-dist",
    )
    studio_app = create_app(settings=studio_cfg, worker=worker)

    with TestClient(studio_app) as studio_client:
        admin_token = studio_client.post(
            "/api/auth/login", json={"identifier": "admin", "password": "secret-password"}
        ).json()["access_token"]
        admin_hdr = {"Authorization": f"Bearer {admin_token}"}

        # Create two members: alice and bob
        for uname in ("alice", "bob"):
            r = studio_client.post(
                "/api/admin/users",
                headers=admin_hdr,
                json={
                    "username": uname,
                    "email": f"{uname}@example.com",
                    "display_name": uname.title(),
                    "password": "password123",
                    "role": "member",
                    "max_cloned_voices": 2,
                    "max_chars_per_request": 120,
                },
            )
            assert r.status_code == 201

        alice_jwt = studio_client.post(
            "/api/auth/login", json={"identifier": "alice", "password": "password123"}
        ).json()["access_token"]
        bob_jwt = studio_client.post(
            "/api/auth/login", json={"identifier": "bob", "password": "password123"}
        ).json()["access_token"]

        # Each user creates their own personal API key (vlk_...)
        alice_key_res = studio_client.post(
            "/api/keys",
            headers={"Authorization": f"Bearer {alice_jwt}"},
            json={"name": "Alice HyperFrames"},
        )
        assert alice_key_res.status_code == 201
        alice_raw_key = alice_key_res.json()["raw_key"]
        alice_key_id = alice_key_res.json()["api_key"]["id"]
        assert alice_raw_key.startswith("vlk_")

        bob_key_res = studio_client.post(
            "/api/keys",
            headers={"Authorization": f"Bearer {bob_jwt}"},
            json={"name": "Bob Antigravity"},
        )
        assert bob_key_res.status_code == 201
        bob_raw_key = bob_key_res.json()["raw_key"]

        # Build Streamable HTTP MCP app wired to Studio Backend via TestClient transport
        mcp_cfg = MCPSettings(
            studio_url="http://studio-test",
            auth_required=True,
            output_dir=tmp_path / "mcp_out",
        )
        mcp_http = create_http_app(
            settings=mcp_cfg,
            studio_http_transport=_TestClientTransport(studio_client),
        )

        ref_clip = tmp_path / "alice_ref.wav"
        ref_clip.write_bytes(_make_wav_bytes())

        async def _exercise() -> None:
            async with mcp_http.router.lifespan_context(mcp_http):
                transport = httpx.ASGITransport(app=mcp_http)
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://mcp-test"
                ) as client:
                    # /health stays open for Docker healthcheck
                    h = await client.get("/health")
                    assert h.status_code == 200
                    assert h.json()["auth_required"] is True

                    base_headers = {
                        "Accept": "application/json, text/event-stream",
                        "Content-Type": "application/json",
                    }

                    # 1. Missing API key -> HTTP 401
                    unauth = await client.post(
                        "/mcp",
                        headers=base_headers,
                        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                    )
                    assert unauth.status_code == 401

                    # 2. Invalid API key -> HTTP 401
                    bad_auth = await client.post(
                        "/mcp",
                        headers={**base_headers, "Authorization": "Bearer vlk_invalid"},
                        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                    )
                    assert bad_auth.status_code == 401

                    # 3. Alice clones a private voice via MCP using Authorization: Bearer
                    clone_resp = await client.post(
                        "/mcp",
                        headers={**base_headers, "Authorization": f"Bearer {alice_raw_key}"},
                        json={
                            "jsonrpc": "2.0",
                            "id": 3,
                            "method": "tools/call",
                            "params": {
                                "name": "clone_voice",
                                "arguments": {
                                    "name": "Giọng Riêng Alice",
                                    "ref_audio_path": str(ref_clip),
                                },
                            },
                        },
                    )
                    assert clone_resp.status_code == 200, clone_resp.text
                    clone_data = clone_resp.json()["result"]["structuredContent"]
                    assert clone_data["name"] == "Giọng Riêng Alice"
                    assert clone_data["scope"] == "private"

                    # 4. Alice synthesizes via ?api_key= query param (Antigravity URL-only mode)
                    out_alice = tmp_path / "alice-scene.wav"
                    synth_alice = await client.post(
                        f"/mcp?api_key={alice_raw_key}",
                        headers=base_headers,
                        json={
                            "jsonrpc": "2.0",
                            "id": 4,
                            "method": "tools/call",
                            "params": {
                                "name": "synthesize_speech",
                                "arguments": {
                                    "text": "Xin chào từ agent của Alice!",
                                    "voice": "Giọng Riêng Alice",
                                    "output_path": str(out_alice),
                                    "include_base64": True,
                                },
                            },
                        },
                    )
                    assert synth_alice.status_code == 200, synth_alice.text
                    alice_res = synth_alice.json()["result"]["structuredContent"]
                    assert out_alice.is_file()
                    assert alice_res["generation_id"].startswith("gen_")
                    assert base64.b64decode(alice_res["audio_base64"])[:4] == b"RIFF"

                    # 5. Bob calls list_voices -> MUST NOT see Alice's private voice!
                    bob_voices = await client.post(
                        f"/mcp?api_key={bob_raw_key}",
                        headers=base_headers,
                        json={
                            "jsonrpc": "2.0",
                            "id": 5,
                            "method": "tools/call",
                            "params": {"name": "list_voices", "arguments": {}},
                        },
                    )
                    assert bob_voices.status_code == 200
                    bob_names = {
                        v["name"]
                        for v in bob_voices.json()["result"]["structuredContent"]["voices"]
                    }
                    assert "Giọng Riêng Alice" not in bob_names
                    assert "Mai Anh" in bob_names

                    # 6. Bob synthesizes SRT via MCP -> tracked under Bob
                    out_bob = tmp_path / "bob-srt.wav"
                    bob_srt = await client.post(
                        f"/mcp?api_key={bob_raw_key}",
                        headers=base_headers,
                        json={
                            "jsonrpc": "2.0",
                            "id": 6,
                            "method": "tools/call",
                            "params": {
                                "name": "synthesize_srt",
                                "arguments": {
                                    "srt_text": "1\n00:00:00,000 --> 00:00:01,500\nPhụ đề của Bob.\n",
                                    "voice": "Mai Anh",
                                    "output_path": str(out_bob),
                                },
                            },
                        },
                    )
                    assert bob_srt.status_code == 200, bob_srt.text
                    assert out_bob.is_file()

                    # 7. Admin revokes Alice's API key -> next MCP call rejected with 401
                    rev = studio_client.delete(
                        f"/api/admin/api-keys/{alice_key_id}", headers=admin_hdr
                    )
                    assert rev.status_code == 200
                    revoked_call = await client.post(
                        f"/mcp?api_key={alice_raw_key}",
                        headers=base_headers,
                        json={"jsonrpc": "2.0", "id": 7, "method": "tools/list", "params": {}},
                    )
                    assert revoked_call.status_code == 401

        asyncio.run(_exercise())

        # 8. Verify per-user History (source='mcp'), Admin Overview usage table, and Audit Logs
        alice_hist = studio_client.get(
            "/api/history?source=mcp", headers={"Authorization": f"Bearer {alice_jwt}"}
        ).json()
        assert alice_hist["total"] == 1
        assert alice_hist["items"][0]["source"] == "mcp"

        overview = studio_client.get("/api/admin/overview", headers=admin_hdr).json()
        assert overview["generations_7d"]["mcp_count"] == 2
        by_user = {u["username"]: u for u in overview["usage_by_user_7d"]}
        assert by_user["alice"]["mcp_count"] == 1
        assert by_user["bob"]["mcp_count"] == 1

        logs = studio_client.get("/api/admin/audit-logs?action=mcp.", headers=admin_hdr).json()
        log_actions = {(item["username"], item["action"]) for item in logs["items"]}
        assert ("alice", "mcp.clone") in log_actions
        assert ("alice", "mcp.synthesize") in log_actions
        assert ("bob", "mcp.srt") in log_actions
