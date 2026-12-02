"""Generation history and audio download routes."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from voice_lab_studio.deps import StudioContext, get_ctx, get_current_user, serialize_generation

router = APIRouter(prefix="/api/history", tags=["history"])


def _get_owned_generation(ctx: StudioContext, user: dict[str, Any], gen_id: str) -> dict[str, Any]:
    row = ctx.db.query_one("SELECT * FROM generations WHERE id = ?", (gen_id,))
    if row is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy bản ghi lịch sử.")
    if row["user_id"] != user["id"] and user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Bạn không có quyền truy cập bản ghi này.")
    return row


@router.get("")
def list_history(
    kind: str | None = None,
    source: str | None = None,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
    user: dict[str, Any] = Depends(get_current_user),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    limit = max(1, min(limit, 100))
    offset = max(0, offset)
    clauses = ["user_id = ?"]
    params: list[Any] = [user["id"]]
    if kind and kind in ("tts", "temp_clone", "batch", "srt"):
        clauses.append("kind = ?")
        params.append(kind)
    if source and source in ("web", "mcp"):
        clauses.append("source = ?")
        params.append(source)
    if q and q.strip():
        like = f"%{q.strip()}%"
        clauses.append("(text_preview LIKE ? OR input_text LIKE ? OR voice_name_snapshot LIKE ?)")
        params.extend([like, like, like])
    where = " AND ".join(clauses)
    total_row = ctx.db.query_one(
        f"SELECT COUNT(*) AS cnt FROM generations WHERE {where}",  # noqa: S608
        tuple(params),
    )
    rows = ctx.db.query_all(
        f"SELECT * FROM generations WHERE {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",  # noqa: S608
        tuple([*params, limit, offset]),
    )
    return {
        "total": int(total_row["cnt"]) if total_row else 0,
        "items": [serialize_generation(r) for r in rows],
    }


@router.get("/{gen_id}/audio")
def get_generation_audio(
    gen_id: str,
    user: dict[str, Any] = Depends(get_current_user),
    ctx: StudioContext = Depends(get_ctx),
) -> FileResponse:
    row = _get_owned_generation(ctx, user, gen_id)
    audio_path = row.get("audio_path")
    if not audio_path or not Path(audio_path).is_file():
        raise HTTPException(status_code=404, detail="File âm thanh không còn tồn tại.")
    p = Path(audio_path)
    return FileResponse(p, media_type="audio/wav", filename=f"{gen_id}.wav")


@router.get("/{gen_id}/zip")
def get_generation_zip(
    gen_id: str,
    user: dict[str, Any] = Depends(get_current_user),
    ctx: StudioContext = Depends(get_ctx),
) -> FileResponse:
    row = _get_owned_generation(ctx, user, gen_id)
    zip_path = row.get("zip_path")
    if not zip_path or not Path(zip_path).is_file():
        raise HTTPException(status_code=404, detail="Bản ghi này không có file .zip.")
    return FileResponse(Path(zip_path), media_type="application/zip", filename=f"{gen_id}.zip")


@router.get("/{gen_id}/items/{index}")
def get_batch_item_audio(
    gen_id: str,
    index: int,
    user: dict[str, Any] = Depends(get_current_user),
    ctx: StudioContext = Depends(get_ctx),
) -> FileResponse:
    row = _get_owned_generation(ctx, user, gen_id)
    meta = json.loads(row["meta_json"] or "{}")
    batch_dir = meta.get("batch_dir")
    items = meta.get("items") or []
    match = next((it for it in items if int(it.get("index", -1)) == index), None)
    if not batch_dir or not match:
        raise HTTPException(status_code=404, detail="Không tìm thấy file âm thanh cho dòng này.")
    path = Path(batch_dir) / match["filename"]
    if not path.is_file():
        raise HTTPException(status_code=404, detail="File âm thanh không còn tồn tại.")
    return FileResponse(path, media_type="audio/wav", filename=match["filename"])


@router.delete("/{gen_id}")
def delete_generation(
    gen_id: str,
    user: dict[str, Any] = Depends(get_current_user),
    ctx: StudioContext = Depends(get_ctx),
) -> dict[str, Any]:
    row = _get_owned_generation(ctx, user, gen_id)
    meta = json.loads(row["meta_json"] or "{}")
    if row.get("audio_path"):
        Path(row["audio_path"]).unlink(missing_ok=True)
    if row.get("zip_path"):
        Path(row["zip_path"]).unlink(missing_ok=True)
    if meta.get("batch_dir"):
        shutil.rmtree(meta["batch_dir"], ignore_errors=True)
    with ctx.db.tx() as conn:
        conn.execute("DELETE FROM generations WHERE id = ?", (gen_id,))
    return {"ok": True}
