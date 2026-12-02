"""Authentication & self-registration routes."""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from voice_lab_studio.db import new_id, utc_now
from voice_lab_studio.deps import StudioContext, get_ctx, get_current_user, serialize_user
from voice_lab_studio.security import create_access_token, hash_password, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])

_USERNAME_RE = re.compile(r"^[a-zA-Z0-9._-]{3,32}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class RegisterBody(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    email: str = Field(min_length=5, max_length=120)
    display_name: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=6, max_length=128)


class LoginBody(BaseModel):
    identifier: str = Field(min_length=1, max_length=120)  # username or email
    password: str = Field(min_length=1, max_length=128)


class ChangePasswordBody(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=6, max_length=128)


@router.post("/register", status_code=201)
def register(body: RegisterBody, ctx: StudioContext = Depends(get_ctx)) -> dict[str, Any]:
    username = body.username.strip()
    email = body.email.strip().lower()
    display_name = body.display_name.strip()

    if not _USERNAME_RE.fullmatch(username):
        raise HTTPException(
            status_code=400,
            detail="Tên đăng nhập 3–32 ký tự, chỉ gồm chữ, số, dấu chấm, gạch dưới hoặc gạch ngang.",
        )
    if not _EMAIL_RE.fullmatch(email):
        raise HTTPException(status_code=400, detail="Địa chỉ email không hợp lệ.")
    if not display_name:
        raise HTTPException(status_code=400, detail="Vui lòng nhập tên hiển thị.")

    existing = ctx.db.query_one(
        "SELECT username, email FROM users WHERE username = ? OR email = ?",
        (username, email),
    )
    if existing is not None:
        if existing["username"].lower() == username.lower():
            raise HTTPException(status_code=409, detail="Tên đăng nhập này đã được sử dụng.")
        raise HTTPException(status_code=409, detail="Email này đã được đăng ký.")

    uid = new_id("usr")
    now = utc_now()
    with ctx.db.tx() as conn:
        conn.execute(
            """
            INSERT INTO users (
                id, username, email, display_name, password_hash,
                role, status, max_cloned_voices, max_chars_per_request, created_at
            ) VALUES (?, ?, ?, ?, ?, 'member', 'pending', ?, ?, ?)
            """,
            (
                uid,
                username,
                email,
                display_name,
                hash_password(body.password),
                ctx.settings.default_max_voices,
                ctx.settings.default_max_chars,
                now,
            ),
        )
        created = dict(conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone())

    ctx.db.log_audit(
        user=created,
        action="auth.register",
        target_type="user",
        target_id=uid,
        summary=f"Tài khoản {username} đăng ký mới (chờ duyệt)",
    )
    return {
        "status": "pending",
        "message": "Đăng ký thành công. Tài khoản của bạn đang chờ quản trị viên phê duyệt.",
        "user": serialize_user(created, cloned_count=0),
    }


@router.post("/login")
def login(body: LoginBody, ctx: StudioContext = Depends(get_ctx)) -> dict[str, Any]:
    ident = body.identifier.strip()
    user = ctx.db.query_one(
        "SELECT * FROM users WHERE username = ? OR email = ?",
        (ident, ident.lower()),
    )
    if user is None or not verify_password(body.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Sai tên đăng nhập/email hoặc mật khẩu.")

    if user["status"] == "pending":
        raise HTTPException(
            status_code=403,
            detail="Tài khoản của bạn đang chờ quản trị viên phê duyệt. Vui lòng thử lại sau khi được kích hoạt.",
        )
    if user["status"] == "disabled":
        raise HTTPException(
            status_code=403,
            detail="Tài khoản này đã bị khoá. Vui lòng liên hệ quản trị viên.",
        )

    now = utc_now()
    with ctx.db.tx() as conn:
        conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now, user["id"]))
        user = dict(conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone())

    token = create_access_token(
        user_id=user["id"],
        username=user["username"],
        role=user["role"],
        secret=ctx.jwt_secret,
        expire_hours=ctx.settings.jwt_expire_hours,
    )
    ctx.db.log_audit(
        user=user,
        action="auth.login",
        target_type="user",
        target_id=user["id"],
        summary=f"{user['username']} đã đăng nhập",
    )
    cloned = ctx.db.count_user_private_voices(user["id"])
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": serialize_user(user, cloned_count=cloned),
    }


@router.get("/me")
def me(
    user: dict[str, Any] = Depends(get_current_user),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    cloned = ctx.db.count_user_private_voices(user["id"])
    pending_users = 0
    if user["role"] == "admin":
        row = ctx.db.query_one("SELECT COUNT(*) AS cnt FROM users WHERE status = 'pending'")
        pending_users = int(row["cnt"]) if row else 0
    return {
        "user": serialize_user(user, cloned_count=cloned),
        "pending_users_count": pending_users,
    }


@router.post("/change-password")
def change_password(
    body: ChangePasswordBody,
    user: dict[str, Any] = Depends(get_current_user),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    if not verify_password(body.current_password, user["password_hash"]):
        raise HTTPException(status_code=400, detail="Mật khẩu hiện tại không đúng.")
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (hash_password(body.new_password), user["id"]),
        )
    ctx.db.log_audit(
        user=user,
        action="auth.change_password",
        target_type="user",
        target_id=user["id"],
        summary=f"{user['username']} đã đổi mật khẩu",
    )
    return {"ok": True, "message": "Đã cập nhật mật khẩu thành công."}
