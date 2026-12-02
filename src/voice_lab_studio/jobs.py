"""Background Async Job runner for Batch TTS and SRT subtitle synthesis."""

from __future__ import annotations

import json
import shutil
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import numpy as np

from voice_lab_studio.audio_utils import write_wav
from voice_lab_studio.db import StudioDB, new_id, utc_now
from voice_lab_studio.env import slugify
from voice_lab_studio.srt import Cue, concatenate_clips, lay_on_timeline
from voice_lab_studio.worker_client import VoiceSyncService, WorkerPoolClient


class JobManager:
    """Runs Batch and SRT jobs in background threads with SQLite progress tracking."""

    def __init__(self, db: StudioDB, sync: VoiceSyncService, outputs_dir: Path) -> None:
        self.db = db
        self.sync = sync
        self.outputs_dir = outputs_dir
        self._lock = threading.Lock()
        self._cancel_flags: dict[str, threading.Event] = {}

    def _parallelism(self) -> int:
        if isinstance(self.sync.worker, WorkerPoolClient):
            return self.sync.worker.effective_parallelism()
        return 1

    def _update_job(self, job_id: str, **fields: Any) -> None:
        fields["updated_at"] = utc_now()
        cols = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [job_id]
        with self.db.tx() as conn:
            conn.execute(f"UPDATE jobs SET {cols} WHERE id = ?", vals)  # noqa: S608

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            flag = self._cancel_flags.get(job_id)
        if flag is not None:
            flag.set()
            return True
        row = self.db.query_one("SELECT status FROM jobs WHERE id = ?", (job_id,))
        if row and row["status"] in ("queued", "running"):
            self._update_job(job_id, status="cancelled", current_label="Đã huỷ")
            return True
        return False

    def start_batch_job(
        self,
        *,
        user: dict[str, Any],
        voice_row: dict[str, Any],
        lines: list[str],
        params: dict[str, Any],
    ) -> dict[str, Any]:
        job_id = new_id("job")
        now = utc_now()
        with self.db.tx() as conn:
            conn.execute(
                """
                INSERT INTO jobs (
                    id, user_id, kind, status, total_items, completed_items,
                    current_label, created_at, updated_at
                ) VALUES (?, ?, 'batch', 'queued', ?, 0, 'Đang chờ bắt đầu...', ?, ?)
                """,
                (job_id, user["id"], len(lines), now, now),
            )
        cancel_flag = threading.Event()
        with self._lock:
            self._cancel_flags[job_id] = cancel_flag

        thread = threading.Thread(
            target=self._run_batch,
            args=(job_id, user, voice_row, lines, params, cancel_flag),
            daemon=True,
        )
        thread.start()
        return self.db.query_one("SELECT * FROM jobs WHERE id = ?", (job_id,)) or {}

    def _run_batch(
        self,
        job_id: str,
        user: dict[str, Any],
        voice_row: dict[str, Any],
        lines: list[str],
        params: dict[str, Any],
        cancel_flag: threading.Event,
    ) -> None:
        gen_id = new_id("gen")
        batch_dir = self.outputs_dir / user["id"] / gen_id
        zip_path = self.outputs_dir / user["id"] / f"{gen_id}.zip"
        sample_rate = int(params.get("sample_rate", 48_000))
        t_start = time.perf_counter()
        items_meta: list[dict[str, Any]] = []
        total_audio = 0.0
        first_wav: Path | None = None

        try:
            self._update_job(job_id, status="running", current_label="Đang chuẩn bị giọng nói...")
            batch_dir.mkdir(parents=True, exist_ok=True)
            parallel = self._parallelism()

            if parallel <= 1 or len(lines) <= 1:
                for idx, line in enumerate(lines, start=1):
                    if cancel_flag.is_set():
                        shutil.rmtree(batch_dir, ignore_errors=True)
                        zip_path.unlink(missing_ok=True)
                        self._update_job(
                            job_id,
                            status="cancelled",
                            current_label=f"Đã huỷ tại dòng {idx}/{len(lines)}",
                        )
                        return

                    preview = line[:70] + ("…" if len(line) > 70 else "")
                    self._update_job(
                        job_id,
                        current_label=f"Dòng {idx}/{len(lines)}: {preview}",
                    )
                    samples = self.sync.synthesize_voice(
                        voice_row,
                        line,
                        sample_rate=sample_rate,
                        temperature=float(params.get("temperature", 0.8)),
                        top_k=int(params.get("top_k", 25)),
                        top_p=float(params.get("top_p", 0.95)),
                        repetition_penalty=float(params.get("repetition_penalty", 1.2)),
                        max_chars=int(params.get("max_chars", 256)),
                    )
                    fname = f"{idx:03d}-{slugify(line)[:36]}.wav"
                    wav_path = batch_dir / fname
                    dur = write_wav(samples, wav_path, sample_rate)
                    if first_wav is None:
                        first_wav = wav_path
                    total_audio += dur
                    items_meta.append(
                        {
                            "index": idx,
                            "text": line,
                            "filename": fname,
                            "duration_seconds": round(dur, 2),
                        }
                    )
                    self._update_job(job_id, completed_items=idx)
            else:
                self._update_job(
                    job_id,
                    current_label=f"Đang xử lý song song ({min(parallel, len(lines))} luồng)...",
                )

                def _synth_line(idx: int, line: str) -> dict[str, Any] | None:
                    if cancel_flag.is_set():
                        return None
                    samples = self.sync.synthesize_voice(
                        voice_row,
                        line,
                        sample_rate=sample_rate,
                        temperature=float(params.get("temperature", 0.8)),
                        top_k=int(params.get("top_k", 25)),
                        top_p=float(params.get("top_p", 0.95)),
                        repetition_penalty=float(params.get("repetition_penalty", 1.2)),
                        max_chars=int(params.get("max_chars", 256)),
                    )
                    fname = f"{idx:03d}-{slugify(line)[:36]}.wav"
                    wav_path = batch_dir / fname
                    dur = write_wav(samples, wav_path, sample_rate)
                    return {
                        "index": idx,
                        "text": line,
                        "filename": fname,
                        "duration_seconds": round(dur, 2),
                        "_dur": dur,
                    }

                results_by_idx: dict[int, dict[str, Any]] = {}
                done_count = 0
                with ThreadPoolExecutor(max_workers=min(parallel, len(lines))) as ex:
                    futures = [
                        ex.submit(_synth_line, idx, line) for idx, line in enumerate(lines, start=1)
                    ]
                    for fut in as_completed(futures):
                        res = fut.result()
                        if cancel_flag.is_set():
                            for pending in futures:
                                pending.cancel()
                            shutil.rmtree(batch_dir, ignore_errors=True)
                            zip_path.unlink(missing_ok=True)
                            self._update_job(
                                job_id,
                                status="cancelled",
                                current_label=f"Đã huỷ ({done_count}/{len(lines)})",
                            )
                            return
                        if res is not None:
                            done_count += 1
                            results_by_idx[int(res["index"])] = res
                            preview = res["text"][:60] + ("…" if len(res["text"]) > 60 else "")
                            self._update_job(
                                job_id,
                                completed_items=done_count,
                                current_label=f"Hoàn tất {done_count}/{len(lines)}: {preview}",
                            )

                for idx in range(1, len(lines) + 1):
                    item = results_by_idx[idx]
                    dur = float(item.pop("_dur"))
                    total_audio += dur
                    if first_wav is None:
                        first_wav = batch_dir / item["filename"]
                    items_meta.append(item)

            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for item in items_meta:
                    zf.write(batch_dir / item["filename"], arcname=item["filename"])

            elapsed = time.perf_counter() - t_start
            rtf = elapsed / total_audio if total_audio > 0 else 0.0
            full_text = "\n".join(lines)
            meta = {"items": items_meta, "batch_dir": str(batch_dir), "line_count": len(lines)}

            with self.db.tx() as conn:
                conn.execute(
                    """
                    INSERT INTO generations (
                        id, user_id, kind, voice_id, voice_name_snapshot,
                        text_preview, input_text, params_json, audio_path, zip_path,
                        duration_seconds, elapsed_seconds, rtf, char_count,
                        sample_rate, meta_json, created_at
                    ) VALUES (?, ?, 'batch', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        gen_id,
                        user["id"],
                        voice_row["id"],
                        voice_row["display_name"],
                        f"Batch {len(lines)} dòng · {lines[0][:80]}",
                        full_text,
                        json.dumps(params, ensure_ascii=False),
                        str(first_wav) if first_wav else None,
                        str(zip_path),
                        round(total_audio, 2),
                        round(elapsed, 2),
                        round(rtf, 3),
                        sum(len(ln) for ln in lines),
                        sample_rate,
                        json.dumps(meta, ensure_ascii=False),
                        utc_now(),
                    ),
                )

            self.db.log_audit(
                user=user,
                action="tts.batch",
                target_type="generation",
                target_id=gen_id,
                summary=f"Tạo Batch {len(lines)} dòng với giọng {voice_row['display_name']}",
                meta={
                    "lines": len(lines),
                    "chars": sum(len(ln) for ln in lines),
                    "duration_seconds": round(total_audio, 2),
                    "rtf": round(rtf, 3),
                },
            )
            self._update_job(
                job_id,
                status="completed",
                completed_items=len(lines),
                current_label="Hoàn tất",
                generation_id=gen_id,
                result_meta_json=json.dumps(
                    {
                        "line_count": len(lines),
                        "duration_seconds": round(total_audio, 2),
                        "elapsed_seconds": round(elapsed, 2),
                        "rtf": round(rtf, 3),
                        "items": items_meta,
                    },
                    ensure_ascii=False,
                ),
            )
        except Exception as exc:  # noqa: BLE001
            shutil.rmtree(batch_dir, ignore_errors=True)
            zip_path.unlink(missing_ok=True)
            self._update_job(
                job_id,
                status="failed",
                current_label="Thất bại",
                error_message=str(exc),
            )
        finally:
            with self._lock:
                self._cancel_flags.pop(job_id, None)

    def start_srt_job(
        self,
        *,
        user: dict[str, Any],
        voice_row: dict[str, Any],
        cues: list[Cue],
        raw_srt: str,
        keep_timing: bool,
        gap_s: float,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        job_id = new_id("job")
        now = utc_now()
        with self.db.tx() as conn:
            conn.execute(
                """
                INSERT INTO jobs (
                    id, user_id, kind, status, total_items, completed_items,
                    current_label, created_at, updated_at
                ) VALUES (?, ?, 'srt', 'queued', ?, 0, 'Đang chờ bắt đầu...', ?, ?)
                """,
                (job_id, user["id"], len(cues), now, now),
            )
        cancel_flag = threading.Event()
        with self._lock:
            self._cancel_flags[job_id] = cancel_flag

        thread = threading.Thread(
            target=self._run_srt,
            args=(job_id, user, voice_row, cues, raw_srt, keep_timing, gap_s, params, cancel_flag),
            daemon=True,
        )
        thread.start()
        return self.db.query_one("SELECT * FROM jobs WHERE id = ?", (job_id,)) or {}

    def _run_srt(
        self,
        job_id: str,
        user: dict[str, Any],
        voice_row: dict[str, Any],
        cues: list[Cue],
        raw_srt: str,
        keep_timing: bool,
        gap_s: float,
        params: dict[str, Any],
        cancel_flag: threading.Event,
    ) -> None:
        gen_id = new_id("gen")
        wav_path = self.outputs_dir / user["id"] / f"{gen_id}.wav"
        sample_rate = int(params.get("sample_rate", 48_000))
        t_start = time.perf_counter()
        clips: list[np.ndarray] = []

        try:
            self._update_job(job_id, status="running", current_label="Đang chuẩn bị giọng nói...")
            parallel = self._parallelism()

            if parallel <= 1 or len(cues) <= 1:
                for idx, cue in enumerate(cues, start=1):
                    if cancel_flag.is_set():
                        self._update_job(
                            job_id,
                            status="cancelled",
                            current_label=f"Đã huỷ tại cue {idx}/{len(cues)}",
                        )
                        return

                    preview = cue.text[:70] + ("…" if len(cue.text) > 70 else "")
                    self._update_job(
                        job_id,
                        current_label=f"Cue {idx}/{len(cues)}: {preview}",
                    )
                    samples = self.sync.synthesize_voice(
                        voice_row,
                        cue.text,
                        sample_rate=sample_rate,
                        temperature=float(params.get("temperature", 0.8)),
                        top_k=int(params.get("top_k", 25)),
                        top_p=float(params.get("top_p", 0.95)),
                        repetition_penalty=float(params.get("repetition_penalty", 1.2)),
                        max_chars=int(params.get("max_chars", 256)),
                    )
                    clips.append(samples)
                    self._update_job(job_id, completed_items=idx)
            else:
                self._update_job(
                    job_id,
                    current_label=f"Đang đọc phụ đề song song ({min(parallel, len(cues))} luồng)...",
                )

                def _synth_cue(idx: int, cue: Cue) -> tuple[int, np.ndarray, str] | None:
                    if cancel_flag.is_set():
                        return None
                    samples = self.sync.synthesize_voice(
                        voice_row,
                        cue.text,
                        sample_rate=sample_rate,
                        temperature=float(params.get("temperature", 0.8)),
                        top_k=int(params.get("top_k", 25)),
                        top_p=float(params.get("top_p", 0.95)),
                        repetition_penalty=float(params.get("repetition_penalty", 1.2)),
                        max_chars=int(params.get("max_chars", 256)),
                    )
                    return idx, samples, cue.text

                clips_by_idx: dict[int, np.ndarray] = {}
                done_count = 0
                with ThreadPoolExecutor(max_workers=min(parallel, len(cues))) as ex:
                    futures = [
                        ex.submit(_synth_cue, idx, cue) for idx, cue in enumerate(cues, start=1)
                    ]
                    for fut in as_completed(futures):
                        res = fut.result()
                        if cancel_flag.is_set():
                            for pending in futures:
                                pending.cancel()
                            self._update_job(
                                job_id,
                                status="cancelled",
                                current_label=f"Đã huỷ ({done_count}/{len(cues)})",
                            )
                            return
                        if res is not None:
                            idx, samples, txt = res
                            clips_by_idx[idx] = samples
                            done_count += 1
                            preview = txt[:60] + ("…" if len(txt) > 60 else "")
                            self._update_job(
                                job_id,
                                completed_items=done_count,
                                current_label=f"Hoàn tất cue {done_count}/{len(cues)}: {preview}",
                            )
                clips = [clips_by_idx[idx] for idx in range(1, len(cues) + 1)]

            self._update_job(job_id, current_label="Đang ghép timeline âm thanh...")
            cues_pushed = 0
            max_shift_s = 0.0
            if keep_timing:
                track, cues_pushed, max_shift_s = lay_on_timeline(clips, cues, sample_rate)
            else:
                track = concatenate_clips(clips, sample_rate, gap_s=gap_s)

            dur = write_wav(track, wav_path, sample_rate)
            elapsed = time.perf_counter() - t_start
            speech_audio = sum(len(c) for c in clips) / float(sample_rate)
            rtf = elapsed / speech_audio if speech_audio > 0 else 0.0
            total_chars = sum(len(c.text) for c in cues)
            meta = {
                "cues_count": len(cues),
                "keep_timing": keep_timing,
                "gap_s": gap_s,
                "cues_pushed": cues_pushed,
                "max_shift_s": round(max_shift_s, 2),
            }

            with self.db.tx() as conn:
                conn.execute(
                    """
                    INSERT INTO generations (
                        id, user_id, kind, voice_id, voice_name_snapshot,
                        text_preview, input_text, params_json, audio_path, zip_path,
                        duration_seconds, elapsed_seconds, rtf, char_count,
                        sample_rate, meta_json, created_at
                    ) VALUES (?, ?, 'srt', ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        gen_id,
                        user["id"],
                        voice_row["id"],
                        voice_row["display_name"],
                        f"SRT {len(cues)} cue · {cues[0].text[:80]}",
                        raw_srt,
                        json.dumps(params, ensure_ascii=False),
                        str(wav_path),
                        round(dur, 2),
                        round(elapsed, 2),
                        round(rtf, 3),
                        total_chars,
                        sample_rate,
                        json.dumps(meta, ensure_ascii=False),
                        utc_now(),
                    ),
                )

            self.db.log_audit(
                user=user,
                action="tts.srt",
                target_type="generation",
                target_id=gen_id,
                summary=f"Đọc SRT {len(cues)} cue với giọng {voice_row['display_name']}",
                meta={
                    "cues_count": len(cues),
                    "chars": total_chars,
                    "duration_seconds": round(dur, 2),
                    "rtf": round(rtf, 3),
                    "cues_pushed": cues_pushed,
                },
            )
            self._update_job(
                job_id,
                status="completed",
                completed_items=len(cues),
                current_label="Hoàn tất",
                generation_id=gen_id,
                result_meta_json=json.dumps(
                    {
                        **meta,
                        "duration_seconds": round(dur, 2),
                        "elapsed_seconds": round(elapsed, 2),
                        "rtf": round(rtf, 3),
                    },
                    ensure_ascii=False,
                ),
            )
        except Exception as exc:  # noqa: BLE001
            wav_path.unlink(missing_ok=True)
            self._update_job(
                job_id,
                status="failed",
                current_label="Thất bại",
                error_message=str(exc),
            )
        finally:
            with self._lock:
                self._cancel_flags.pop(job_id, None)
