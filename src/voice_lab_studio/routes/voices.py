"""Voice library and voice cloning routes."""

from __future__ import annotations

import contextlib
import json
import mimetypes
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from voice_lab_studio.audio_utils import (
    ALLOWED_AUDIO_EXTS,
    MAX_UPLOAD_BYTES,
    probe_audio_duration,
    write_wav,
)
from voice_lab_studio.db import new_id, utc_now
from voice_lab_studio.deps import (
    StudioContext,
    get_ctx,
    get_current_user,
    serialize_generation,
    serialize_voice,
)
from voice_lab_studio.worker_client import CLONED_VOICE_PREFIX, WorkerError

router = APIRouter(prefix="/api/voices", tags=["voices"])


class UpdateVoiceBody(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=200)


@router.get("")
def list_voices(
    user: dict[str, Any] = Depends(get_current_user),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    # Lazy preset sync if no presets exist yet in DB
    preset_cnt = ctx.db.query_one("SELECT COUNT(*) AS cnt FROM voices WHERE scope = 'preset'")
    if not preset_cnt or int(preset_cnt["cnt"]) == 0:
        with contextlib.suppress(WorkerError):
            ctx.sync.sync_presets()

    rows = ctx.db.query_all(
        """
        SELECT v.*, u.username AS owner_username
        FROM voices v
        LEFT JOIN users u ON u.id = v.owner_user_id
        WHERE (v.scope IN ('preset', 'shared') AND v.is_enabled = 1)
           OR (v.scope = 'private' AND v.owner_user_id = ?)
        ORDER BY
            CASE v.scope WHEN 'private' THEN 0 WHEN 'shared' THEN 1 ELSE 2 END,
            v.is_default DESC,
            v.display_name COLLATE NOCASE ASC
        """,
        (user["id"],),
    )
    cloned_count = ctx.db.count_user_private_voices(user["id"])
    return {
        "voices": [serialize_voice(r) for r in rows],
        "quota": {
            "used": cloned_count,
            "limit": int(user["max_cloned_voices"]),
            "unlimited": user["role"] == "admin",
        },
    }


@router.post("/clone", status_code=201)
def clone_voice(
    name: str = Form(...),
    description: str = Form(""),
    denoise: bool = Form(True),
    scope: str = Form("private"),
    preview_text: str = Form(""),
    consent_confirmed: bool = Form(False),
    file: UploadFile = File(...),
    user: dict[str, Any] = Depends(get_current_user),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    display_name = name.strip()
    if not display_name or len(display_name) > 64:
        raise HTTPException(status_code=400, detail="Tên giọng cần dài từ 1 đến 64 ký tự.")
    if not consent_confirmed:
        raise HTTPException(
            status_code=400,
            detail="Vui lòng xác nhận bạn có quyền sử dụng bản ghi âm này trước khi clone.",
        )

    target_scope = scope.strip().lower()
    if target_scope not in ("private", "shared"):
        raise HTTPException(
            status_code=400, detail="Phạm vi giọng chỉ nhận 'private' hoặc 'shared'."
        )
    if target_scope == "shared" and user["role"] != "admin":
        raise HTTPException(
            status_code=403, detail="Chỉ quản trị viên mới được tạo giọng dùng chung."
        )

    if user["role"] != "admin":
        used = ctx.db.count_user_private_voices(user["id"])
        limit = int(user["max_cloned_voices"])
        if used >= limit:
            raise HTTPException(
                status_code=403,
                detail=f"Bạn đã đạt hạn mức tối đa {limit} giọng clone. Hãy xoá bớt hoặc liên hệ quản trị viên.",
            )

    ext = Path(file.filename or "clip.wav").suffix.lower()
    if ext not in ALLOWED_AUDIO_EXTS:
        raise HTTPException(
            status_code=400,
            detail=f"Định dạng '{ext or '?'}' chưa hỗ trợ. Hãy dùng {', '.join(sorted(ALLOWED_AUDIO_EXTS))}.",
        )

    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if not data:
        raise HTTPException(status_code=400, detail="File âm thanh rỗng.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File mẫu vượt quá giới hạn 20 MB.")

    voice_id = new_id("vc")
    worker_voice_id = f"{CLONED_VOICE_PREFIX}{voice_id.split('_')[-1]}"
    ctx.settings.voices_dir.mkdir(parents=True, exist_ok=True)
    dest_path = ctx.settings.voices_dir / f"{voice_id}{ext}"
    dest_path.write_bytes(data)

    duration = probe_audio_duration(dest_path)

    try:
        ctx.sync.enroll_cloned_voice(worker_voice_id, dest_path, denoise=denoise)
    except WorkerError as exc:
        dest_path.unlink(missing_ok=True)
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    now = utc_now()
    with ctx.db.tx() as conn:
        conn.execute(
            """
            INSERT INTO voices (
                id, worker_voice_id, display_name, description, scope,
                owner_user_id, audio_path, gender, region, denoise,
                is_enabled, is_default, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, '', '', ?, 1, 0, ?, ?)
            """,
            (
                voice_id,
                worker_voice_id,
                display_name,
                description.strip()[:200],
                target_scope,
                user["id"],
                str(dest_path),
                1 if denoise else 0,
                now,
                now,
            ),
        )
        created_voice = dict(
            conn.execute(
                """
                SELECT v.*, u.username AS owner_username
                FROM voices v LEFT JOIN users u ON u.id = v.owner_user_id
                WHERE v.id = ?
                """,
                (voice_id,),
            ).fetchone()
        )

    source = str(user.get("_source") or "web")
    ctx.db.log_audit(
        user=user,
        action="mcp.clone" if source == "mcp" else "voice.clone",
        target_type="voice",
        target_id=voice_id,
        summary=f"{'[MCP] ' if source == 'mcp' else ''}Clone giọng '{display_name}' ({target_scope})",
        meta={
            "source": source,
            "scope": target_scope,
            "denoise": denoise,
            "clip_duration": duration,
        },
    )

    preview_generation: dict[str, Any] | None = None
    clean_preview = preview_text.strip()
    if clean_preview:
        try:
            t0 = time.perf_counter()
            samples = ctx.sync.synthesize_voice(
                created_voice, clean_preview, sample_rate=48_000, temperature=0.8
            )
            elapsed = time.perf_counter() - t0
            gen_id = new_id("gen")
            out_path = ctx.settings.outputs_dir / user["id"] / f"{gen_id}.wav"
            audio_dur = write_wav(samples, out_path, 48_000)
            rtf = elapsed / audio_dur if audio_dur > 0 else 0.0
            with ctx.db.tx() as conn:
                conn.execute(
                    """
                    INSERT INTO generations (
                        id, user_id, kind, voice_id, voice_name_snapshot,
                        text_preview, input_text, params_json, audio_path, zip_path,
                        duration_seconds, elapsed_seconds, rtf, char_count,
                        sample_rate, source, meta_json, created_at
                    ) VALUES (?, ?, 'tts', ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, 48000, ?, '{}', ?)
                    """,
                    (
                        gen_id,
                        user["id"],
                        voice_id,
                        display_name,
                        clean_preview[:140],
                        clean_preview,
                        json.dumps({"temperature": 0.8, "sample_rate": 48_000}),
                        str(out_path),
                        round(audio_dur, 2),
                        round(elapsed, 2),
                        round(rtf, 3),
                        len(clean_preview),
                        source,
                        utc_now(),
                    ),
                )
                gen_row = dict(
                    conn.execute("SELECT * FROM generations WHERE id = ?", (gen_id,)).fetchone()
                )
            preview_generation = serialize_generation(gen_row)
        except WorkerError:
            # Voice was already saved & enrolled; preview failure shouldn't fail clone creation.
            preview_generation = None

    return {
        "voice": serialize_voice(created_voice),
        "clip_duration_seconds": duration,
        "preview_generation": preview_generation,
    }


@router.patch("/{voice_id}")
def update_voice(
    voice_id: str,
    body: UpdateVoiceBody,
    user: dict[str, Any] = Depends(get_current_user),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    row = ctx.db.query_one("SELECT * FROM voices WHERE id = ?", (voice_id,))
    if row is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy giọng nói.")
    if row["scope"] == "preset":
        raise HTTPException(status_code=403, detail="Không thể chỉnh sửa giọng hệ thống tại đây.")
    if row["owner_user_id"] != user["id"] and user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Bạn không có quyền sửa giọng này.")

    new_name = body.display_name.strip() if body.display_name is not None else row["display_name"]
    new_desc = body.description.strip() if body.description is not None else row["description"]
    if not new_name:
        raise HTTPException(status_code=400, detail="Tên giọng không được để trống.")

    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE voices SET display_name = ?, description = ?, updated_at = ? WHERE id = ?",
            (new_name, new_desc, utc_now(), voice_id),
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
    return {"voice": serialize_voice(updated)}


@router.delete("/{voice_id}")
def delete_voice(
    voice_id: str,
    user: dict[str, Any] = Depends(get_current_user),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    row = ctx.db.query_one("SELECT * FROM voices WHERE id = ?", (voice_id,))
    if row is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy giọng nói.")
    if row["scope"] == "preset":
        raise HTTPException(
            status_code=403,
            detail="Không thể xoá giọng preset hệ thống (chỉ có thể tắt trong Admin).",
        )
    if row["owner_user_id"] != user["id"] and user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Bạn không có quyền xoá giọng này.")

    if row.get("audio_path"):
        Path(row["audio_path"]).unlink(missing_ok=True)
    with ctx.db.tx() as conn:
        conn.execute("DELETE FROM voices WHERE id = ?", (voice_id,))

    ctx.db.log_audit(
        user=user,
        action="voice.delete",
        target_type="voice",
        target_id=voice_id,
        summary=f"Xoá giọng '{row['display_name']}' ({row['scope']})",
    )
    return {"ok": True}


@router.get("/{voice_id}/sample")
def get_voice_sample(
    voice_id: str,
    user: dict[str, Any] = Depends(get_current_user),
    ctx: StudioContext = Depends(get_ctx),
) -> FileResponse:
    row = ctx.db.query_one("SELECT * FROM voices WHERE id = ?", (voice_id,))
    if row is None or not row.get("audio_path"):
        raise HTTPException(status_code=404, detail="Giọng này không có file mẫu gốc.")
    if row["scope"] == "private" and row["owner_user_id"] != user["id"] and user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Bạn không có quyền truy cập file mẫu này.")
    path = Path(row["audio_path"])
    if not path.is_file():
        raise HTTPException(status_code=404, detail="File mẫu không còn tồn tại trên máy chủ.")
    media_type = mimetypes.guess_type(path.name)[0] or "audio/wav"
    return FileResponse(path, media_type=media_type, filename=path.name)
