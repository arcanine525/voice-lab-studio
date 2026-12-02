"""Personal API Key management routes for MCP & programmatic access."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from voice_lab_studio.db import new_id, utc_now
from voice_lab_studio.deps import StudioContext, get_ctx, get_current_user, serialize_api_key
from voice_lab_studio.security import generate_api_key

router = APIRouter(prefix="/api/keys", tags=["api-keys"])

MAX_ACTIVE_KEYS_PER_USER = 20


class CreateApiKeyBody(BaseModel):
    name: str = Field(min_length=1, max_length=64)


@router.get("")
def list_my_keys(
    user: dict[str, Any] = Depends(get_current_user),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    rows = ctx.db.query_all(
        """
        SELECT k.*, u.username AS owner_username, u.display_name AS owner_display_name
        FROM api_keys k
        JOIN users u ON u.id = k.user_id
        WHERE k.user_id = ?
        ORDER BY CASE WHEN k.revoked_at IS NULL THEN 0 ELSE 1 END, k.created_at DESC
        """,
        (user["id"],),
    )
    return {"keys": [serialize_api_key(r) for r in rows]}


@router.post("", status_code=201)
def create_my_key(
    body: CreateApiKeyBody,
    user: dict[str, Any] = Depends(get_current_user),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Vui lòng nhập tên gợi nhớ cho API Key.")

    active_row = ctx.db.query_one(
        "SELECT COUNT(*) AS cnt FROM api_keys WHERE user_id = ? AND revoked_at IS NULL",
        (user["id"],),
    )
    if active_row and int(active_row["cnt"]) >= MAX_ACTIVE_KEYS_PER_USER:
        raise HTTPException(
            status_code=400,
            detail=f"Mỗi tài khoản chỉ có thể giữ tối đa {MAX_ACTIVE_KEYS_PER_USER} API Key đang hoạt động.",
        )

    raw_key, key_prefix, key_hash = generate_api_key()
    key_id = new_id("key")
    now = utc_now()
    with ctx.db.tx() as conn:
        conn.execute(
            """
            INSERT INTO api_keys (id, user_id, name, key_prefix, key_hash, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (key_id, user["id"], name, key_prefix, key_hash, now),
        )
        created = dict(
            conn.execute(
                """
                SELECT k.*, u.username AS owner_username, u.display_name AS owner_display_name
                FROM api_keys k JOIN users u ON u.id = k.user_id
                WHERE k.id = ?
                """,
                (key_id,),
            ).fetchone()
        )

    ctx.db.log_audit(
        user=user,
        action="key.create",
        target_type="api_key",
        target_id=key_id,
        summary=f"Tạo API Key '{name}' ({key_prefix}...)",
    )
    return {
        "api_key": serialize_api_key(created),
        "raw_key": raw_key,
    }


@router.delete("/{key_id}")
def revoke_my_key(
    key_id: str,
    user: dict[str, Any] = Depends(get_current_user),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    row = ctx.db.query_one("SELECT * FROM api_keys WHERE id = ?", (key_id,))
    if row is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy API Key.")
    if row["user_id"] != user["id"] and user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Bạn không có quyền thu hồi API Key này.")
    if row["revoked_at"] is None:
        with ctx.db.tx() as conn:
            conn.execute(
                "UPDATE api_keys SET revoked_at = ? WHERE id = ?",
                (utc_now(), key_id),
            )
        ctx.db.log_audit(
            user=user,
            action="key.revoke",
            target_type="api_key",
            target_id=key_id,
            summary=f"Thu hồi API Key '{row['name']}' ({row['key_prefix']}...)",
        )
    return {"ok": True}
