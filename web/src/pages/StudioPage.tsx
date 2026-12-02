import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  ChevronDown,
  ChevronRight,
  Download,
  FileUp,
  Loader2,
  Mic,
  Play,
  Sparkles,
  Upload,
} from "lucide-react";
import { MicRecorder } from "../components/MicRecorder";
import { VoicePicker } from "../components/VoicePicker";
import { useAuth } from "../context/AuthContext";
import { usePlayer } from "../context/PlayerContext";
import { api, triggerDownload } from "../lib/api";
import { formatDuration, formatNumber } from "../lib/format";
import type { Generation, Voice } from "../lib/types";
import { decodeAudioDuration } from "../lib/wav";

const EMOTION_CUES = [
  { tag: "[cười]", label: "Cười" },
  { tag: "[thở dài]", label: "Thở dài" },
  { tag: "[hắng giọng]", label: "Hắng giọng" },
];

const SAMPLE_PROMPTS = [
  "Xin chào! Đây là Voice Lab Studio chạy trên mô hình VieNeu-TTS v3 Turbo chất lượng 48 kilohertz.",
  "Sáng nay team mình deploy bản mới lên production, nhưng microservice payment bị timeout. [thở dài] Kiểm tra log thì thấy connection pool PostgreSQL bị full.",
  "[cười] Trời ơi, nghe tự nhiên ghê luôn! Hôm nay trời Sài Gòn nắng đẹp, rất hợp để đi uống cà phê và đọc sách.",
];

const SAMPLE_RATES = [48000, 24000, 16000, 8000];

