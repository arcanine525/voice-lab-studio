"""Async Batch TTS and SRT subtitle synthesis routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from voice_lab_studio.audio_utils import SUPPORTED_SAMPLE_RATES
from voice_lab_studio.deps import (
    StudioContext,
    get_ctx,
    get_current_user,
    resolve_usable_voice,
    serialize_job,
)
from voice_lab_studio.srt import format_ms, parse_srt

router = APIRouter(prefix="/api/jobs", tags=["jobs"])

MAX_ITEMS_PER_JOB = 200


class BatchJobBody(BaseModel):
    text: str = Field(min_length=1, max_length=100_000)
    voice_id: str | None = None
    sample_rate: int = 48_000
    temperature: float = Field(default=0.8, ge=0.05, le=2.0)
    top_k: int = Field(default=25, ge=1, le=200)
    top_p: float = Field(default=0.95, ge=0.1, le=1.0)
    repetition_penalty: float = Field(default=1.2, ge=1.0, le=2.0)
    max_chars: int = Field(default=256, ge=64, le=1024)


class SrtParseBody(BaseModel):
    srt_text: str = Field(min_length=1, max_length=300_000)


class SrtJobBody(BaseModel):
    srt_text: str = Field(min_length=1, max_length=300_000)
    voice_id: str | None = None
    keep_timing: bool = True
    gap_s: float = Field(default=0.5, ge=0.0, le=5.0)
    sample_rate: int = 48_000
    temperature: float = Field(default=0.8, ge=0.05, le=2.0)
    top_k: int = Field(default=25, ge=1, le=200)
    top_p: float = Field(default=0.95, ge=0.1, le=1.0)
    repetition_penalty: float = Field(default=1.2, ge=1.0, le=2.0)
    max_chars: int = Field(default=256, ge=64, le=1024)


def _extract_batch_lines(text: str) -> list[str]:
    out: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            out.append(line)
    return out


@router.post("/batch", status_code=202)
def create_batch_job(
    body: BatchJobBody,
    user: dict[str, Any] = Depends(get_current_user),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    if body.sample_rate not in SUPPORTED_SAMPLE_RATES:
        raise HTTPException(
            status_code=400,
            detail=f"Sample rate chỉ hỗ trợ: {', '.join(str(r) for r in SUPPORTED_SAMPLE_RATES)} Hz.",
        )
    lines = _extract_batch_lines(body.text)
    if not lines:
        raise HTTPException(status_code=400, detail="Không có dòng hợp lệ nào để tạo audio.")
    if len(lines) > MAX_ITEMS_PER_JOB:
        raise HTTPException(
            status_code=400,
            detail=f"Mỗi tác vụ Batch tối đa {MAX_ITEMS_PER_JOB} dòng (hiện có {len(lines)} dòng).",
        )
    max_per_line = int(user["max_chars_per_request"])
    for idx, line in enumerate(lines, start=1):
        if len(line) > max_per_line:
            raise HTTPException(
                status_code=400,
                detail=f"Dòng #{idx} dài {len(line):,} ký tự, vượt hạn mức {max_per_line:,} ký tự/dòng.",
            )

    voice_row = resolve_usable_voice(ctx, user, body.voice_id)
    params = {
        "sample_rate": body.sample_rate,
        "temperature": body.temperature,
        "top_k": body.top_k,
        "top_p": body.top_p,
        "repetition_penalty": body.repetition_penalty,
        "max_chars": body.max_chars,
    }
    job = ctx.jobs.start_batch_job(user=user, voice_row=voice_row, lines=lines, params=params)
    return {"job": serialize_job(job)}


@router.post("/srt/parse")
def preview_srt(
    body: SrtParseBody,
    _user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cues = parse_srt(body.srt_text)
    return {
        "count": len(cues),
        "total_chars": sum(len(c.text) for c in cues),
        "cues": [
            {
                "index": c.index,
                "start_ms": c.start_ms,
                "end_ms": c.end_ms,
                "start_str": format_ms(c.start_ms),
                "end_str": format_ms(c.end_ms),
                "text": c.text,
            }
            for c in cues
        ],
    }


@router.post("/srt", status_code=202)
def create_srt_job(
    body: SrtJobBody,
    user: dict[str, Any] = Depends(get_current_user),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    if body.sample_rate not in SUPPORTED_SAMPLE_RATES:
        raise HTTPException(
            status_code=400,
            detail=f"Sample rate chỉ hỗ trợ: {', '.join(str(r) for r in SUPPORTED_SAMPLE_RATES)} Hz.",
        )
    cues = parse_srt(body.srt_text)
    if not cues:
        raise HTTPException(
            status_code=400,
            detail="Không tìm thấy cue phụ đề hợp lệ trong nội dung .srt.",
        )
    if len(cues) > MAX_ITEMS_PER_JOB:
        raise HTTPException(
            status_code=400,
            detail=f"File .srt tối đa {MAX_ITEMS_PER_JOB} cue mỗi tác vụ (hiện có {len(cues)} cue).",
        )
    max_per_cue = int(user["max_chars_per_request"])
    for c in cues:
        if len(c.text) > max_per_cue:
            raise HTTPException(
                status_code=400,
                detail=f"Cue #{c.index} dài {len(c.text):,} ký tự, vượt hạn mức {max_per_cue:,} ký tự.",
            )

    voice_row = resolve_usable_voice(ctx, user, body.voice_id)
    params = {
        "sample_rate": body.sample_rate,
        "temperature": body.temperature,
        "top_k": body.top_k,
        "top_p": body.top_p,
        "repetition_penalty": body.repetition_penalty,
        "max_chars": body.max_chars,
    }
    job = ctx.jobs.start_srt_job(
        user=user,
        voice_row=voice_row,
        cues=cues,
        raw_srt=body.srt_text,
        keep_timing=body.keep_timing,
        gap_s=body.gap_s,
        params=params,
    )
    return {"job": serialize_job(job)}


@router.get("")
def list_jobs(
    limit: int = 20,
    user: dict[str, Any] = Depends(get_current_user),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    limit = max(1, min(limit, 100))
    rows = ctx.db.query_all(
        "SELECT * FROM jobs WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
        (user["id"], limit),
    )
    return {"jobs": [serialize_job(r) for r in rows]}


@router.get("/{job_id}")
def get_job(
    job_id: str,
    user: dict[str, Any] = Depends(get_current_user),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    row = ctx.db.query_one("SELECT * FROM jobs WHERE id = ?", (job_id,))
    if row is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy tác vụ.")
    if row["user_id"] != user["id"] and user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Bạn không có quyền xem tác vụ này.")
    return {"job": serialize_job(row)}


@router.post("/{job_id}/cancel")
def cancel_job(
    job_id: str,
    user: dict[str, Any] = Depends(get_current_user),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    row = ctx.db.query_one("SELECT * FROM jobs WHERE id = ?", (job_id,))
    if row is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy tác vụ.")
    if row["user_id"] != user["id"] and user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Bạn không có quyền huỷ tác vụ này.")
    ctx.jobs.cancel(job_id)
    updated = ctx.db.query_one("SELECT * FROM jobs WHERE id = ?", (job_id,))
    return {"job": serialize_job(updated or row)}
