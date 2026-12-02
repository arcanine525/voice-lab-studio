export function formatDuration(seconds: number | undefined | null): string {
  if (!seconds || !Number.isFinite(seconds) || seconds < 0) return "0:00";
  const total = Math.floor(seconds);
  const mins = Math.floor(total / 60);
  const secs = total % 60;
  return `${mins}:${secs.toString().padStart(2, "0")}`;
}

export function formatShortSeconds(seconds: number): string {
  if (!Number.isFinite(seconds)) return "0.0s";
  if (seconds < 60) return `${seconds.toFixed(1)}s`;
  const mins = Math.floor(seconds / 60);
  const rem = Math.round(seconds % 60);
  return `${mins}m ${rem}s`;
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return new Intl.DateTimeFormat("vi-VN", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(d);
}

export function formatNumber(n: number): string {
  return new Intl.NumberFormat("vi-VN").format(n);
}

export function scopeLabel(scope: "preset" | "shared" | "private"): string {
  if (scope === "preset") return "Hệ thống";
  if (scope === "shared") return "Dùng chung";
  return "Cá nhân";
}

export function kindLabel(kind: "tts" | "temp_clone" | "batch" | "srt"): string {
  if (kind === "tts") return "TTS";
  if (kind === "temp_clone") return "Clone tạm";
  if (kind === "batch") return "Batch";
  return "SRT";
}

export function statusLabel(status: "pending" | "active" | "disabled"): string {
  if (status === "pending") return "Chờ duyệt";
  if (status === "active") return "Hoạt động";
  return "Đã khoá";
}