export function StudioPage() {
  const { user } = useAuth();
  const { playTrack, draft, setDraft } = usePlayer();
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  const [voices, setVoices] = useState<Voice[]>([]);
  const [loadingVoices, setLoadingVoices] = useState(true);
  const [selectedVoiceId, setSelectedVoiceId] = useState<string | null>(null);

  const [mode, setMode] = useState<"library" | "temp_clone">("library");
  const [text, setText] = useState(SAMPLE_PROMPTS[0]);
  const [temperature, setTemperature] = useState(0.8);
  const [sampleRate, setSampleRate] = useState(48000);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [topK, setTopK] = useState(25);
  const [topP, setTopP] = useState(0.95);
  const [repetitionPenalty, setRepetitionPenalty] = useState(1.2);
  const [maxChars, setMaxChars] = useState(256);

  // One-off temp clone state
  const [tempSource, setTempSource] = useState<"upload" | "mic">("upload");
  const [tempFile, setTempFile] = useState<File | null>(null);
  const [tempDuration, setTempDuration] = useState<number | null>(null);
  const [tempDenoise, setTempDenoise] = useState(true);

  const [generating, setGenerating] = useState(false);
  const [elapsedSec, setElapsedSec] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [lastResult, setLastResult] = useState<Generation | null>(null);

  // Load voices
  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const res = await api.listVoices();
        if (!active) return;
        setVoices(res.voices);
        setSelectedVoiceId((prev) => {
          if (prev && res.voices.some((v) => v.id === prev)) return prev;
          const def = res.voices.find((v) => v.is_default) ?? res.voices[0];
          return def ? def.id : null;
        });
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : "Không tải được danh sách giọng.");
      } finally {
        if (active) setLoadingVoices(false);
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  // Apply draft passed from History or Voices page
  useEffect(() => {
    if (!draft) return;
    if (draft.text) setText(draft.text);
    if (draft.voiceId) {
      setMode("library");
      setSelectedVoiceId(draft.voiceId);
    }
    if (draft.temperature !== undefined) setTemperature(draft.temperature);
    if (draft.sampleRate !== undefined) setSampleRate(draft.sampleRate);
    setDraft(null);
  }, [draft, setDraft]);

  // Live timer while generating
  useEffect(() => {
    if (!generating) {
      setElapsedSec(0);
      return;
    }
    const start = performance.now();
    const id = window.setInterval(() => {
      setElapsedSec((performance.now() - start) / 1000);
    }, 100);
    return () => window.clearInterval(id);
  }, [generating]);

  const insertCue = (tag: string) => {
    const el = textareaRef.current;
    if (!el) {
      setText((prev) => `${prev}${prev.endsWith(" ") || !prev ? "" : " "}${tag} `);
      return;
    }
    const start = el.selectionStart ?? text.length;
    const end = el.selectionEnd ?? text.length;
    const prefix = text.slice(0, start);
    const suffix = text.slice(end);
    const padBefore = prefix && !prefix.endsWith(" ") && !prefix.endsWith("\n") ? " " : "";
    const padAfter = suffix && !suffix.startsWith(" ") ? " " : " ";
    const next = `${prefix}${padBefore}${tag}${padAfter}${suffix}`;
    setText(next);
    const cursor = start + padBefore.length + tag.length + padAfter.length;
    requestAnimationFrame(() => {
      el.focus();
      el.setSelectionRange(cursor, cursor);
    });
  };

  const handleTempFileSelect = async (file: File | null) => {
    setTempFile(file);
    if (file) {
      const dur = await decodeAudioDuration(file);
      setTempDuration(dur);
    } else {
      setTempDuration(null);
    }
  };

  const maxAllowedChars = user?.max_chars_per_request ?? 5000;
  const charCount = text.trim().length;
  const overLimit = charCount > maxAllowedChars;

  const handleSynthesize = useCallback(async () => {
    if (generating || charCount === 0 || overLimit) return;
    setError(null);
    setGenerating(true);
    try {
      let gen: Generation;
      if (mode === "library") {
        const res = await api.synthesize({
          text: text.trim(),
          voice_id: selectedVoiceId,
          sample_rate: sampleRate,
          temperature,
          top_k: topK,
          top_p: topP,
          repetition_penalty: repetitionPenalty,
          max_chars: maxChars,
        });
        gen = res.generation;
      } else {
        if (!tempFile) {
          setError("Vui lòng tải lên hoặc ghi âm một file mẫu 3–8 giây trước khi tạo.");
          setGenerating(false);
          return;
        }
        const fd = new FormData();
        fd.append("text", text.trim());
        fd.append("denoise", tempDenoise ? "true" : "false");
        fd.append("sample_rate", String(sampleRate));
        fd.append("temperature", String(temperature));
        fd.append("top_k", String(topK));
        fd.append("top_p", String(topP));
        fd.append("repetition_penalty", String(repetitionPenalty));
        fd.append("max_chars", String(maxChars));
        fd.append("file", tempFile);
        const res = await api.tempClone(fd);
        gen = res.generation;
      }

      setLastResult(gen);
      playTrack({
        id: gen.id,
        title: gen.text_preview,
        subtitle: gen.voice_name,
        audioEndpoint: `/api/history/${gen.id}/audio`,
        downloadFilename: `${gen.id}.wav`,
        durationSeconds: gen.duration_seconds,
        rtf: gen.rtf,
        sampleRate: gen.sample_rate,
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Tạo âm thanh thất bại.");
    } finally {
      setGenerating(false);
    }
  }, [
    generating,
    charCount,
    overLimit,
    mode,
    text,
    selectedVoiceId,
    sampleRate,
    temperature,
    topK,
    topP,
    repetitionPenalty,
    maxChars,
    tempFile,
    tempDenoise,
    playTrack,
  ]);

  const selectedVoice = voices.find((v) => v.id === selectedVoiceId) ?? null;

  return (
    <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
      {/* Left column: Script editor & result */}
      <div className="space-y-4 xl:col-span-8">
        {/* Mode selector */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="inline-flex rounded-md border bg-surface p-1">
            <button
              type="button"
              onClick={() => setMode("library")}
              className="rounded px-3 py-1.5 text-xs font-medium transition-colors"
              style={
                mode === "library"
                  ? { backgroundColor: "var(--accent-soft)", color: "var(--accent)" }
                  : { color: "var(--text-muted)" }
              }
            >
              Dùng giọng từ thư viện
            </button>
            <button
              type="button"
              onClick={() => setMode("temp_clone")}
              className="rounded px-3 py-1.5 text-xs font-medium transition-colors"
              style={
                mode === "temp_clone"
                  ? { backgroundColor: "var(--accent-soft)", color: "var(--accent)" }
                  : { color: "var(--text-muted)" }
              }
            >
              Clone tạm 1 lần (--ref)
            </button>
          </div>

          <div className="flex items-center gap-1.5">
            <span className="text-xs text-subtle">Mẫu nhanh:</span>
            {SAMPLE_PROMPTS.map((sample, idx) => (
              <button
                key={idx}
                type="button"
                onClick={() => setText(sample)}
                className="rounded border bg-surface px-2 py-1 text-xs text-muted transition-colors hover:bg-elevated hover:text-primary"
              >
                Mẫu {idx + 1}
              </button>
            ))}
          </div>
        </div>

        {/* One-off temp clone panel */}
        {mode === "temp_clone" ? (
          <div className="rounded-lg border bg-surface p-4">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-semibold text-primary">
                  Âm thanh mẫu cho lần đọc này (không lưu vào thư viện)
                </h2>
                <p className="text-xs text-muted">
                  Tải lên file 3–8 giây (.wav, .mp3, .m4a, .flac, .ogg) hoặc ghi âm trực tiếp.
                </p>
              </div>
              <div className="inline-flex rounded-md bg-elevated p-0.5 text-xs">
                <button
                  type="button"
                  onClick={() => setTempSource("upload")}
                  className="flex items-center gap-1 rounded px-2.5 py-1 font-medium"
                  style={
                    tempSource === "upload"
                      ? { backgroundColor: "var(--bg-surface)", color: "var(--text-primary)" }
                      : { color: "var(--text-muted)" }
                  }
                >
                  <Upload className="h-3.5 w-3.5" />
                  Tải file
                </button>
                <button
                  type="button"
                  onClick={() => setTempSource("mic")}
                  className="flex items-center gap-1 rounded px-2.5 py-1 font-medium"
                  style={
                    tempSource === "mic"
                      ? { backgroundColor: "var(--bg-surface)", color: "var(--text-primary)" }
                      : { color: "var(--text-muted)" }
                  }
                >
                  <Mic className="h-3.5 w-3.5" />
                  Ghi âm
                </button>
              </div>
            </div>

            {tempSource === "upload" ? (
              <label className="flex cursor-pointer flex-col items-center justify-center rounded-md border border-dashed bg-elevated px-4 py-5 text-center transition-colors hover:border-strong">
                <FileUp className="mb-2 h-5 w-5 text-muted" />
                {tempFile ? (
                  <div className="text-xs">
                    <span className="font-medium text-primary">{tempFile.name}</span>
                    {tempDuration !== null ? (
                      <span className="font-mono-num ml-2 text-muted">
                        ({tempDuration.toFixed(1)}s)
                      </span>
                    ) : null}
                  </div>
                ) : (
                  <div className="text-xs text-muted">
                    Chọn file âm thanh 3–8 giây (tối đa 20 MB)
                  </div>
                )}
                <input
                  type="file"
                  accept=".wav,.mp3,.flac,.ogg,.m4a,audio/*"
                  className="hidden"
                  onChange={(e) => void handleTempFileSelect(e.target.files?.[0] ?? null)}
                />
              </label>
            ) : (
              <MicRecorder
                recordedFile={tempFile}
                recordedDuration={tempDuration}
                onRecorded={(file, dur) => {
                  setTempFile(file);
                  setTempDuration(dur);
                }}
                onClear={() => {
                  setTempFile(null);
                  setTempDuration(null);
                }}
              />
            )}

            <label className="mt-3 inline-flex cursor-pointer items-center gap-2 text-xs text-muted">
              <input
                type="checkbox"
                checked={tempDenoise}
                onChange={(e) => setTempDenoise(e.target.checked)}
                className="rounded accent-orange-500"
              />
              Lọc nhiễu nền tự động (denoise) trước khi trích xuất đặc trưng giọng
            </label>
          </div>
        ) : null}

        {/* Script editor surface */}
        <div className="rounded-lg border bg-surface">
          {/* Toolbar */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2.5">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-xs text-muted">Chèn cảm xúc:</span>
              {EMOTION_CUES.map((cue) => (
                <button
                  key={cue.tag}
                  type="button"
                  onClick={() => insertCue(cue.tag)}
                  className="font-mono-num rounded border bg-elevated px-2 py-0.5 text-[11px] text-primary transition-colors hover:border-strong"
                  title={`Chèn ${cue.tag} (${cue.label}) vào vị trí con trỏ`}
                >
                  {cue.tag}
                </button>
              ))}
            </div>
            <div
              className="font-mono-num text-xs"
              style={{ color: overLimit ? "var(--danger)" : "var(--text-muted)" }}
            >
              {formatNumber(charCount)} / {formatNumber(maxAllowedChars)} ký tự
            </div>
          </div>

          <textarea
            ref={textareaRef}
            rows={10}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
                e.preventDefault();
                void handleSynthesize();
              }
            }}
            placeholder="Nhập văn bản tiếng Việt hoặc trộn tiếng Anh cần chuyển thành giọng nói..."
            className="block w-full resize-y bg-transparent px-4 py-3.5 text-[15px] leading-relaxed text-primary placeholder:text-subtle focus:outline-none"
          />

          <div className="flex flex-wrap items-center justify-between gap-3 border-t px-4 py-3">
            <div className="text-xs text-muted">
              {mode === "library" ? (
                selectedVoice ? (
                  <>
                    Giọng đang chọn:{" "}
                    <span className="font-medium text-primary">{selectedVoice.display_name}</span>
                  </>
                ) : (
                  "Chưa chọn giọng"
                )
              ) : (
                <>
                  Chế độ <span className="font-medium text-primary">Clone tạm 1 lần</span>
                </>
              )}
              <span className="ml-3 hidden text-subtle sm:inline">⌘/Ctrl + Enter để tạo nhanh</span>
            </div>

            <button
              type="button"
              onClick={() => void handleSynthesize()}
              disabled={generating || charCount === 0 || overLimit}
              className="flex items-center gap-2 rounded-md px-4 py-2 text-sm font-medium text-white transition-opacity hover:opacity-95 disabled:opacity-50"
              style={{ backgroundColor: "var(--accent)" }}
            >
              {generating ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" />
                  <span className="font-mono-num">Đang tạo... {elapsedSec.toFixed(1)}s</span>
                </>
              ) : (
                <>
                  <Sparkles className="h-4 w-4" />
                  Tạo âm thanh
                </>
              )}
            </button>
          </div>
        </div>

        {/* Error banner */}
        {error ? (
          <div
            className="flex items-start gap-2.5 rounded-lg border p-3.5 text-xs"
            style={{
              backgroundColor: "var(--danger-soft)",
              borderColor: "transparent",
              color: "var(--danger)",
            }}
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
            <div>{error}</div>
          </div>
        ) : null}

        {/* Latest synthesis result summary */}
        {lastResult ? (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border bg-surface px-4 py-3">
            <div className="min-w-0 flex-1">
              <div className="truncate text-sm font-medium text-primary">
                Vừa tạo xong · {lastResult.voice_name}
              </div>
              <div className="font-mono-num mt-0.5 flex flex-wrap items-center gap-3 text-xs text-muted">
                <span>Thời lượng: {formatDuration(lastResult.duration_seconds)}</span>
                <span>Xử lý: {lastResult.elapsed_seconds.toFixed(2)}s</span>
                <span>RTF: {lastResult.rtf.toFixed(2)}</span>
                <span>{Math.round(lastResult.sample_rate / 1000)} kHz</span>
              </div>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() =>
                  playTrack({
                    id: lastResult.id,
                    title: lastResult.text_preview,
                    subtitle: lastResult.voice_name,
                    audioEndpoint: `/api/history/${lastResult.id}/audio`,
                    downloadFilename: `${lastResult.id}.wav`,
                    durationSeconds: lastResult.duration_seconds,
                    rtf: lastResult.rtf,
                    sampleRate: lastResult.sample_rate,
                  })
                }
                className="flex items-center gap-1.5 rounded-md border bg-elevated px-3 py-1.5 text-xs font-medium text-primary hover:bg-canvas"
              >
                <Play className="h-3.5 w-3.5" />
                Nghe lại
              </button>
              <button
                type="button"
                onClick={() =>
                  void triggerDownload(`/api/history/${lastResult.id}/audio`, `${lastResult.id}.wav`)
                }
                className="flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium text-primary hover:bg-elevated"
              >
                <Download className="h-3.5 w-3.5" />
                Tải .wav
              </button>
            </div>
          </div>
        ) : null}
      </div>

      {/* Right column: Voice selector & synthesis controls */}
      <div className="space-y-4 xl:col-span-4">
        {mode === "library" ? (
          <section className="rounded-lg border bg-surface p-4">
            <h2 className="mb-3 text-sm font-semibold text-primary">Chọn giọng đọc</h2>
            <VoicePicker
              voices={voices}
              selectedId={selectedVoiceId}
              onSelect={setSelectedVoiceId}
              loading={loadingVoices}
            />
          </section>
        ) : null}

        <section className="rounded-lg border bg-surface p-4">
          <h2 className="mb-3.5 text-sm font-semibold text-primary">Tham số tổng hợp</h2>

          <div className="space-y-4">
            {/* Temperature */}
            <div>
              <div className="mb-1.5 flex items-center justify-between text-xs">
                <label htmlFor="temp-range" className="font-medium text-muted">
                  Temperature
                </label>
                <span className="font-mono-num text-primary">{temperature.toFixed(2)}</span>
              </div>
              <input
                id="temp-range"
                type="range"
                min={0.1}
                max={1.5}
                step={0.05}
                value={temperature}
                onChange={(e) => setTemperature(Number(e.target.value))}
                className="studio-range"
              />
              <p className="mt-1 text-[11px] text-subtle">
                0.8 là mức ổn định nhất; tăng cao hơn giọng biểu cảm hơn nhưng dễ dao động.
              </p>
            </div>

            {/* Sample rate */}
            <div>
              <label className="mb-1.5 block text-xs font-medium text-muted">Sample Rate</label>
              <div className="grid grid-cols-4 gap-1.5">
                {SAMPLE_RATES.map((sr) => (
                  <button
                    key={sr}
                    type="button"
                    onClick={() => setSampleRate(sr)}
                    className="font-mono-num rounded-md border py-1.5 text-xs font-medium transition-colors"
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

            {/* Collapsible advanced sampling */}
            <div className="border-t pt-3">
              <button
                type="button"
                onClick={() => setShowAdvanced((v) => !v)}
                className="flex w-full items-center justify-between text-xs font-medium text-muted hover:text-primary"
              >
                <span>Tuỳ chọn nâng cao (Sampling)</span>
                {showAdvanced ? (
                  <ChevronDown className="h-4 w-4" />
                ) : (
                  <ChevronRight className="h-4 w-4" />
                )}
              </button>

              {showAdvanced ? (
                <div className="mt-3 grid grid-cols-2 gap-3">
                  <div>
                    <label className="mb-1 block text-[11px] text-muted">top_k</label>
                    <input
                      type="number"
                      min={1}
                      max={200}
                      value={topK}
                      onChange={(e) => setTopK(Number(e.target.value))}
                      className="font-mono-num w-full rounded-md border bg-elevated px-2.5 py-1.5 text-xs text-primary"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-[11px] text-muted">top_p</label>
                    <input
                      type="number"
                      min={0.1}
                      max={1}
                      step={0.05}
                      value={topP}
                      onChange={(e) => setTopP(Number(e.target.value))}
                      className="font-mono-num w-full rounded-md border bg-elevated px-2.5 py-1.5 text-xs text-primary"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-[11px] text-muted">repetition_penalty</label>
                    <input
                      type="number"
                      min={1}
                      max={2}
                      step={0.05}
                      value={repetitionPenalty}
                      onChange={(e) => setRepetitionPenalty(Number(e.target.value))}
                      className="font-mono-num w-full rounded-md border bg-elevated px-2.5 py-1.5 text-xs text-primary"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-[11px] text-muted">max_chars / chunk</label>
                    <input
                      type="number"
                      min={64}
                      max={1024}
                      step={32}
                      value={maxChars}
                      onChange={(e) => setMaxChars(Number(e.target.value))}
                      className="font-mono-num w-full rounded-md border bg-elevated px-2.5 py-1.5 text-xs text-primary"
                    />
                  </div>
                </div>
              ) : null}
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}
