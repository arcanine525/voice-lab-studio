import { useEffect, useRef, useState } from "react";
import { Mic, RotateCcw, Square } from "lucide-react";
import { encodeMonoWav } from "../lib/wav";

interface MicRecorderProps {
  onRecorded: (file: File, durationSeconds: number) => void;
  recordedFile: File | null;
  recordedDuration: number | null;
  onClear: () => void;
}

export function MicRecorder({
  onRecorded,
  recordedFile,
  recordedDuration,
  onClear,
}: MicRecorderProps) {
  const [recording, setRecording] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [level, setLevel] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);

  const streamRef = useRef<MediaStream | null>(null);
  const ctxRef = useRef<AudioContext | null>(null);
  const processorRef = useRef<ScriptProcessorNode | null>(null);
  const chunksRef = useRef<Float32Array[]>([]);
  const sampleRateRef = useRef<number>(48000);
  const timerRef = useRef<number | null>(null);
  const startedAtRef = useRef<number>(0);

  useEffect(() => {
    if (!recordedFile) {
      setPreviewUrl(null);
      return;
    }
    const url = URL.createObjectURL(recordedFile);
    setPreviewUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [recordedFile]);

  const cleanupAudio = () => {
    if (timerRef.current !== null) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
    processorRef.current?.disconnect();
    processorRef.current = null;
    streamRef.current?.getTracks().forEach((t) => t.stop());
    streamRef.current = null;
    if (ctxRef.current) {
      void ctxRef.current.close();
      ctxRef.current = null;
    }
    setLevel(0);
  };

  useEffect(() => cleanupAudio, []);

  const startRecording = async () => {
    setError(null);
    onClear();
    if (!navigator.mediaDevices?.getUserMedia) {
      setError("Trình duyệt không hỗ trợ ghi âm micro (hoặc cần chạy trên localhost/HTTPS).");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 },
      });
      const audioCtx = new AudioContext();
      sampleRateRef.current = audioCtx.sampleRate;
      const source = audioCtx.createMediaStreamSource(stream);
      const processor = audioCtx.createScriptProcessor(4096, 1, 1);
      chunksRef.current = [];

      processor.onaudioprocess = (event) => {
        const input = event.inputBuffer.getChannelData(0);
        chunksRef.current.push(new Float32Array(input));
        let sum = 0;
        for (let i = 0; i < input.length; i++) sum += input[i] * input[i];
        const rms = Math.sqrt(sum / input.length);
        setLevel(Math.min(1, rms * 5.5));
      };

      source.connect(processor);
      processor.connect(audioCtx.destination);

      streamRef.current = stream;
      ctxRef.current = audioCtx;
      processorRef.current = processor;
      startedAtRef.current = performance.now();
      setElapsed(0);
      setRecording(true);

      timerRef.current = window.setInterval(() => {
        const sec = (performance.now() - startedAtRef.current) / 1000;
        setElapsed(sec);
        if (sec >= 15) {
          stopRecording();
        }
      }, 100);
    } catch (err) {
      cleanupAudio();
      setError(
        err instanceof Error
          ? `Không truy cập được micro: ${err.message}`
          : "Không thể truy cập micro. Hãy cấp quyền ghi âm cho trình duyệt.",
      );
    }
  };

  const stopRecording = () => {
    const dur = Math.max(0.1, (performance.now() - startedAtRef.current) / 1000);
    const chunks = chunksRef.current;
    const sr = sampleRateRef.current;
    cleanupAudio();
    setRecording(false);
    if (chunks.length === 0) return;
    const wavBlob = encodeMonoWav(chunks, sr);
    const file = new File([wavBlob], `mic-sample-${Date.now()}.wav`, { type: "audio/wav" });
    onRecorded(file, Number(dur.toFixed(1)));
  };

  const sweetSpot = (recording ? elapsed : recordedDuration || 0);
  const sweetLabel =
    sweetSpot === 0
      ? "Khuyến nghị 3–8 giây, 1 người nói, ít tạp âm"
      : sweetSpot < 3
        ? "Hơi ngắn — nên đọc ít nhất 3 giây để clone rõ chất giọng"
        : sweetSpot <= 9
          ? "Độ dài lý tưởng (3–8 giây)"
          : "Hơi dài — 3–8 giây là đủ và ổn định nhất";

  return (
    <div className="rounded-lg border bg-elevated p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          {!recording ? (
            <button
              type="button"
              onClick={startRecording}
              className="flex items-center gap-2 rounded-md px-3.5 py-2 text-xs font-medium text-white transition-colors"
              style={{ backgroundColor: "var(--record)" }}
            >
              <Mic className="h-3.5 w-3.5" />
              {recordedFile ? "Thu lại" : "Bắt đầu ghi âm"}
            </button>
          ) : (
            <button
              type="button"
              onClick={stopRecording}
              className="flex items-center gap-2 rounded-md border px-3.5 py-2 text-xs font-medium text-primary transition-colors hover:bg-surface"
              style={{ borderColor: "var(--record)" }}
            >
              <Square className="h-3.5 w-3.5 fill-current" style={{ color: "var(--record)" }} />
              Dừng ghi âm
            </button>
          )}
          <div className="flex items-center gap-2">
            {recording ? (
              <span
                className="animate-rec-dot inline-block h-2 w-2 rounded-full"
                style={{ backgroundColor: "var(--record)" }}
              />
            ) : null}
            <span className="font-mono-num text-sm font-medium text-primary">
              {sweetSpot.toFixed(1)}s
            </span>
          </div>
        </div>

        {recordedFile && !recording ? (
          <button
            type="button"
            onClick={onClear}
            className="flex items-center gap-1 text-xs text-muted hover:text-primary"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            Xoá bản thu
          </button>
        ) : null}
      </div>

      {/* Live level bar */}
      <div className="mt-3 h-2 w-full overflow-hidden rounded-full bg-surface">
        <div
          className="h-full transition-all duration-75"
          style={{
            width: `${recording ? Math.max(4, Math.round(level * 100)) : 0}%`,
            backgroundColor: level > 0.85 ? "var(--record)" : "var(--accent)",
          }}
        />
      </div>

      <p className="mt-2 text-xs text-muted">{sweetLabel}</p>

      {previewUrl && !recording ? (
        <div className="mt-3">
          <audio controls src={previewUrl} className="h-9 w-full" />
        </div>
      ) : null}

      {error ? (
        <p className="mt-2 text-xs" style={{ color: "var(--danger)" }}>
          {error}
        </p>
      ) : null}
    </div>
  );
}
