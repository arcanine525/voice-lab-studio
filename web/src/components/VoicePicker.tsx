import { useMemo, useState } from "react";
import { Check, Play, Search } from "lucide-react";
import { usePlayer } from "../context/PlayerContext";
import { scopeLabel } from "../lib/format";
import type { Voice, VoiceScope } from "../lib/types";

interface VoicePickerProps {
  voices: Voice[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  loading?: boolean;
  compact?: boolean;
}

export function VoicePicker({
  voices,
  selectedId,
  onSelect,
  loading = false,
  compact = false,
}: VoicePickerProps) {
  const { playTrack } = usePlayer();
  const [search, setSearch] = useState("");
  const [scopeFilter, setScopeFilter] = useState<"all" | VoiceScope>("all");
  const [genderFilter, setGenderFilter] = useState<"all" | "male" | "female">("all");

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return voices.filter((v) => {
      if (scopeFilter !== "all" && v.scope !== scopeFilter) return false;
      if (genderFilter !== "all" && v.gender && v.gender !== genderFilter) return false;
      if (genderFilter !== "all" && !v.gender) return false;
      if (q) {
        const hay = `${v.display_name} ${v.description} ${v.region}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [voices, search, scopeFilter, genderFilter]);

  return (
    <div className="space-y-2.5">
      {/* Search */}
      <div className="relative">
        <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-subtle" />
        <input
          type="text"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Tìm theo tên, vùng miền, phong cách..."
          className="w-full rounded-md border bg-elevated py-1.5 pl-8 pr-3 text-xs text-primary placeholder:text-subtle"
        />
      </div>

      {/* Filters */}
      <div className="flex flex-col gap-1.5">
        <div className="flex flex-wrap items-center gap-1">
          {(
            [
              ["all", "Tất cả"],
              ["private", "Của tôi"],
              ["shared", "Dùng chung"],
              ["preset", "Hệ thống"],
            ] as const
          ).map(([val, label]) => (
            <button
              key={val}
              type="button"
              onClick={() => setScopeFilter(val)}
              className="rounded-md px-2 py-1 text-[11px] font-medium transition-colors"
              style={
                scopeFilter === val
                  ? { backgroundColor: "var(--accent-soft)", color: "var(--accent)" }
                  : { backgroundColor: "var(--bg-elevated)", color: "var(--text-muted)" }
              }
            >
              {label}
            </button>
          ))}
        </div>

        <div className="flex items-center justify-between text-[11px]">
          <span className="font-mono-num text-subtle">{filtered.length} giọng</span>
          <div className="inline-flex items-center gap-1 rounded-md bg-elevated p-0.5">
            {(
              [
                ["all", "Tất cả"],
                ["female", "Nữ"],
                ["male", "Nam"],
              ] as const
            ).map(([val, label]) => (
              <button
                key={val}
                type="button"
                onClick={() => setGenderFilter(val)}
                className="rounded px-2 py-0.5 transition-colors"
                style={
                  genderFilter === val
                    ? { backgroundColor: "var(--bg-surface)", color: "var(--text-primary)" }
                    : { color: "var(--text-subtle)" }
                }
              >
                {label}
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* List */}
      <div
        className={`divide-y overflow-y-auto rounded-md border bg-canvas ${
          compact ? "max-h-[210px]" : "max-h-[300px]"
        }`}
      >
        {loading ? (
          <div className="space-y-2 p-3">
            <div className="skeleton h-9 w-full" />
            <div className="skeleton h-9 w-full" />
            <div className="skeleton h-9 w-full" />
          </div>
        ) : filtered.length === 0 ? (
          <div className="p-4 text-center text-xs text-muted">
            {voices.length === 0
              ? "Chưa có giọng nào. Hãy kiểm tra TTS Worker đang chạy để đồng bộ 25 giọng hệ thống."
              : "Không tìm thấy giọng phù hợp với bộ lọc hiện tại."}
          </div>
        ) : (
          filtered.map((voice) => {
            const active = voice.id === selectedId;
            return (
              <div
                key={voice.id}
                onClick={() => onSelect(voice.id)}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    onSelect(voice.id);
                  }
                }}
                className="flex cursor-pointer items-center justify-between gap-2 px-3 py-2 text-left transition-colors hover:bg-elevated"
                style={active ? { backgroundColor: "var(--accent-soft)" } : undefined}
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1.5">
                    <span
                      className="truncate text-[13px] font-medium"
                      style={{ color: active ? "var(--accent)" : "var(--text-primary)" }}
                    >
                      {voice.display_name}
                    </span>
                    <span className="rounded bg-elevated px-1.5 py-0.5 text-[10px] font-medium text-muted">
                      {scopeLabel(voice.scope)}
                    </span>
                    {voice.region ? (
                      <span className="text-[10px] text-subtle">{voice.region}</span>
                    ) : null}
                  </div>
                  {voice.description ? (
                    <div className="truncate text-[11px] text-muted">{voice.description}</div>
                  ) : null}
                </div>

                <div className="flex shrink-0 items-center gap-1.5">
                  {voice.has_sample ? (
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        playTrack({
                          id: `sample-${voice.id}`,
                          title: `Mẫu gốc: ${voice.display_name}`,
                          subtitle: scopeLabel(voice.scope),
                          audioEndpoint: `/api/voices/${voice.id}/sample`,
                          downloadFilename: `${voice.display_name}-sample.wav`,
                        });
                      }}
                      title="Nghe file mẫu gốc"
                      className="flex h-6 w-6 items-center justify-center rounded text-muted hover:bg-surface hover:text-primary"
                    >
                      <Play className="h-3 w-3" />
                    </button>
                  ) : null}
                  {active ? (
                    <Check className="h-4 w-4" style={{ color: "var(--accent)" }} />
                  ) : null}
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
