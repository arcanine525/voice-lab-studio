"""Admin routes: overview, user management, voice governance, audit logs."""

from __future__ import annotations

import contextlib
import json
import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from voice_lab_studio.db import new_id, utc_now
from voice_lab_studio.deps import (
    StudioContext,
    get_ctx,
    require_admin,
    serialize_api_key,
    serialize_user,
    serialize_voice,
)
from voice_lab_studio.security import hash_password
from voice_lab_studio.worker_client import WorkerError, normalize_worker_url

router = APIRouter(prefix="/api/admin", tags=["admin"])

_USERNAME_RE = re.compile(r"^[a-zA-Z0-9._-]{3,32}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class AdminCreateUserBody(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    email: str = Field(min_length=5, max_length=120)
    display_name: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=6, max_length=128)
    role: str = Field(default="member")
    max_cloned_voices: int = Field(default=5, ge=0, le=500)
    max_chars_per_request: int = Field(default=5000, ge=100, le=50_000)


class AdminUpdateUserBody(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=80)
    role: str | None = None
    status: str | None = None
    max_cloned_voices: int | None = Field(default=None, ge=0, le=500)
    max_chars_per_request: int | None = Field(default=None, ge=100, le=50_000)


class AdminResetPasswordBody(BaseModel):
    new_password: str = Field(min_length=6, max_length=128)


class AdminUpdateVoiceBody(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=200)
    scope: str | None = None  # shared | private (for cloned voices only)
    is_enabled: bool | None = None
    is_default: bool | None = None


