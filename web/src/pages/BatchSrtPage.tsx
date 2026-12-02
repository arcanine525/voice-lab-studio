import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Download,
  FileText,
  Loader2,
  Play,
  StopCircle,
  Upload,
} from "lucide-react";
import { VoicePicker } from "../components/VoicePicker";
import { usePlayer } from "../context/PlayerContext";
import { api, triggerDownload } from "../lib/api";
import { formatDateTime, formatDuration } from "../lib/format";
import type { Job, SrtCue, Voice } from "../lib/types";

const SAMPLE_BATCH = `# Mỗi dòng tạo thành một file .wav riêng (dòng bắt đầu bằng # bị bỏ qua)
Xin chào! Đây là bản đọc thử nghiệm thứ nhất trong chế độ Batch.
Hôm nay thời tiết Sài Gòn nắng đẹp, thích hợp đi uống cà phê.
[cười] Đọc trộn tiếng Anh như Docker Compose và FastAPI nghe cũng rất tự nhiên.`;

const SAMPLE_SRT = `1
00:00:00,000 --> 00:00:02,800
Xin chào các bạn, chào mừng đến với Voice Lab Studio.

2
00:00:03,200 --> 00:00:06,500
Công cụ hỗ trợ đọc phụ đề tiếng Việt khớp timestamp tự động.

3
00:00:07,000 --> 00:00:10,200
Nếu một câu đọc dài hơn khung giờ, hệ thống sẽ tự đẩy câu sau để không bị chồng tiếng.`;

