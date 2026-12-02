"""Shared FastAPI dependencies, state container, and response serializers."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from fastapi import Depends, Header, HTTPException, Request

from voice_lab_studio.config import StudioSettings
from voice_lab_studio.db import StudioDB, utc_now
from voice_lab_studio.jobs import JobManager
from voice_lab_studio.security import API_KEY_PREFIX, decode_access_token, hash_api_key
from voice_lab_studio.worker_client import (
    VoiceSyncService,
    WorkerClientProtocol,
    WorkerPoolClient,
)


@dataclass
class StudioContext:
    settings: StudioSettings
    jwt_secret: str
    db: StudioDB
    worker: WorkerClientProtocol
    pool: WorkerPoolClient
    sync: VoiceSyncService
    jobs: JobManager


def get_ctx(request: Request) -> StudioContext:
    return request.app.state.studio


def get_current_user(
    ctx: StudioContext = Depends(get_ctx),
    authorization: str | None = Header(default=None),
    x_studio_source: str | None = Header(default=None),
) -> dict[str, Any]:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Chưa đăng nhập hoặc thiếu token xác thực.")
    token = authorization.removeprefix("Bearer ").strip()

    auth_source = "mcp" if (x_studio_source or "").strip().lower() == "mcp" else "web"
    api_key_id: str | None = None

    if token.startswith(API_KEY_PREFIX):
        key_row = ctx.db.query_one(
            "SELECT * FROM api_keys WHERE key_hash = ? AND revoked_at IS NULL",
            (hash_api_key(token),),
        )
        if key_row is None:
            raise HTTPException(status_code=401, detail="API Key không hợp lệ hoặc đã bị thu hồi.")
        user = ctx.db.query_one("SELECT * FROM users WHERE id = ?", (key_row["user_id"],))
        api_key_id = key_row["id"]
        auth_source = "mcp"
        with ctx.db.tx() as conn:
            conn.execute(
                "UPDATE api_keys SET last_used_at = ? WHERE id = ?",
                (utc_now(), api_key_id),
            )
    else:
        payload = decode_access_token(token, ctx.jwt_secret)
        if not payload or not payload.get("sub"):
            raise HTTPException(
                status_code=401, detail="Phiên đăng nhập đã hết hạn hoặc không hợp lệ."
            )
        user = ctx.db.query_one("SELECT * FROM users WHERE id = ?", (payload["sub"],))

    if user is None:
        raise HTTPException(status_code=401, detail="Tài khoản không còn tồn tại.")
    if user["status"] == "pending":
        raise HTTPException(status_code=403, detail="Tài khoản đang chờ quản trị viên phê duyệt.")
    if user["status"] == "disabled":
        raise HTTPException(status_code=403, detail="Tài khoản đã bị khoá.")

    user = dict(user)
    user["_source"] = auth_source
    user["_api_key_id"] = api_key_id
    return user


def require_admin(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    if user["role"] != "admin":
        raise HTTPException(
            status_code=403, detail="Chỉ quản trị viên mới có quyền thực hiện thao tác này."
        )
    return user


def serialize_user(user: dict[str, Any], cloned_count: int | None = None) -> dict[str, Any]:
    out = {
        "id": user["id"],
        "username": user["username"],
        "email": user["email"],
        "display_name": user["display_name"],
        "role": user["role"],
        "status": user["status"],
        "max_cloned_voices": int(user["max_cloned_voices"]),
        "max_chars_per_request": int(user["max_chars_per_request"]),
        "created_at": user["created_at"],
        "approved_at": user["approved_at"],
        "last_login_at": user["last_login_at"],
    }
    if cloned_count is not None:
        out["cloned_voices_count"] = cloned_count
    return out


def serialize_voice(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "worker_voice_id": row["worker_voice_id"],
        "display_name": row["display_name"],
        "description": row["description"],
        "scope": row["scope"],
        "owner_user_id": row["owner_user_id"],
        "owner_username": row.get("owner_username"),
        "has_sample": bool(row.get("audio_path")),
        "gender": row["gender"],
        "region": row["region"],
        "denoise": bool(row["denoise"]),
        "is_enabled": bool(row["is_enabled"]),
        "is_default": bool(row["is_default"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def serialize_generation(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "user_id": row["user_id"],
        "kind": row["kind"],
        "voice_id": row["voice_id"],
        "voice_name": row["voice_name_snapshot"],
        "text_preview": row["text_preview"],
        "input_text": row["input_text"],
        "params": json.loads(row["params_json"] or "{}"),
        "has_audio": bool(row.get("audio_path")),
        "has_zip": bool(row.get("zip_path")),
        "duration_seconds": float(row["duration_seconds"]),
        "elapsed_seconds": float(row["elapsed_seconds"]),
        "rtf": float(row["rtf"]),
        "char_count": int(row["char_count"]),
        "sample_rate": int(row["sample_rate"]),
        "source": row.get("source") or "web",
        "meta": json.loads(row["meta_json"] or "{}"),
        "created_at": row["created_at"],
    }


def serialize_api_key(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "user_id": row["user_id"],
        "owner_username": row.get("owner_username"),
        "owner_display_name": row.get("owner_display_name"),
        "name": row["name"],
        "key_prefix": row["key_prefix"],
        "last_used_at": row["last_used_at"],
        "revoked_at": row["revoked_at"],
        "is_active": row["revoked_at"] is None,
        "created_at": row["created_at"],
    }


def serialize_job(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "user_id": row["user_id"],
        "kind": row["kind"],
        "status": row["status"],
        "total_items": int(row["total_items"]),
        "completed_items": int(row["completed_items"]),
        "current_label": row["current_label"],
        "generation_id": row["generation_id"],
        "result_meta": json.loads(row["result_meta_json"] or "{}"),
        "error_message": row["error_message"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def resolve_usable_voice(
    ctx: StudioContext, user: dict[str, Any], voice_id: str | None
) -> dict[str, Any]:
    """Fetch a voice if it exists and is accessible by `user`."""
    if voice_id:
        row = ctx.db.query_one("SELECT * FROM voices WHERE id = ?", (voice_id,))
        if row is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy giọng nói đã chọn.")
        if row["scope"] == "preset":
            if not row["is_enabled"] and user["role"] != "admin":
                raise HTTPException(
                    status_code=403, detail="Giọng hệ thống này đang bị quản trị viên tạm tắt."
                )
            return row
        if row["scope"] == "shared":
            if not row["is_enabled"] and user["role"] != "admin":
                raise HTTPException(status_code=403, detail="Giọng dùng chung này đang bị tạm tắt.")
            return row
        if row["owner_user_id"] != user["id"] and user["role"] != "admin":
            raise HTTPException(
                status_code=403, detail="Bạn không có quyền sử dụng giọng riêng này."
            )
        return row

    default_row = ctx.db.query_one(
        """
        SELECT * FROM voices
        WHERE is_enabled = 1 AND (scope IN ('preset', 'shared') OR owner_user_id = ?)
        ORDER BY is_default DESC, CASE scope WHEN 'preset' THEN 0 WHEN 'shared' THEN 1 ELSE 2 END, display_name
        LIMIT 1
        """,
        (user["id"],),
    )
    if default_row is None:
        raise HTTPException(
            status_code=400,
            detail="Chưa có giọng nói khả dụng. Hãy kiểm tra kết nối TTS worker hoặc đồng bộ giọng.",
        )
    return default_row