class AdminCreateWorkerBody(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    base_url: str = Field(min_length=7, max_length=300)
    api_key: str = Field(default="", max_length=256)
    is_enabled: bool = True


class AdminUpdateWorkerBody(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    base_url: str | None = Field(default=None, min_length=7, max_length=300)
    api_key: str | None = Field(default=None, max_length=256)
    clear_api_key: bool = False
    is_enabled: bool | None = None


class AdminTestWorkerBody(BaseModel):
    base_url: str | None = Field(default=None, max_length=300)
    api_key: str | None = Field(default=None, max_length=256)
    worker_id: str | None = None


@router.get("/overview")
def admin_overview(
    _admin: dict[str, Any] = Depends(require_admin),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    since_7d = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat(timespec="seconds")
    users_stats = (
        ctx.db.query_one(
            """
        SELECT
            COUNT(*) AS total,
            SUM(CASE WHEN status = 'active' THEN 1 ELSE 0 END) AS active,
            SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END) AS pending,
            SUM(CASE WHEN status = 'disabled' THEN 1 ELSE 0 END) AS disabled
        FROM users
        """
        )
        or {}
    )
    voices_stats = (
        ctx.db.query_one(
            """
        SELECT
            COUNT(*) AS total,
            SUM(CASE WHEN scope = 'preset' THEN 1 ELSE 0 END) AS preset,
            SUM(CASE WHEN scope = 'preset' AND is_enabled = 1 THEN 1 ELSE 0 END) AS preset_enabled,
            SUM(CASE WHEN scope = 'shared' THEN 1 ELSE 0 END) AS shared,
            SUM(CASE WHEN scope = 'private' THEN 1 ELSE 0 END) AS private
        FROM voices
        """
        )
        or {}
    )
    gen_7d = (
        ctx.db.query_one(
            """
        SELECT
            COUNT(*) AS count,
            COALESCE(SUM(duration_seconds), 0) AS audio_seconds,
            COALESCE(SUM(char_count), 0) AS total_chars,
            SUM(CASE WHEN source = 'mcp' THEN 1 ELSE 0 END) AS mcp_count,
            SUM(CASE WHEN source != 'mcp' THEN 1 ELSE 0 END) AS web_count
        FROM generations
        WHERE created_at >= ?
        """,
            (since_7d,),
        )
        or {}
    )
    gen_all = (
        ctx.db.query_one(
            "SELECT COUNT(*) AS count, COALESCE(SUM(duration_seconds), 0) AS audio_seconds FROM generations"
        )
        or {}
    )
    usage_by_user = ctx.db.query_all(
        """
        SELECT
            u.id AS user_id,
            u.username,
            u.display_name,
            COUNT(g.id) AS total_count,
            SUM(CASE WHEN g.source = 'mcp' THEN 1 ELSE 0 END) AS mcp_count,
            SUM(CASE WHEN g.source != 'mcp' THEN 1 ELSE 0 END) AS web_count,
            COALESCE(SUM(g.char_count), 0) AS total_chars,
            COALESCE(SUM(g.duration_seconds), 0) AS audio_seconds
        FROM generations g
        JOIN users u ON u.id = g.user_id
        WHERE g.created_at >= ?
        GROUP BY u.id
        ORDER BY total_count DESC, total_chars DESC
        LIMIT 20
        """,
        (since_7d,),
    )

    return {
        "worker": ctx.worker.health(),
        "users": {k: int(v or 0) for k, v in users_stats.items()},
        "voices": {k: int(v or 0) for k, v in voices_stats.items()},
        "generations_7d": {
            "count": int(gen_7d.get("count") or 0),
            "web_count": int(gen_7d.get("web_count") or 0),
            "mcp_count": int(gen_7d.get("mcp_count") or 0),
            "audio_seconds": round(float(gen_7d.get("audio_seconds") or 0), 1),
            "total_chars": int(gen_7d.get("total_chars") or 0),
        },
        "generations_total": {
            "count": int(gen_all.get("count") or 0),
            "audio_seconds": round(float(gen_all.get("audio_seconds") or 0), 1),
        },
        "usage_by_user_7d": [
            {
                "user_id": r["user_id"],
                "username": r["username"],
                "display_name": r["display_name"],
                "total_count": int(r["total_count"] or 0),
                "web_count": int(r["web_count"] or 0),
                "mcp_count": int(r["mcp_count"] or 0),
                "total_chars": int(r["total_chars"] or 0),
                "audio_seconds": round(float(r["audio_seconds"] or 0), 1),
            }
            for r in usage_by_user
        ],
    }


@router.get("/users")
def admin_list_users(
    status: str | None = None,
    q: str | None = None,
    _admin: dict[str, Any] = Depends(require_admin),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    clauses: list[str] = ["1=1"]
    params: list[Any] = []
    if status and status in ("pending", "active", "disabled"):
        clauses.append("u.status = ?")
        params.append(status)
    if q and q.strip():
        like = f"%{q.strip()}%"
        clauses.append("(u.username LIKE ? OR u.email LIKE ? OR u.display_name LIKE ?)")
        params.extend([like, like, like])
    where = " AND ".join(clauses)
    rows = ctx.db.query_all(
        f"""
        SELECT u.*,
               (SELECT COUNT(*) FROM voices v WHERE v.owner_user_id = u.id AND v.scope != 'preset') AS cloned_cnt,
               (SELECT COUNT(*) FROM generations g WHERE g.user_id = u.id) AS gen_cnt,
               (SELECT COUNT(*) FROM generations g WHERE g.user_id = u.id AND g.source = 'mcp') AS mcp_gen_cnt,
               (SELECT COUNT(*) FROM api_keys k WHERE k.user_id = u.id AND k.revoked_at IS NULL) AS active_keys_cnt
        FROM users u
        WHERE {where}
        ORDER BY
            CASE u.status WHEN 'pending' THEN 0 WHEN 'active' THEN 1 ELSE 2 END,
            u.created_at DESC
        """,  # noqa: S608
        tuple(params),
    )
    users = []
    for r in rows:
        item = serialize_user(r, cloned_count=int(r["cloned_cnt"] or 0))
        item["generations_count"] = int(r["gen_cnt"] or 0)
        item["mcp_generations_count"] = int(r["mcp_gen_cnt"] or 0)
        item["active_api_keys_count"] = int(r["active_keys_cnt"] or 0)
        users.append(item)
    return {"users": users}


@router.post("/users", status_code=201)
def admin_create_user(
    body: AdminCreateUserBody,
    admin: dict[str, Any] = Depends(require_admin),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    username = body.username.strip()
    email = body.email.strip().lower()
    display_name = body.display_name.strip()
    if not _USERNAME_RE.fullmatch(username):
        raise HTTPException(status_code=400, detail="Tên đăng nhập không hợp lệ (3–32 ký tự).")
    if not _EMAIL_RE.fullmatch(email):
        raise HTTPException(status_code=400, detail="Email không hợp lệ.")
    if body.role not in ("admin", "member"):
        raise HTTPException(status_code=400, detail="Vai trò chỉ nhận 'admin' hoặc 'member'.")

    existing = ctx.db.query_one(
        "SELECT id FROM users WHERE username = ? OR email = ?",
        (username, email),
    )
    if existing is not None:
        raise HTTPException(status_code=409, detail="Tên đăng nhập hoặc email đã tồn tại.")

    uid = new_id("usr")
    now = utc_now()
    with ctx.db.tx() as conn:
        conn.execute(
            """
            INSERT INTO users (
                id, username, email, display_name, password_hash,
                role, status, max_cloned_voices, max_chars_per_request,
                created_at, approved_at, approved_by
            ) VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?)
            """,
            (
                uid,
                username,
                email,
                display_name,
                hash_password(body.password),
                body.role,
                body.max_cloned_voices,
                body.max_chars_per_request,
                now,
                now,
                admin["id"],
            ),
        )
        created = dict(conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone())

    ctx.db.log_audit(
        user=admin,
        action="admin.user_create",
        target_type="user",
        target_id=uid,
        summary=f"Admin tạo tài khoản {username} ({body.role})",
    )
    return {"user": serialize_user(created, cloned_count=0)}


@router.post("/users/{user_id}/approve")
def admin_approve_user(
    user_id: str,
    admin: dict[str, Any] = Depends(require_admin),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    target = ctx.db.query_one("SELECT * FROM users WHERE id = ?", (user_id,))
    if target is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản.")
    now = utc_now()
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE users SET status = 'active', approved_at = ?, approved_by = ? WHERE id = ?",
            (now, admin["id"], user_id),
        )
        updated = dict(conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone())
    ctx.db.log_audit(
        user=admin,
        action="admin.user_approve",
        target_type="user",
        target_id=user_id,
        summary=f"Admin phê duyệt tài khoản {updated['username']}",
    )
    cloned = ctx.db.count_user_private_voices(user_id)
    return {"user": serialize_user(updated, cloned_count=cloned)}


@router.patch("/users/{user_id}")
def admin_update_user(
    user_id: str,
    body: AdminUpdateUserBody,
    admin: dict[str, Any] = Depends(require_admin),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    target = ctx.db.query_one("SELECT * FROM users WHERE id = ?", (user_id,))
    if target is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản.")

    if body.role is not None and body.role not in ("admin", "member"):
        raise HTTPException(status_code=400, detail="Vai trò chỉ nhận 'admin' hoặc 'member'.")
    if body.status is not None and body.status not in ("pending", "active", "disabled"):
        raise HTTPException(status_code=400, detail="Trạng thái không hợp lệ.")

    if user_id == admin["id"]:
        if body.role == "member":
            raise HTTPException(
                status_code=400, detail="Không thể tự hạ quyền tài khoản của chính mình."
            )
        if body.status and body.status != "active":
            raise HTTPException(
                status_code=400, detail="Không thể tự khoá tài khoản của chính mình."
            )

    new_role = body.role or target["role"]
    new_status = body.status or target["status"]
    if (
        target["role"] == "admin"
        and target["status"] == "active"
        and (new_role != "admin" or new_status != "active")
    ):
        other_admins = ctx.db.query_one(
            "SELECT COUNT(*) AS cnt FROM users WHERE role = 'admin' AND status = 'active' AND id != ?",
            (user_id,),
        )
        if not other_admins or int(other_admins["cnt"]) == 0:
            raise HTTPException(
                status_code=400,
                detail="Hệ thống cần ít nhất một quản trị viên đang hoạt động.",
            )

    approved_at = target["approved_at"]
    approved_by = target["approved_by"]
    if target["status"] == "pending" and new_status == "active":
        approved_at = utc_now()
        approved_by = admin["id"]

    with ctx.db.tx() as conn:
        conn.execute(
            """
            UPDATE users
            SET display_name = ?, role = ?, status = ?,
                max_cloned_voices = ?, max_chars_per_request = ?,
                approved_at = ?, approved_by = ?
            WHERE id = ?
            """,
            (
                body.display_name.strip() if body.display_name else target["display_name"],
                new_role,
                new_status,
                body.max_cloned_voices
                if body.max_cloned_voices is not None
                else target["max_cloned_voices"],
                body.max_chars_per_request
                if body.max_chars_per_request is not None
                else target["max_chars_per_request"],
                approved_at,
                approved_by,
                user_id,
            ),
        )
        updated = dict(conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone())

    ctx.db.log_audit(
        user=admin,
        action="admin.user_update",
        target_type="user",
        target_id=user_id,
        summary=f"Cập nhật tài khoản {updated['username']} (role={updated['role']}, status={updated['status']})",
        meta={
            "max_cloned_voices": updated["max_cloned_voices"],
            "max_chars_per_request": updated["max_chars_per_request"],
        },
    )
    cloned = ctx.db.count_user_private_voices(user_id)
    return {"user": serialize_user(updated, cloned_count=cloned)}


@router.post("/users/{user_id}/reset-password")
def admin_reset_password(
    user_id: str,
    body: AdminResetPasswordBody,
    admin: dict[str, Any] = Depends(require_admin),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    target = ctx.db.query_one("SELECT * FROM users WHERE id = ?", (user_id,))
    if target is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản.")
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (hash_password(body.new_password), user_id),
        )
    ctx.db.log_audit(
        user=admin,
        action="admin.user_reset_password",
        target_type="user",
        target_id=user_id,
        summary=f"Đặt lại mật khẩu cho {target['username']}",
    )
    return {"ok": True}


@router.delete("/users/{user_id}")
def admin_delete_user(
    user_id: str,
    admin: dict[str, Any] = Depends(require_admin),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    if user_id == admin["id"]:
        raise HTTPException(status_code=400, detail="Không thể tự xoá tài khoản của chính mình.")
    target = ctx.db.query_one("SELECT * FROM users WHERE id = ?", (user_id,))
    if target is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản.")

    if target["role"] == "admin" and target["status"] == "active":
        other_admins = ctx.db.query_one(
            "SELECT COUNT(*) AS cnt FROM users WHERE role = 'admin' AND status = 'active' AND id != ?",
            (user_id,),
        )
        if not other_admins or int(other_admins["cnt"]) == 0:
            raise HTTPException(status_code=400, detail="Không thể xoá quản trị viên cuối cùng.")

    # Clean up user's private voices and outputs on disk
    private_voices = ctx.db.query_all(
        "SELECT id, audio_path FROM voices WHERE owner_user_id = ? AND scope = 'private'",
        (user_id,),
    )
    for v in private_voices:
        if v.get("audio_path"):
            Path(v["audio_path"]).unlink(missing_ok=True)
    shutil.rmtree(ctx.settings.outputs_dir / user_id, ignore_errors=True)

    with ctx.db.tx() as conn:
        conn.execute(
            "DELETE FROM voices WHERE owner_user_id = ? AND scope = 'private'",
            (user_id,),
        )
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))

    ctx.db.log_audit(
        user=admin,
        action="admin.user_delete",
        target_type="user",
        target_id=user_id,
        summary=f"Xoá tài khoản {target['username']}",
    )
    return {"ok": True}


@router.get("/voices")
def admin_list_voices(
    scope: str | None = None,
    _admin: dict[str, Any] = Depends(require_admin),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    clauses = ["1=1"]
    params: list[Any] = []
    if scope and scope in ("preset", "shared", "private"):
        clauses.append("v.scope = ?")
        params.append(scope)
    where = " AND ".join(clauses)
    rows = ctx.db.query_all(
        f"""
        SELECT v.*, u.username AS owner_username
        FROM voices v
        LEFT JOIN users u ON u.id = v.owner_user_id
        WHERE {where}
        ORDER BY
            CASE v.scope WHEN 'shared' THEN 0 WHEN 'private' THEN 1 ELSE 2 END,
            v.is_default DESC,
            v.display_name COLLATE NOCASE ASC
        """,  # noqa: S608
        tuple(params),
    )
    return {"voices": [serialize_voice(r) for r in rows]}


@router.post("/voices/sync")
def admin_sync_voices(
    admin: dict[str, Any] = Depends(require_admin),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        presets_synced = ctx.sync.sync_presets()
    except WorkerError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    cloned_ok, workers_synced, cloned_errors = ctx.sync.sync_all_cloned_detailed()
    ctx.db.log_audit(
        user=admin,
        action="admin.voices_sync",
        target_type="worker",
        summary=f"Đồng bộ {workers_synced} worker: {presets_synced} preset, {cloned_ok} lượt re-enroll giọng clone",
        meta={
            "presets": presets_synced,
            "cloned_ok": cloned_ok,
            "workers_synced": workers_synced,
            "errors": cloned_errors,
        },
    )
    return {
        "presets_synced": presets_synced,
        "cloned_synced": cloned_ok,
        "workers_synced": workers_synced,
        "errors": cloned_errors,
    }


@router.patch("/voices/{voice_id}")
def admin_update_voice(
    voice_id: str,
    body: AdminUpdateVoiceBody,
    admin: dict[str, Any] = Depends(require_admin),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    row = ctx.db.query_one("SELECT * FROM voices WHERE id = ?", (voice_id,))
    if row is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy giọng nói.")

    new_scope = row["scope"]
    if body.scope is not None:
        if row["scope"] == "preset":
            raise HTTPException(
                status_code=400, detail="Không thể đổi phạm vi của giọng hệ thống (preset)."
            )
        if body.scope not in ("shared", "private"):
            raise HTTPException(
                status_code=400, detail="Phạm vi giọng clone chỉ nhận 'shared' hoặc 'private'."
            )
        new_scope = body.scope

    new_name = body.display_name.strip() if body.display_name is not None else row["display_name"]
    new_desc = body.description.strip() if body.description is not None else row["description"]
    new_enabled = (
        (1 if body.is_enabled else 0) if body.is_enabled is not None else row["is_enabled"]
    )
    new_default = (
        (1 if body.is_default else 0) if body.is_default is not None else row["is_default"]
    )
    if new_default and not new_enabled:
        raise HTTPException(status_code=400, detail="Không thể đặt giọng đang bị tắt làm mặc định.")

    now = utc_now()
    with ctx.db.tx() as conn:
        if new_default:
            conn.execute("UPDATE voices SET is_default = 0 WHERE id != ?", (voice_id,))
        conn.execute(
            """
            UPDATE voices
            SET display_name = ?, description = ?, scope = ?,
                is_enabled = ?, is_default = ?, updated_at = ?
            WHERE id = ?
            """,
            (new_name, new_desc, new_scope, new_enabled, new_default, now, voice_id),
        )
        updated = dict(
            conn.execute(
                """
                SELECT v.*, u.username AS owner_username
                FROM voices v LEFT JOIN users u ON u.id = v.owner_user_id
                WHERE v.id = ?
                """,
                (voice_id,),
            ).fetchone()
        )

    ctx.db.log_audit(
        user=admin,
        action="admin.voice_update",
        target_type="voice",
        target_id=voice_id,
        summary=f"Cập nhật giọng '{updated['display_name']}' (scope={updated['scope']}, enabled={bool(updated['is_enabled'])})",
    )
    return {"voice": serialize_voice(updated)}


@router.delete("/voices/{voice_id}")
def admin_delete_voice(
    voice_id: str,
    admin: dict[str, Any] = Depends(require_admin),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    row = ctx.db.query_one("SELECT * FROM voices WHERE id = ?", (voice_id,))
    if row is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy giọng nói.")
    if row["scope"] == "preset":
        raise HTTPException(
            status_code=400, detail="Không thể xoá giọng preset (hãy tắt thay vì xoá)."
        )
    if row.get("audio_path"):
        Path(row["audio_path"]).unlink(missing_ok=True)
    with ctx.db.tx() as conn:
        conn.execute("DELETE FROM voices WHERE id = ?", (voice_id,))
    ctx.db.log_audit(
        user=admin,
        action="admin.voice_delete",
        target_type="voice",
        target_id=voice_id,
        summary=f"Admin xoá giọng '{row['display_name']}' ({row['scope']})",
    )
    return {"ok": True}


@router.get("/audit-logs")
def admin_audit_logs(
    action: str | None = None,
    username: str | None = None,
    limit: int = 100,
    offset: int = 0,
    _admin: dict[str, Any] = Depends(require_admin),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    limit = max(1, min(limit, 200))
    offset = max(0, offset)
    clauses = ["1=1"]
    params: list[Any] = []
    if action and action.strip():
        clauses.append("action LIKE ?")
        params.append(f"{action.strip()}%")
    if username and username.strip():
        clauses.append("username_snapshot LIKE ?")
        params.append(f"%{username.strip()}%")
    where = " AND ".join(clauses)
    total_row = ctx.db.query_one(
        f"SELECT COUNT(*) AS cnt FROM audit_logs WHERE {where}",  # noqa: S608
        tuple(params),
    )
    rows = ctx.db.query_all(
        f"SELECT * FROM audit_logs WHERE {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",  # noqa: S608
        tuple([*params, limit, offset]),
    )
    items = [
        {
            "id": r["id"],
            "user_id": r["user_id"],
            "username": r["username_snapshot"],
            "action": r["action"],
            "target_type": r["target_type"],
            "target_id": r["target_id"],
            "summary": r["summary"],
            "meta": json.loads(r["meta_json"] or "{}"),
            "created_at": r["created_at"],
        }
        for r in rows
    ]
    return {"total": int(total_row["cnt"]) if total_row else 0, "items": items}


@router.get("/api-keys")
def admin_list_api_keys(
    _admin: dict[str, Any] = Depends(require_admin),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    rows = ctx.db.query_all(
        """
        SELECT k.*, u.username AS owner_username, u.display_name AS owner_display_name
        FROM api_keys k
        JOIN users u ON u.id = k.user_id
        ORDER BY CASE WHEN k.revoked_at IS NULL THEN 0 ELSE 1 END, k.created_at DESC
        """
    )
    return {"keys": [serialize_api_key(r) for r in rows]}


@router.delete("/api-keys/{key_id}")
def admin_revoke_api_key(
    key_id: str,
    admin: dict[str, Any] = Depends(require_admin),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    row = ctx.db.query_one(
        """
        SELECT k.*, u.username AS owner_username
        FROM api_keys k JOIN users u ON u.id = k.user_id
        WHERE k.id = ?
        """,
        (key_id,),
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy API Key.")
    if row["revoked_at"] is None:
        with ctx.db.tx() as conn:
            conn.execute(
                "UPDATE api_keys SET revoked_at = ? WHERE id = ?",
                (utc_now(), key_id),
            )
        ctx.db.log_audit(
            user=admin,
            action="admin.key_revoke",
            target_type="api_key",
            target_id=key_id,
            summary=f"Admin thu hồi API Key '{row['name']}' của @{row['owner_username']}",
        )
    return {"ok": True}


# ---------------------------------------------------------------------------
# Dynamic TTS Worker Pool Management (Basic settings: name, base_url, api_key, enabled)
# ---------------------------------------------------------------------------


@router.get("/workers")
def admin_list_workers(
    _admin: dict[str, Any] = Depends(require_admin),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    return {"workers": ctx.pool.list_nodes_with_health()}


@router.post("/workers/test")
def admin_test_worker(
    body: AdminTestWorkerBody,
    _admin: dict[str, Any] = Depends(require_admin),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    raw_url = (body.base_url or "").strip()
    api_key: str | None = body.api_key
    if body.worker_id:
        existing = ctx.db.get_worker(body.worker_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy TTS worker.")
        if not raw_url:
            raw_url = str(existing["base_url"])
        if api_key is None or api_key == "":
            api_key = str(existing.get("api_key") or "") or None
    try:
        clean_url = normalize_worker_url(raw_url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ctx.pool.probe_url(clean_url, api_key=api_key)


@router.post("/workers", status_code=201)
def admin_create_worker(
    body: AdminCreateWorkerBody,
    admin: dict[str, Any] = Depends(require_admin),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Tên hiển thị của worker không được để trống.")
    try:
        clean_url = normalize_worker_url(body.base_url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    dup = ctx.db.query_one("SELECT id FROM tts_workers WHERE base_url = ?", (clean_url,))
    if dup is not None:
        raise HTTPException(status_code=409, detail="URL worker này đã tồn tại trong danh sách.")

    wid = new_id("wrk")
    now = utc_now()
    clean_key = body.api_key.strip()
    with ctx.db.tx() as conn:
        conn.execute(
            """
            INSERT INTO tts_workers (
                id, name, base_url, api_key, is_enabled, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (wid, name, clean_url, clean_key, 1 if body.is_enabled else 0, now, now),
        )

    # If the catalog still has no presets, try syncing automatically from the new worker.
    preset_cnt = ctx.db.query_one("SELECT COUNT(*) AS cnt FROM voices WHERE scope = 'preset'")
    if body.is_enabled and preset_cnt and int(preset_cnt["cnt"]) == 0:
        with contextlib.suppress(WorkerError):
            ctx.sync.sync_presets()

    ctx.db.log_audit(
        user=admin,
        action="admin.worker_create",
        target_type="worker",
        target_id=wid,
        summary=f"Thêm TTS worker '{name}' ({clean_url})",
        meta={"base_url": clean_url, "has_api_key": bool(clean_key), "is_enabled": body.is_enabled},
    )
    items = ctx.pool.list_nodes_with_health()
    created = next((w for w in items if w["id"] == wid), None)
    return {"worker": created}


@router.patch("/workers/{worker_id}")
def admin_update_worker(
    worker_id: str,
    body: AdminUpdateWorkerBody,
    admin: dict[str, Any] = Depends(require_admin),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    existing = ctx.db.get_worker(worker_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy TTS worker.")

    new_name = body.name.strip() if body.name is not None else str(existing["name"])
    if not new_name:
        raise HTTPException(status_code=400, detail="Tên hiển thị của worker không được để trống.")

    if body.base_url is not None:
        try:
            new_url = normalize_worker_url(body.base_url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        dup = ctx.db.query_one(
            "SELECT id FROM tts_workers WHERE base_url = ? AND id != ?",
            (new_url, worker_id),
        )
        if dup is not None:
            raise HTTPException(status_code=409, detail="URL worker này đã tồn tại.")
    else:
        new_url = str(existing["base_url"])

    if body.clear_api_key:
        new_key = ""
    elif body.api_key is not None and body.api_key.strip():
        new_key = body.api_key.strip()
    else:
        new_key = str(existing.get("api_key") or "")

    new_enabled = (
        (1 if body.is_enabled else 0)
        if body.is_enabled is not None
        else int(existing["is_enabled"])
    )

    with ctx.db.tx() as conn:
        conn.execute(
            """
            UPDATE tts_workers
            SET name = ?, base_url = ?, api_key = ?, is_enabled = ?, updated_at = ?
            WHERE id = ?
            """,
            (new_name, new_url, new_key, new_enabled, utc_now(), worker_id),
        )

    ctx.pool.invalidate(worker_id)
    if new_url != existing["base_url"] or not new_enabled:
        ctx.sync.clear_worker_cache(worker_id)

    ctx.db.log_audit(
        user=admin,
        action="admin.worker_update",
        target_type="worker",
        target_id=worker_id,
        summary=f"Cập nhật TTS worker '{new_name}' ({new_url}, enabled={bool(new_enabled)})",
        meta={"base_url": new_url, "has_api_key": bool(new_key), "is_enabled": bool(new_enabled)},
    )
    items = ctx.pool.list_nodes_with_health()
    updated = next((w for w in items if w["id"] == worker_id), None)
    return {"worker": updated}


@router.delete("/workers/{worker_id}")
def admin_delete_worker(
    worker_id: str,
    admin: dict[str, Any] = Depends(require_admin),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    existing = ctx.db.get_worker(worker_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy TTS worker.")
    with ctx.db.tx() as conn:
        conn.execute("DELETE FROM tts_workers WHERE id = ?", (worker_id,))
    ctx.pool.invalidate(worker_id)
    ctx.sync.clear_worker_cache(worker_id)
    ctx.db.log_audit(
        user=admin,
        action="admin.worker_delete",
        target_type="worker",
        target_id=worker_id,
        summary=f"Xoá TTS worker '{existing['name']}' ({existing['base_url']})",
    )
    return {"ok": True}
