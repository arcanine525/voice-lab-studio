import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  AlertCircle,
  ChevronDown,
  ChevronRight,
  Download,
  Play,
  RotateCcw,
  Search,
  Trash2,
} from "lucide-react";
import { usePlayer } from "../context/PlayerContext";
import { api, triggerDownload } from "../lib/api";
import { formatDateTime, formatDuration, kindLabel } from "../lib/format";
import type { Generation, GenerationKind, GenerationSource } from "../lib/types";

export function HistoryPage() {
  const { playTrack, setDraft } = usePlayer();
  const navigate = useNavigate();

  const [items, setItems] = useState<Generation[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [kind, setKind] = useState<"all" | GenerationKind>("all");
  const [source, setSource] = useState<"all" | GenerationSource>("all");
  const [search, setSearch] = useState("");
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    setLoading(true);
    try {
      const res = await api.listHistory({
        kind: kind === "all" ? undefined : kind,
        source: source === "all" ? undefined : source,
        q: search.trim() || undefined,
        limit: 50,
      });
      setItems(res.items);
      setTotal(res.total);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Không tải được lịch sử.");
    } finally {
      setLoading(false);
    }
  }, [kind, source, search]);

  useEffect(() => {
    const id = window.setTimeout(() => void load(), 180);
    return () => window.clearTimeout(id);
  }, [load]);

  const handleDelete = async (item: Generation) => {
    if (!window.confirm("Xoá bản ghi âm thanh này khỏi lịch sử?")) return;
    try {
      await api.deleteHistory(item.id);
      setItems((prev) => prev.filter((x) => x.id !== item.id));
      setTotal((t) => Math.max(0, t - 1));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Xoá thất bại.");
    }
  };

  return (
    <div className="space-y-4">
      {/* Filters */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex rounded-md border bg-surface p-1 text-xs">
          {(
            [
              ["all", "Tất cả"],
              ["tts", "TTS"],
              ["temp_clone", "Clone tạm"],
              ["batch", "Batch"],
              ["srt", "SRT"],
            ] as const
          ).map(([val, label]) => (
            <button
              key={val}
              type="button"
              onClick={() => setKind(val)}
              className="rounded px-3 py-1 font-medium transition-colors"
              style={
                kind === val
                  ? { backgroundColor: "var(--accent-soft)", color: "var(--accent)" }
                  : { color: "var(--text-muted)" }
              }
            >
              {label}
            </button>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <select
            value={source}
            onChange={(e) => setSource(e.target.value as "all" | GenerationSource)}
            className="rounded-md border bg-surface px-2.5 py-1.5 text-xs text-primary"
          >
            <option value="all">Mọi nguồn</option>
            <option value="web">Web Studio</option>
            <option value="mcp">MCP Agent</option>
          </select>
          <span className="font-mono-num text-xs text-muted">{total} bản ghi</span>
          <div className="relative w-56">
            <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-subtle" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Tìm nội dung hoặc giọng..."
              className="w-full rounded-md border bg-surface py-1.5 pl-8 pr-3 text-xs text-primary placeholder:text-subtle"
            />
          </div>
        </div>
      </div>

      {error ? (
        <div
          className="flex items-center gap-2 rounded-md p-3 text-xs"
          style={{ backgroundColor: "var(--danger-soft)", color: "var(--danger)" }}
        >
          <AlertCircle className="h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      ) : null}

      <div className="overflow-hidden rounded-lg border bg-surface">
        {loading ? (
          <div className="space-y-3 p-4">
            <div className="skeleton h-14 w-full" />
            <div className="skeleton h-14 w-full" />
            <div className="skeleton h-14 w-full" />
          </div>
        ) : items.length === 0 ? (
          <div className="p-8 text-center">
            <p className="text-sm font-medium text-primary">Chưa có bản ghi audio nào</p>
            <p className="mt-1 text-xs text-muted">
              Mọi file bạn tạo từ TTS, Clone tạm, Batch hay SRT sẽ được lưu tại đây để nghe lại và
              tải xuống bất cứ lúc nào.
            </p>
          </div>
        ) : (
          <div className="divide-y">
            {items.map((item) => {
              const hasBatchItems = item.kind === "batch" && (item.meta.items?.length ?? 0) > 0;
              const expanded = expandedId === item.id;
              return (
                <div key={item.id} className="px-4 py-3.5 transition-colors hover:bg-elevated/40">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="rounded bg-elevated px-1.5 py-0.5 text-[10px] font-semibold uppercase text-muted">
                          {kindLabel(item.kind)}
                        </span>
                        {item.source === "mcp" ? (
                          <span
                            className="font-mono-num rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase"
                            style={{ backgroundColor: "var(--accent-soft)", color: "var(--accent)" }}
                          >
                            MCP
                          </span>
                        ) : null}
                        <span className="text-xs font-medium text-primary">{item.voice_name}</span>
                        <span className="font-mono-num text-[11px] text-muted">
                          {formatDuration(item.duration_seconds)} ·{" "}
                          {Math.round(item.sample_rate / 1000)}kHz · RTF {item.rtf.toFixed(2)}
                        </span>
                        <span className="text-[11px] text-subtle">
                          · {formatDateTime(item.created_at)}
                        </span>
                      </div>

                      <p className="mt-1.5 line-clamp-2 text-[13px] text-primary">
                        {item.text_preview}
                      </p>

                      {item.kind === "srt" && (item.meta.cues_pushed ?? 0) > 0 ? (
                        <p className="mt-1 text-[11px]" style={{ color: "var(--warn)" }}>
                          SRT {item.meta.cues_count} cue · đã đẩy {item.meta.cues_pushed} cue (+
                          {item.meta.max_shift_s}s max)
                        </p>
                      ) : null}
                    </div>

                    <div className="flex shrink-0 items-center gap-1.5">
                      {hasBatchItems ? (
                        <button
                          type="button"
                          onClick={() => setExpandedId(expanded ? null : item.id)}
                          className="flex items-center gap-1 rounded border px-2 py-1 text-xs text-muted hover:bg-elevated hover:text-primary"
                        >
                          {expanded ? (
                            <ChevronDown className="h-3.5 w-3.5" />
                          ) : (
                            <ChevronRight className="h-3.5 w-3.5" />
                          )}
                          {item.meta.items?.length} file
                        </button>
                      ) : null}

                      {item.has_audio ? (
                        <button
                          type="button"
                          onClick={() =>
                            playTrack({
                              id: item.id,
                              title: item.text_preview,
                              subtitle: item.voice_name,
                              audioEndpoint: `/api/history/${item.id}/audio`,
                              downloadFilename: `${item.id}.wav`,
                              durationSeconds: item.duration_seconds,
                              rtf: item.rtf,
                              sampleRate: item.sample_rate,
                            })
                          }
                          className="flex items-center gap-1 rounded border bg-elevated px-2.5 py-1 text-xs font-medium text-primary hover:bg-canvas"
                        >
                          <Play className="h-3 w-3" />
                          Nghe
                        </button>
                      ) : null}

                      {item.kind === "tts" ? (
                        <button
                          type="button"
                          onClick={() => {
                            setDraft({
                              text: item.input_text,
                              voiceId: item.voice_id,
                              temperature:
                                typeof item.params.temperature === "number"
                                  ? item.params.temperature
                                  : undefined,
                              sampleRate: item.sample_rate,
                            });
                            navigate("/studio");
                          }}
                          title="Mở lại kịch bản ở Studio"
                          className="flex items-center gap-1 rounded border px-2 py-1 text-xs text-muted hover:bg-elevated hover:text-primary"
                        >
                          <RotateCcw className="h-3 w-3" />
                          Dùng lại
                        </button>
                      ) : null}

                      {item.has_zip ? (
                        <button
                          type="button"
                          onClick={() =>
                            void triggerDownload(`/api/history/${item.id}/zip`, `${item.id}.zip`)
                          }
                          className="flex items-center gap-1 rounded border px-2.5 py-1 text-xs font-medium text-primary hover:bg-elevated"
                        >
                          <Download className="h-3 w-3" />
                          ZIP
                        </button>
                      ) : item.has_audio ? (
                        <button
                          type="button"
                          onClick={() =>
                            void triggerDownload(`/api/history/${item.id}/audio`, `${item.id}.wav`)
                          }
                          className="flex items-center gap-1 rounded border px-2.5 py-1 text-xs font-medium text-primary hover:bg-elevated"
                        >
                          <Download className="h-3 w-3" />
                          WAV
                        </button>
                      ) : null}

                      <button
                        type="button"
                        onClick={() => void handleDelete(item)}
                        title="Xoá bản ghi"
                        className="rounded p-1.5 text-muted hover:bg-elevated"
                        style={{ color: "var(--danger)" }}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>

                  {/* Expanded batch items */}
                  {expanded && item.meta.items ? (
                    <div className="mt-3 divide-y rounded-md border bg-canvas">
                      {item.meta.items.map((sub) => (
                        <div
                          key={sub.index}
                          className="flex items-center justify-between gap-3 px-3 py-2 text-xs"
                        >
                          <div className="min-w-0 flex-1">
                            <span className="font-mono-num mr-2 text-subtle">
                              #{String(sub.index).padStart(2, "0")}
                            </span>
                            <span className="text-primary">{sub.text}</span>
                          </div>
                          <div className="flex shrink-0 items-center gap-2">
                            <span className="font-mono-num text-[11px] text-muted">
                              {formatDuration(sub.duration_seconds)}
                            </span>
                            <button
                              type="button"
                              onClick={() =>
                                playTrack({
                                  id: `${item.id}-${sub.index}`,
                                  title: sub.text,
                                  subtitle: `${item.voice_name} · #${sub.index}`,
                                  audioEndpoint: `/api/history/${item.id}/items/${sub.index}`,
                                  downloadFilename: sub.filename,
                                  durationSeconds: sub.duration_seconds,
                                  sampleRate: item.sample_rate,
                                })
                              }
                              className="rounded border px-2 py-0.5 text-muted hover:bg-elevated hover:text-primary"
                            >
                              Nghe
                            </button>
                            <button
                              type="button"
                              onClick={() =>
                                void triggerDownload(
                                  `/api/history/${item.id}/items/${sub.index}`,
                                  sub.filename,
                                )
                              }
                              className="rounded border px-2 py-0.5 text-muted hover:bg-elevated hover:text-primary"
                            >
                              WAV
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  ) : null}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