export function BatchSrtPage() {
  const { playTrack } = usePlayer();

  const [mode, setMode] = useState<"batch" | "srt">("batch");
  const [voices, setVoices] = useState<Voice[]>([]);
  const [loadingVoices, setLoadingVoices] = useState(true);
  const [selectedVoiceId, setSelectedVoiceId] = useState<string | null>(null);

  const [temperature, setTemperature] = useState(0.8);
  const [sampleRate, setSampleRate] = useState(48000);

  // Batch state
  const [batchText, setBatchText] = useState(SAMPLE_BATCH);

  // SRT state
  const [srtText, setSrtText] = useState(SAMPLE_SRT);
  const [srtCues, setSrtCues] = useState<SrtCue[]>([]);
  const [parsingSrt, setParsingSrt] = useState(false);
  const [keepTiming, setKeepTiming] = useState(true);
  const [gapS, setGapS] = useState(0.5);

  // Jobs list
  const [jobs, setJobs] = useState<Job[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const [vRes, jRes] = await Promise.all([api.listVoices(), api.listJobs(15)]);
        if (!active) return;
        setVoices(vRes.voices);
        const def = vRes.voices.find((v) => v.is_default) ?? vRes.voices[0];
        if (def) setSelectedVoiceId(def.id);
        setJobs(jRes.jobs);
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : "Không tải được dữ liệu.");
      } finally {
        if (active) setLoadingVoices(false);
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  // Poll jobs when any job is queued or running
  const hasActiveJob = jobs.some((j) => j.status === "queued" || j.status === "running");
  useEffect(() => {
    if (!hasActiveJob) return;
    const id = window.setInterval(async () => {
      try {
        const res = await api.listJobs(15);
        setJobs(res.jobs);
      } catch {
        // ignore transient poll error
      }
    }, 1200);
    return () => window.clearInterval(id);
  }, [hasActiveJob]);

  // Parse SRT preview when switching to SRT or editing
  const runParseSrt = useCallback(async (content: string) => {
    if (!content.trim()) {
      setSrtCues([]);
      return;
    }
    setParsingSrt(true);
    try {
      const res = await api.parseSrt(content);
      setSrtCues(res.cues);
    } catch {
      setSrtCues([]);
    } finally {
      setParsingSrt(false);
    }
  }, []);

  useEffect(() => {
    if (mode !== "srt") return;
    const timer = window.setTimeout(() => void runParseSrt(srtText), 300);
    return () => window.clearTimeout(timer);
  }, [mode, srtText, runParseSrt]);

  const batchValidLines = batchText
    .split(/\r?\n/)
    .map((ln) => ln.trim())
    .filter((ln) => ln && !ln.startsWith("#"));

  const handleUploadTextFile = async (
    file: File | undefined,
    setter: (val: string) => void,
  ) => {
    if (!file) return;
    const content = await file.text();
    setter(content);
  };

  const handleStartBatch = async () => {
    setError(null);
    setSubmitting(true);
    try {
      const res = await api.createBatchJob({
        text: batchText,
        voice_id: selectedVoiceId,
        sample_rate: sampleRate,
        temperature,
        top_k: 25,
        top_p: 0.95,
        repetition_penalty: 1.2,
        max_chars: 256,
      });
      setJobs((prev) => [res.job, ...prev]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Không thể khởi chạy tác vụ Batch.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleStartSrt = async () => {
    setError(null);
    setSubmitting(true);
    try {
      const res = await api.createSrtJob({
        srt_text: srtText,
        voice_id: selectedVoiceId,
        keep_timing: keepTiming,
        gap_s: gapS,
        sample_rate: sampleRate,
        temperature,
        top_k: 25,
        top_p: 0.95,
        repetition_penalty: 1.2,
        max_chars: 256,
      });
      setJobs((prev) => [res.job, ...prev]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Không thể khởi chạy tác vụ SRT.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleCancelJob = async (jobId: string) => {
    try {
      const res = await api.cancelJob(jobId);
      setJobs((prev) => prev.map((j) => (j.id === jobId ? res.job : j)));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Huỷ tác vụ thất bại.");
    }
  };

  return (
    <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
      {/* Main input column */}
      <div className="space-y-4 xl:col-span-8">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="inline-flex rounded-md border bg-surface p-1">
            <button
              type="button"
              onClick={() => setMode("batch")}
              className="rounded px-3 py-1.5 text-xs font-medium transition-colors"
              style={
                mode === "batch"
                  ? { backgroundColor: "var(--accent-soft)", color: "var(--accent)" }
                  : { color: "var(--text-muted)" }
              }
            >
              Batch nhiều dòng (.txt)
            </button>
            <button
              type="button"
              onClick={() => setMode("srt")}
              className="rounded px-3 py-1.5 text-xs font-medium transition-colors"
              style={
                mode === "srt"
                  ? { backgroundColor: "var(--accent-soft)", color: "var(--accent)" }
                  : { color: "var(--text-muted)" }
              }
            >
              Đọc phụ đề (.srt)
            </button>
          </div>

          <label className="flex cursor-pointer items-center gap-1.5 rounded-md border bg-surface px-3 py-1.5 text-xs font-medium text-primary hover:bg-elevated">
            <Upload className="h-3.5 w-3.5 text-muted" />
            {mode === "batch" ? "Tải file .txt" : "Tải file .srt"}
            <input
              type="file"
              accept={mode === "batch" ? ".txt,text/plain" : ".srt,text/plain"}
              className="hidden"
              onChange={(e) =>
                void handleUploadTextFile(
                  e.target.files?.[0],
                  mode === "batch" ? setBatchText : setSrtText,
                )
              }
            />
          </label>
        </div>

        {mode === "batch" ? (
          <div className="rounded-lg border bg-surface">
            <div className="flex items-center justify-between border-b px-4 py-2.5 text-xs text-muted">
              <span>Mỗi dòng tạo thành 1 file .wav riêng và đóng gói .zip</span>
              <span className="font-mono-num text-primary">{batchValidLines.length} dòng hợp lệ</span>
            </div>
            <textarea
              rows={10}
              value={batchText}
              onChange={(e) => setBatchText(e.target.value)}
              placeholder="Nhập mỗi câu một dòng..."
              className="block w-full resize-y bg-transparent px-4 py-3 text-sm leading-relaxed text-primary placeholder:text-subtle focus:outline-none"
            />
            <div className="flex items-center justify-between border-t px-4 py-3">
              <span className="text-xs text-muted">
                Chạy nền — bạn có thể chuyển trang hoặc huỷ giữa chừng.
              </span>
              <button
                type="button"
                onClick={() => void handleStartBatch()}
                disabled={submitting || batchValidLines.length === 0}
                className="flex items-center gap-2 rounded-md px-4 py-2 text-xs font-medium text-white disabled:opacity-50"
                style={{ backgroundColor: "var(--accent)" }}
              >
                {submitting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
                Tạo Batch ({batchValidLines.length} file)
              </button>
            </div>
          </div>
        ) : (
          <div className="space-y-4">
            <div className="rounded-lg border bg-surface">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2.5 text-xs text-muted">
                <span>Nội dung phụ đề định dạng SubRip (.srt)</span>
                <span className="font-mono-num text-primary">
                  {parsingSrt ? "Đang phân tích..." : `${srtCues.length} cue hợp lệ`}
                </span>
              </div>
              <textarea
                rows={8}
                value={srtText}
                onChange={(e) => setSrtText(e.target.value)}
                placeholder="Dán nội dung file .srt hoặc bấm 'Tải file .srt'..."
                className="font-mono-num block w-full resize-y bg-transparent px-4 py-3 text-xs leading-relaxed text-primary placeholder:text-subtle focus:outline-none"
              />
              <div className="flex flex-wrap items-center justify-between gap-3 border-t px-4 py-3">
                <div className="flex flex-wrap items-center gap-4 text-xs">
                  <label className="flex cursor-pointer items-center gap-2 text-primary">
                    <input
                      type="radio"
                      checked={keepTiming}
                      onChange={() => setKeepTiming(true)}
                      className="accent-orange-500"
                    />
                    Giữ đúng timeline SRT (tự đẩy tránh chồng tiếng)
                  </label>
                  <label className="flex cursor-pointer items-center gap-2 text-primary">
                    <input
                      type="radio"
                      checked={!keepTiming}
                      onChange={() => setKeepTiming(false)}
                      className="accent-orange-500"
                    />
                    Đọc nối tiếp
                  </label>
                  {!keepTiming ? (
                    <div className="flex items-center gap-1.5 text-muted">
                      <span>Nghỉ:</span>
                      <input
                        type="number"
                        min={0}
                        max={5}
                        step={0.1}
                        value={gapS}
                        onChange={(e) => setGapS(Number(e.target.value))}
                        className="font-mono-num w-16 rounded border bg-elevated px-2 py-0.5 text-xs text-primary"
                      />
                      <span>giây</span>
                    </div>
                  ) : null}
                </div>

                <button
                  type="button"
                  onClick={() => void handleStartSrt()}
                  disabled={submitting || srtCues.length === 0}
                  className="flex items-center gap-2 rounded-md px-4 py-2 text-xs font-medium text-white disabled:opacity-50"
                  style={{ backgroundColor: "var(--accent)" }}
                >
                  {submitting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
                  Tạo Audio từ SRT ({srtCues.length} cue)
                </button>
              </div>
            </div>

            {/* Cue preview table */}
            {srtCues.length > 0 ? (
              <div className="max-h-[260px] overflow-y-auto rounded-lg border bg-surface">
                <table className="w-full text-left text-xs">
                  <thead className="sticky top-0 border-b bg-elevated text-[11px] font-medium text-muted">
                    <tr>
                      <th className="w-10 px-3 py-2">#</th>
                      <th className="w-44 px-3 py-2">Timeline</th>
                      <th className="px-3 py-2">Nội dung</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y">
                    {srtCues.map((c) => (
                      <tr key={c.index}>
                        <td className="font-mono-num px-3 py-2 text-muted">{c.index}</td>
                        <td className="font-mono-num px-3 py-2 text-[11px] text-muted">
                          {c.start_str} → {c.end_str}
                        </td>
                        <td className="px-3 py-2 text-primary">{c.text}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : null}
          </div>
        )}

        {error ? (
          <div
            className="flex items-center gap-2 rounded-md p-3 text-xs"
            style={{ backgroundColor: "var(--danger-soft)", color: "var(--danger)" }}
          >
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        ) : null}

        {/* Active & recent async jobs */}
        <section className="rounded-lg border bg-surface">
          <div className="border-b px-4 py-3">
            <h2 className="text-sm font-semibold text-primary">Tiến độ &amp; Tác vụ gần đây</h2>
          </div>

          {jobs.length === 0 ? (
            <div className="p-6 text-center text-xs text-muted">
              Chưa có tác vụ Batch hoặc SRT nào. Tác vụ chạy nền sẽ hiển thị tiến độ tại đây.
            </div>
          ) : (
            <div className="divide-y">
              {jobs.map((job) => {
                const pct =
                  job.total_items > 0
                    ? Math.round((job.completed_items / job.total_items) * 100)
                    : 0;
                const active = job.status === "queued" || job.status === "running";
                return (
                  <div key={job.id} className="space-y-2.5 px-4 py-3.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <FileText className="h-4 w-4 text-muted" />
                        <span className="text-xs font-semibold uppercase text-primary">
                          {job.kind === "batch" ? "Batch TTS" : "SRT Dubbing"}
                        </span>
                        <span className="font-mono-num text-xs text-muted">
                          {job.completed_items}/{job.total_items}
                        </span>
                        <span className="text-[11px] text-subtle">
                          · {formatDateTime(job.created_at)}
                        </span>
                      </div>

                      <div className="flex items-center gap-2">
                        {active ? (
                          <button
                            type="button"
                            onClick={() => void handleCancelJob(job.id)}
                            className="flex items-center gap-1 rounded border px-2 py-1 text-xs font-medium"
                            style={{ color: "var(--danger)" }}
                          >
                            <StopCircle className="h-3.5 w-3.5" />
                            Huỷ
                          </button>
                        ) : job.status === "completed" && job.generation_id ? (
                          <>
                            <button
                              type="button"
                              onClick={() =>
                                playTrack({
                                  id: job.generation_id!,
                                  title:
                                    job.kind === "srt"
                                      ? `SRT (${job.total_items} cue)`
                                      : `Batch dòng #1 (${job.total_items} file)`,
                                  subtitle: `Thời lượng ${formatDuration(job.result_meta.duration_seconds)}`,
                                  audioEndpoint: `/api/history/${job.generation_id}/audio`,
                                  downloadFilename: `${job.generation_id}.wav`,
                                  durationSeconds: job.result_meta.duration_seconds,
                                  rtf: job.result_meta.rtf,
                                })
                              }
                              className="flex items-center gap-1 rounded border bg-elevated px-2.5 py-1 text-xs font-medium text-primary hover:bg-canvas"
                            >
                              <Play className="h-3 w-3" />
                              Nghe
                            </button>
                            <button
                              type="button"
                              onClick={() =>
                                void triggerDownload(
                                  job.kind === "batch"
                                    ? `/api/history/${job.generation_id}/zip`
                                    : `/api/history/${job.generation_id}/audio`,
                                  job.kind === "batch"
                                    ? `${job.generation_id}.zip`
                                    : `${job.generation_id}.wav`,
                                )
                              }
                              className="flex items-center gap-1 rounded border px-2.5 py-1 text-xs font-medium text-primary hover:bg-elevated"
                            >
                              <Download className="h-3 w-3" />
                              {job.kind === "batch" ? "Tải .zip" : "Tải .wav"}
                            </button>
                          </>
                        ) : null}
                      </div>
                    </div>

                    {/* Progress bar */}
                    {active ? (
                      <div className="space-y-1">
                        <div className="h-1.5 w-full overflow-hidden rounded-full bg-elevated">
                          <div
                            className="h-full transition-all duration-200"
                            style={{ width: `${Math.max(4, pct)}%`, backgroundColor: "var(--accent)" }}
                          />
                        </div>
                        <div className="truncate text-xs text-muted">{job.current_label}</div>
                      </div>
                    ) : job.status === "completed" ? (
                      <div className="flex flex-wrap items-center gap-3 text-xs text-muted">
                        <span
                          className="inline-flex items-center gap-1 font-medium"
                          style={{ color: "var(--success)" }}
                        >
                          <CheckCircle2 className="h-3.5 w-3.5" />
                          Hoàn tất
                        </span>
                        {job.result_meta.duration_seconds ? (
                          <span className="font-mono-num">
                            Tổng audio: {formatDuration(job.result_meta.duration_seconds)}
                          </span>
                        ) : null}
                        {job.result_meta.rtf ? (
                          <span className="font-mono-num">RTF {job.result_meta.rtf.toFixed(2)}</span>
                        ) : null}
                        {job.kind === "srt" && (job.result_meta.cues_pushed ?? 0) > 0 ? (
                          <span style={{ color: "var(--warn)" }}>
                            Đã đẩy {job.result_meta.cues_pushed} cue (tối đa +
                            {job.result_meta.max_shift_s}s) để tránh chồng tiếng
                          </span>
                        ) : null}
                      </div>
                    ) : job.status === "cancelled" ? (
                      <div className="text-xs text-muted">{job.current_label || "Đã huỷ."}</div>
                    ) : (
                      <div className="text-xs" style={{ color: "var(--danger)" }}>
                        Lỗi: {job.error_message || "Không xác định"}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </section>
      </div>

      {/* Right column: Voice & parameters */}
      <div className="space-y-4 xl:col-span-4">
        <section className="rounded-lg border bg-surface p-4">
          <h2 className="mb-3 text-sm font-semibold text-primary">Giọng đọc cho tác vụ</h2>
          <VoicePicker
            voices={voices}
            selectedId={selectedVoiceId}
            onSelect={setSelectedVoiceId}
            loading={loadingVoices}
            compact
          />
        </section>

        <section className="space-y-4 rounded-lg border bg-surface p-4">
          <h2 className="text-sm font-semibold text-primary">Cấu hình âm thanh</h2>
          <div>
            <div className="mb-1 flex items-center justify-between text-xs">
              <span className="text-muted">Temperature</span>
              <span className="font-mono-num text-primary">{temperature.toFixed(2)}</span>
            </div>
            <input
              type="range"
              min={0.1}
              max={1.5}
              step={0.05}
              value={temperature}
              onChange={(e) => setTemperature(Number(e.target.value))}
              className="studio-range"
            />
          </div>
          <div>
            <label className="mb-1.5 block text-xs text-muted">Sample Rate</label>
            <div className="grid grid-cols-4 gap-1.5">
              {[48000, 24000, 16000, 8000].map((sr) => (
                <button
                  key={sr}
                  type="button"
                  onClick={() => setSampleRate(sr)}
                  className="font-mono-num rounded-md border py-1.5 text-xs font-medium"
                  style={
                    sampleRate === sr
                      ? {
                          backgroundColor: "var(--accent-soft)",
                          borderColor: "var(--accent)",
                          color: "var(--accent)",
                        }
                      : { backgroundColor: "var(--bg-elevated)", color: "var(--text-muted)" }
                  }
                >
                  {sr / 1000}k
                </button>
              ))}
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}
