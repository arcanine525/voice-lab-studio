"""Single TTS synthesis and one-off temporary voice cloning routes."""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from voice_lab_studio.audio_utils import (
    ALLOWED_AUDIO_EXTS,
    MAX_UPLOAD_BYTES,
    SUPPORTED_SAMPLE_RATES,
    write_wav,
)
from voice_lab_studio.db import new_id, utc_now
from voice_lab_studio.deps import (
    StudioContext,
    get_ctx,
    get_current_user,
    resolve_usable_voice,
    serialize_generation,
)
from voice_lab_studio.srt import concatenate_clips, lay_on_timeline, parse_srt
from voice_lab_studio.worker_client import WorkerError

router = APIRouter(prefix="/api/tts", tags=["tts"])


class SynthesizeBody(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)
    voice_id: str | None = None
    sample_rate: int = 48_000
    temperature: float = Field(default=0.8, ge=0.05, le=2.0)
    top_k: int = Field(default=25, ge=1, le=200)
    top_p: float = Field(default=0.95, ge=0.1, le=1.0)
    repetition_penalty: float = Field(default=1.2, ge=1.0, le=2.0)
    max_chars: int = Field(default=256, ge=64, le=1024)


@router.post("/synthesize")
def synthesize(
    body: SynthesizeBody,
    user: dict[str, Any] = Depends(get_current_user),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Văn bản không được để trống.")
    max_allowed = int(user["max_chars_per_request"])
    if len(text) > max_allowed:
        raise HTTPException(
            status_code=400,
            detail=f"Văn bản dài {len(text):,} ký tự, vượt quá giới hạn {max_allowed:,} ký tự của tài khoản bạn.",
        )
    if body.sample_rate not in SUPPORTED_SAMPLE_RATES:
        raise HTTPException(
            status_code=400,
            detail=f"Sample rate chỉ hỗ trợ: {', '.join(str(r) for r in SUPPORTED_SAMPLE_RATES)} Hz.",
        )

    voice_row = resolve_usable_voice(ctx, user, body.voice_id)
    t0 = time.perf_counter()
    try:
        samples = ctx.sync.synthesize_voice(
            voice_row,
            text,
            sample_rate=body.sample_rate,
            temperature=body.temperature,
            top_k=body.top_k,
            top_p=body.top_p,
            repetition_penalty=body.repetition_penalty,
            max_chars=body.max_chars,
        )
    except WorkerError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    elapsed = time.perf_counter() - t0

    gen_id = new_id("gen")
    out_path = ctx.settings.outputs_dir / user["id"] / f"{gen_id}.wav"
    duration = write_wav(samples, out_path, body.sample_rate)
    rtf = elapsed / duration if duration > 0 else 0.0

    params = {
        "temperature": body.temperature,
        "sample_rate": body.sample_rate,
        "top_k": body.top_k,
        "top_p": body.top_p,
        "repetition_penalty": body.repetition_penalty,
        "max_chars": body.max_chars,
    }
    source = str(user.get("_source") or "web")
    with ctx.db.tx() as conn:
        conn.execute(
            """
            INSERT INTO generations (
                id, user_id, kind, voice_id, voice_name_snapshot,
                text_preview, input_text, params_json, audio_path, zip_path,
                duration_seconds, elapsed_seconds, rtf, char_count,
                sample_rate, source, meta_json, created_at
            ) VALUES (?, ?, 'tts', ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, '{}', ?)
            """,
            (
                gen_id,
                user["id"],
                voice_row["id"],
                voice_row["display_name"],
                text[:140],
                text,
                json.dumps(params, ensure_ascii=False),
                str(out_path),
                round(duration, 2),
                round(elapsed, 2),
                round(rtf, 3),
                len(text),
                body.sample_rate,
                source,
                utc_now(),
            ),
        )
        row = dict(conn.execute("SELECT * FROM generations WHERE id = ?", (gen_id,)).fetchone())

    ctx.db.log_audit(
        user=user,
        action="mcp.synthesize" if source == "mcp" else "tts.synthesize",
        target_type="generation",
        target_id=gen_id,
        summary=f"{'[MCP] ' if source == 'mcp' else ''}Tạo TTS ({len(text)} ký tự) bằng giọng {voice_row['display_name']}",
        meta={
            "source": source,
            "voice": voice_row["display_name"],
            "chars": len(text),
            "duration_seconds": round(duration, 2),
            "rtf": round(rtf, 3),
        },
    )
    return {"generation": serialize_generation(row)}


@router.post("/temp-clone")
def temp_clone_synthesize(
    text: str = Form(...),
    denoise: bool = Form(True),
    sample_rate: int = Form(48_000),
    temperature: float = Form(0.8),
    top_k: int = Form(25),
    top_p: float = Form(0.95),
    repetition_penalty: float = Form(1.2),
    max_chars: int = Form(256),
    file: UploadFile = File(...),
    user: dict[str, Any] = Depends(get_current_user),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    clean_text = text.strip()
    if not clean_text:
        raise HTTPException(status_code=400, detail="Văn bản không được để trống.")
    max_allowed = int(user["max_chars_per_request"])
    if len(clean_text) > max_allowed:
        raise HTTPException(
            status_code=400,
            detail=f"Văn bản dài {len(clean_text):,} ký tự, vượt quá giới hạn {max_allowed:,} ký tự của tài khoản bạn.",
        )
    if sample_rate not in SUPPORTED_SAMPLE_RATES:
        raise HTTPException(
            status_code=400,
            detail=f"Sample rate chỉ hỗ trợ: {', '.join(str(r) for r in SUPPORTED_SAMPLE_RATES)} Hz.",
        )

    ext = Path(file.filename or "clip.wav").suffix.lower()
    if ext not in ALLOWED_AUDIO_EXTS:
        raise HTTPException(
            status_code=400,
            detail=f"Định dạng '{ext or '?'}' chưa hỗ trợ. Hãy dùng {', '.join(sorted(ALLOWED_AUDIO_EXTS))}.",
        )
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if not data:
        raise HTTPException(status_code=400, detail="File mẫu giọng rỗng.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File mẫu vượt quá 20 MB.")

    with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
        tmp.write(data)
        tmp_path = Path(tmp.name)

    t0 = time.perf_counter()
    try:
        samples = ctx.sync.synthesize_temp_clone(
            clean_text,
            tmp_path,
            denoise=denoise,
            sample_rate=sample_rate,
            temperature=temperature,
            top_k=top_k,
            top_p=top_p,
            repetition_penalty=repetition_penalty,
            max_chars=max_chars,
        )
    except WorkerError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    finally:
        tmp_path.unlink(missing_ok=True)
    elapsed = time.perf_counter() - t0

    gen_id = new_id("gen")
    out_path = ctx.settings.outputs_dir / user["id"] / f"{gen_id}.wav"
    duration = write_wav(samples, out_path, sample_rate)
    rtf = elapsed / duration if duration > 0 else 0.0

    params = {
        "temperature": temperature,
        "sample_rate": sample_rate,
        "denoise": denoise,
        "top_k": top_k,
        "top_p": top_p,
        "repetition_penalty": repetition_penalty,
        "max_chars": max_chars,
    }
    source = str(user.get("_source") or "web")
    voice_label = f"Clone tạm ({Path(file.filename or 'audio').name[:32]})"
    with ctx.db.tx() as conn:
        conn.execute(
            """
            INSERT INTO generations (
                id, user_id, kind, voice_id, voice_name_snapshot,
                text_preview, input_text, params_json, audio_path, zip_path,
                duration_seconds, elapsed_seconds, rtf, char_count,
                sample_rate, source, meta_json, created_at
            ) VALUES (?, ?, 'temp_clone', NULL, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, '{}', ?)
            """,
            (
                gen_id,
                user["id"],
                voice_label,
                clean_text[:140],
                clean_text,
                json.dumps(params, ensure_ascii=False),
                str(out_path),
                round(duration, 2),
                round(elapsed, 2),
                round(rtf, 3),
                len(clean_text),
                sample_rate,
                source,
                utc_now(),
            ),
        )
        row = dict(conn.execute("SELECT * FROM generations WHERE id = ?", (gen_id,)).fetchone())

    ctx.db.log_audit(
        user=user,
        action="mcp.temp_clone" if source == "mcp" else "tts.temp_clone",
        target_type="generation",
        target_id=gen_id,
        summary=f"{'[MCP] ' if source == 'mcp' else ''}Clone tạm 1 lần ({len(clean_text)} ký tự)",
        meta={
            "source": source,
            "chars": len(clean_text),
            "duration_seconds": round(duration, 2),
            "rtf": round(rtf, 3),
        },
    )
    return {"generation": serialize_generation(row)}


class SrtSyncBody(BaseModel):
    srt_text: str = Field(min_length=1, max_length=300_000)
    voice_id: str | None = None
    keep_timing: bool = True
    gap_s: float = Field(default=0.5, ge=0.0, le=5.0)
    sample_rate: int = 48_000
    temperature: float = Field(default=0.8, ge=0.05, le=2.0)


@router.post("/srt-sync")
def synthesize_srt_sync(
    body: SrtSyncBody,
    user: dict[str, Any] = Depends(get_current_user),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    """Synchronous SRT synthesis used by MCP agents to record one tracked SRT generation."""
    if body.sample_rate not in SUPPORTED_SAMPLE_RATES:
        raise HTTPException(
            status_code=400,
            detail=f"Sample rate chỉ hỗ trợ: {', '.join(str(r) for r in SUPPORTED_SAMPLE_RATES)} Hz.",
        )
    cues = parse_srt(body.srt_text)
    if not cues:
        raise HTTPException(status_code=400, detail="Không tìm thấy cue phụ đề hợp lệ trong SRT.")
    if len(cues) > 200:
        raise HTTPException(status_code=400, detail="Tối đa 200 cue mỗi lần tổng hợp SRT.")
    max_per_cue = int(user["max_chars_per_request"])
    for c in cues:
        if len(c.text) > max_per_cue:
            raise HTTPException(
                status_code=400,
                detail=f"Cue #{c.index} vượt quá hạn mức {max_per_cue:,} ký tự của tài khoản bạn.",
            )

    voice_row = resolve_usable_voice(ctx, user, body.voice_id)
    t0 = time.perf_counter()
    clips = []
    try:
        for cue in cues:
            clips.append(
                ctx.sync.synthesize_voice(
                    voice_row,
                    cue.text,
                    sample_rate=body.sample_rate,
                    temperature=body.temperature,
                )
            )
    except WorkerError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    cues_pushed = 0
    max_shift_s = 0.0
    if body.keep_timing:
        track, cues_pushed, max_shift_s = lay_on_timeline(clips, cues, body.sample_rate)
    else:
        track = concatenate_clips(clips, body.sample_rate, gap_s=body.gap_s)
    elapsed = time.perf_counter() - t0

    gen_id = new_id("gen")
    out_path = ctx.settings.outputs_dir / user["id"] / f"{gen_id}.wav"
    duration = write_wav(track, out_path, body.sample_rate)
    speech_audio = sum(len(c) for c in clips) / float(body.sample_rate)
    rtf = elapsed / speech_audio if speech_audio > 0 else 0.0
    total_chars = sum(len(c.text) for c in cues)
    source = str(user.get("_source") or "web")
    meta = {
        "cues_count": len(cues),
        "keep_timing": body.keep_timing,
        "gap_s": body.gap_s,
        "cues_pushed": cues_pushed,
        "max_shift_s": round(max_shift_s, 2),
    }

    with ctx.db.tx() as conn:
        conn.execute(
            """
            INSERT INTO generations (
                id, user_id, kind, voice_id, voice_name_snapshot,
                text_preview, input_text, params_json, audio_path, zip_path,
                duration_seconds, elapsed_seconds, rtf, char_count,
                sample_rate, source, meta_json, created_at
            ) VALUES (?, ?, 'srt', ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                gen_id,
                user["id"],
                voice_row["id"],
                voice_row["display_name"],
                f"SRT {len(cues)} cue · {cues[0].text[:80]}",
                body.srt_text,
                json.dumps({"temperature": body.temperature, "sample_rate": body.sample_rate}),
                str(out_path),
                round(duration, 2),
                round(elapsed, 2),
                round(rtf, 3),
                total_chars,
                body.sample_rate,
                source,
                json.dumps(meta, ensure_ascii=False),
                utc_now(),
            ),
        )
        row = dict(conn.execute("SELECT * FROM generations WHERE id = ?", (gen_id,)).fetchone())

    ctx.db.log_audit(
        user=user,
        action="mcp.srt" if source == "mcp" else "tts.srt",
        target_type="generation",
        target_id=gen_id,
        summary=f"{'[MCP] ' if source == 'mcp' else ''}Đọc SRT {len(cues)} cue với giọng {voice_row['display_name']}",
        meta={
            "source": source,
            "cues_count": len(cues),
            "chars": total_chars,
            "duration_seconds": round(duration, 2),
            "rtf": round(rtf, 3),
            "cues_pushed": cues_pushed,
        },
    )
    return {"generation": serialize_generation(row)}
