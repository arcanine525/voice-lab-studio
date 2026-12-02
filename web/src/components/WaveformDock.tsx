import { useEffect, useRef, useState } from "react";
import { Download, Loader2, Pause, Play, Volume2, X } from "lucide-react";
import { usePlayer } from "../context/PlayerContext";
import { fetchAuthorizedBlob } from "../lib/api";
import { formatDuration } from "../lib/format";
import { extractWaveformPeaks } from "../lib/wav";

const RATES = [0.75, 1, 1.25, 1.5];

export function WaveformDock() {
  const { track, closePlayer } = usePlayer();
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  const [blobUrl, setBlobUrl] = useState<string | null>(null);
  const [peaks, setPeaks] = useState<number[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [playing, setPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [rateIdx, setRateIdx] = useState(1);

  useEffect(() => {
    if (!track) {
      setBlobUrl(null);
      setPeaks([]);
      setPlaying(false);
      return;
    }
    let cancelled = false;
    let localUrl: string | null = null;
    setLoading(true);
    setError(null);
    setPlaying(false);
    setCurrentTime(0);
    setDuration(track.durationSeconds || 0);

    (async () => {
      try {
        const blob = await fetchAuthorizedBlob(track.audioEndpoint);
        if (cancelled) return;
        localUrl = URL.createObjectURL(blob);
        const extracted = await extractWaveformPeaks(blob, 110);
        if (cancelled) {
          URL.revokeObjectURL(localUrl);
          return;
        }
        setPeaks(extracted);
        setBlobUrl(localUrl);
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Không tải được audio.");
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();

    return () => {
      cancelled = true;
      if (localUrl) URL.revokeObjectURL(localUrl);
    };
  }, [track]);

  // Autoplay when ready
  useEffect(() => {
    const audio = audioRef.current;
    if (!audio || !blobUrl) return;
    audio.playbackRate = RATES[rateIdx];
    audio
      .play()
      .then(() => setPlaying(true))
      .catch(() => setPlaying(false));
  }, [blobUrl]);

  useEffect(() => {
    if (audioRef.current) {
      audioRef.current.playbackRate = RATES[rateIdx];
    }
  }, [rateIdx]);

  // Render interactive waveform canvas
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || peaks.length === 0) return;
    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return;
    canvas.width = Math.round(rect.width * dpr);
    canvas.height = Math.round(rect.height * dpr);
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, rect.width, rect.height);

    const styles = getComputedStyle(document.documentElement);
    const accent = styles.getPropertyValue("--accent").trim() || "#f97316";
    const idle = styles.getPropertyValue("--wave-idle").trim() || "rgba(255,255,255,0.2)";

    const progress = duration > 0 ? Math.min(1, currentTime / duration) : 0;
    const barCount = peaks.length;
    const gap = 2;
    const barW = Math.max(2, (rect.width - gap * (barCount - 1)) / barCount);
    const mid = rect.height / 2;

    for (let i = 0; i < barCount; i++) {
      const x = i * (barW + gap);
      const h = Math.max(3, peaks[i] * (rect.height - 6));
      const ratio = i / barCount;
      ctx.fillStyle = ratio <= progress ? accent : idle;
      const y = mid - h / 2;
      ctx.beginPath();
      ctx.roundRect(x, y, barW, h, 1.5);
      ctx.fill();
    }
  }, [peaks, currentTime, duration]);

  if (!track) return null;

  const togglePlay = () => {
    const audio = audioRef.current;
    if (!audio || !blobUrl) return;
    if (audio.paused) {
      audio.play().then(() => setPlaying(true)).catch(() => {});
    } else {
      audio.pause();
      setPlaying(false);
    }
  };

  const handleSeek = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const audio = audioRef.current;
    const canvas = canvasRef.current;
    if (!audio || !canvas || !duration) return;
    const rect = canvas.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    audio.currentTime = ratio * duration;
    setCurrentTime(audio.currentTime);
  };

  const handleDownload = () => {
    if (!blobUrl) return;
    const a = document.createElement("a");
    a.href = blobUrl;
    a.download = track.downloadFilename;
    a.click();
  };

  return (
    <div
      className="fixed bottom-0 left-0 right-0 z-40 border-t bg-surface"
      style={{ borderColor: "var(--border-strong)" }}
    >
      <audio
        ref={audioRef}
        src={blobUrl ?? undefined}
        onTimeUpdate={(e) => setCurrentTime(e.currentTarget.currentTime)}
        onLoadedMetadata={(e) => {
          if (Number.isFinite(e.currentTarget.duration)) {
            setDuration(e.currentTarget.duration);
          }
        }}
        onEnded={() => setPlaying(false)}
      />
      <div className="mx-auto flex max-w-[1440px] flex-wrap items-center gap-3 px-4 py-2.5 sm:flex-nowrap sm:gap-4">
        {/* Play button */}
        <button
          type="button"
          onClick={togglePlay}
          disabled={loading || !!error}
          aria-label={playing ? "Tạm dừng" : "Phát"}
          className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-white transition-colors disabled:opacity-50"
          style={{ backgroundColor: "var(--accent)" }}
        >
          {loading ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : playing ? (
            <Pause className="h-4 w-4" />
          ) : (
            <Play className="h-4 w-4 translate-x-0.5" />
          )}
        </button>

        {/* Track info */}
        <div className="min-w-0 max-w-[220px] shrink-0">
          <div className="truncate text-[13px] font-medium text-primary">{track.title}</div>
          <div className="flex items-center gap-2 truncate text-[11px] text-muted">
            <span className="truncate">{track.subtitle}</span>
            {track.sampleRate ? (
              <span className="font-mono-num shrink-0">{Math.round(track.sampleRate / 1000)}kHz</span>
            ) : null}
            {track.rtf !== undefined && track.rtf > 0 ? (
              <span className="font-mono-num shrink-0">RTF {track.rtf.toFixed(2)}</span>
            ) : null}
          </div>
        </div>

        {/* Interactive waveform */}
        <div className="flex min-w-[180px] flex-1 items-center gap-3">
          <span className="font-mono-num w-9 shrink-0 text-right text-[11px] text-muted">
            {formatDuration(currentTime)}
          </span>
          {error ? (
            <div className="flex-1 truncate text-xs" style={{ color: "var(--danger)" }}>
              {error}
            </div>
          ) : loading ? (
            <div className="skeleton h-8 flex-1" />
          ) : (
            <canvas
              ref={canvasRef}
              onClick={handleSeek}
              className="h-9 w-full flex-1 cursor-pointer"
              title="Bấm để tua âm thanh"
            />
          )}
          <span className="font-mono-num w-9 shrink-0 text-[11px] text-muted">
            {formatDuration(duration)}
          </span>
        </div>

        {/* Speed + Download + Close */}
        <div className="flex shrink-0 items-center gap-1.5">
          <button
            type="button"
            onClick={() => setRateIdx((i) => (i + 1) % RATES.length)}
            className="font-mono-num flex h-8 items-center gap-1 rounded-md border px-2 text-xs text-muted transition-colors hover:bg-elevated hover:text-primary"
            title="Đổi tốc độ phát"
          >
            <Volume2 className="h-3.5 w-3.5" />
            {RATES[rateIdx]}x
          </button>
          <button
            type="button"
            onClick={handleDownload}
            disabled={!blobUrl}
            className="flex h-8 items-center gap-1.5 rounded-md border px-2.5 text-xs font-medium text-primary transition-colors hover:bg-elevated disabled:opacity-40"
            title="Tải xuống .wav"
          >
            <Download className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">WAV</span>
          </button>
          <button
            type="button"
            onClick={closePlayer}
            aria-label="Đóng trình phát"
            className="flex h-8 w-8 items-center justify-center rounded-md text-muted transition-colors hover:bg-elevated hover:text-primary"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>
    </div>
  );
}
