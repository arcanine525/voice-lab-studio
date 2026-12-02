import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  AlertCircle,
  AudioLines,
  Check,
  FileUp,
  Loader2,
  Mic,
  Pencil,
  Play,
  Plus,
  Search,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { MicRecorder } from "../components/MicRecorder";
import { useAuth } from "../context/AuthContext";
import { usePlayer } from "../context/PlayerContext";
import { api } from "../lib/api";
import { scopeLabel } from "../lib/format";
import type { Voice, VoiceQuota, VoiceScope } from "../lib/types";
import { decodeAudioDuration } from "../lib/wav";

export function VoicesPage() {
  const { user, refreshMe } = useAuth();
  const { playTrack, setDraft } = usePlayer();
  const navigate = useNavigate();

  const [voices, setVoices] = useState<Voice[]>([]);
  const [quota, setQuota] = useState<VoiceQuota | null>(null);
  const [loading, setLoading] = useState(true);
  const [scopeTab, setScopeTab] = useState<"all" | VoiceScope>("all");
  const [search, setSearch] = useState("");
  const [error, setError] = useState<string | null>(null);

  // Clone panel state
  const [showClone, setShowClone] = useState(false);
  const [sourceMode, setSourceMode] = useState<"upload" | "mic">("upload");
  const [clipFile, setClipFile] = useState<File | null>(null);
  const [clipDuration, setClipDuration] = useState<number | null>(null);
  const [cloneName, setCloneName] = useState("");
  const [cloneDesc, setCloneDesc] = useState("");
  const [cloneDenoise, setCloneDenoise] = useState(true);
  const [cloneScope, setCloneScope] = useState<"private" | "shared">("private");
  const [previewText, setPreviewText] = useState(
    "Xin chào, đây là giọng nói được nhân bản thử nghiệm trên Voice Lab Studio.",
  );
  const [consent, setConsent] = useState(false);
  const [cloning, setCloning] = useState(false);
  const [cloneError, setCloneError] = useState<string | null>(null);

  // Inline rename state
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editName, setEditName] = useState("");
  const [editDesc, setEditDesc] = useState("");

  const loadVoices = useCallback(async () => {
    setError(null);
    try {
      const res = await api.listVoices();
      setVoices(res.voices);
      setQuota(res.quota);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Không tải được danh sách giọng.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadVoices();
  }, [loadVoices]);

  const handleFileChange = async (file: File | null) => {
    setClipFile(file);
    if (file) {
      const dur = await decodeAudioDuration(file);
      setClipDuration(dur);
    } else {
      setClipDuration(null);
    }
  };

  const handleCloneSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setCloneError(null);
    if (!clipFile) {
      setCloneError("Vui lòng chọn file âm thanh hoặc thu trực tiếp từ micro.");
      return;
    }
    setCloning(true);
    try {
      const fd = new FormData();
      fd.append("name", cloneName.trim());
      fd.append("description", cloneDesc.trim());
      fd.append("denoise", cloneDenoise ? "true" : "false");
      fd.append("scope", user?.role === "admin" ? cloneScope : "private");
      fd.append("preview_text", previewText.trim());
      fd.append("consent_confirmed", consent ? "true" : "false");
      fd.append("file", clipFile);

      const res = await api.cloneVoice(fd);
      await loadVoices();
      await refreshMe();

      if (res.preview_generation) {
        playTrack({
          id: res.preview_generation.id,
          title: `Nghe thử: ${res.voice.display_name}`,
          subtitle: res.preview_generation.text_preview,
          audioEndpoint: `/api/history/${res.preview_generation.id}/audio`,
          downloadFilename: `${res.voice.display_name}-preview.wav`,
          durationSeconds: res.preview_generation.duration_seconds,
          rtf: res.preview_generation.rtf,
          sampleRate: res.preview_generation.sample_rate,
        });
      }

      setCloneName("");
      setCloneDesc("");
      setClipFile(null);
      setClipDuration(null);
      setConsent(false);
      setShowClone(false);
    } catch (err) {
      setCloneError(err instanceof Error ? err.message : "Clone giọng thất bại.");
    } finally {
      setCloning(false);
    }
  };

  const handleSaveEdit = async (voiceId: string) => {
    try {
      await api.updateVoice(voiceId, { display_name: editName.trim(), description: editDesc.trim() });
      setEditingId(null);
      await loadVoices();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Cập nhật thất bại.");
    }
  };

  const handleDelete = async (voice: Voice) => {
    if (!window.confirm(`Xoá giọng "${voice.display_name}"? Hành động này không thể hoàn tác.`)) {
      return;
    }
    try {
      await api.deleteVoice(voice.id);
      await loadVoices();
      await refreshMe();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Xoá giọng thất bại.");
    }
  };

  const filtered = voices.filter((v) => {
    if (scopeTab !== "all" && v.scope !== scopeTab) return false;
    const q = search.trim().toLowerCase();
    if (q) {
      const hay = `${v.display_name} ${v.description} ${v.region}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  const quotaFull = quota && !quota.unlimited && quota.used >= quota.limit;

  return (
    <div className="space-y-5">
      {/* Header action bar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="text-xs text-muted">
            Quản lý 25 giọng hệ thống VieNeu, giọng dùng chung của studio và giọng clone cá nhân.
          </p>
        </div>

        <div className="flex items-center gap-3">
          {quota ? (
            <div className="font-mono-num rounded-md border bg-surface px-3 py-1.5 text-xs text-muted">
              Hạn mức clone:{" "}
              <span className="font-semibold text-primary">
                {quota.used} / {quota.unlimited ? "∞" : quota.limit}
              </span>
            </div>
          ) : null}
          <button
            type="button"
            onClick={() => {
              setCloneError(null);
              setShowClone((v) => !v);
            }}
            disabled={!!quotaFull && !showClone}
            className="flex items-center gap-1.5 rounded-md px-3.5 py-2 text-xs font-medium text-white transition-opacity hover:opacity-95 disabled:opacity-50"
            style={{ backgroundColor: "var(--accent)" }}
          >
            {showClone ? <X className="h-3.5 w-3.5" /> : <Plus className="h-3.5 w-3.5" />}
            {showClone ? "Đóng form Clone" : "Clone giọng mới"}
          </button>
        </div>
      </div>

      {/* Inline Clone Voice Form */}
      {showClone ? (
        <form onSubmit={handleCloneSubmit} className="rounded-lg border bg-surface p-5">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-base font-semibold text-primary">Nhân bản giọng nói mới</h2>
              <p className="text-xs text-muted">
                Sử dụng bản ghi 3–8 giây, chỉ 1 người nói, giọng rõ và ít tạp âm nền.
              </p>
            </div>
            <div className="inline-flex rounded-md bg-elevated p-0.5 text-xs">
              <button
                type="button"
                onClick={() => setSourceMode("upload")}
                className="flex items-center gap-1.5 rounded px-3 py-1.5 font-medium"
                style={
                  sourceMode === "upload"
                    ? { backgroundColor: "var(--bg-surface)", color: "var(--text-primary)" }
                    : { color: "var(--text-muted)" }
                }
              >
                <Upload className="h-3.5 w-3.5" />
                Tải file lên
              </button>
              <button
                type="button"
                onClick={() => setSourceMode("mic")}
                className="flex items-center gap-1.5 rounded px-3 py-1.5 font-medium"
                style={
                  sourceMode === "mic"
                    ? { backgroundColor: "var(--bg-surface)", color: "var(--text-primary)" }
                    : { color: "var(--text-muted)" }
                }
              >
                <Mic className="h-3.5 w-3.5" />
                Ghi âm Micro
              </button>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            {/* Audio input */}
            <div className="space-y-3">
              {sourceMode === "upload" ? (
                <label className="flex cursor-pointer flex-col items-center justify-center rounded-lg border border-dashed bg-elevated px-4 py-7 text-center transition-colors hover:border-strong">
                  <FileUp className="mb-2 h-6 w-6 text-muted" />
                  {clipFile ? (
                    <div className="space-y-1 text-xs">
                      <div className="font-medium text-primary">{clipFile.name}</div>
                      <div className="font-mono-num text-muted">
                        {(clipFile.size / 1024).toFixed(0)} KB
                        {clipDuration !== null ? ` · ${clipDuration.toFixed(1)}s` : ""}
                      </div>
                      {clipDuration !== null && (clipDuration < 2.5 || clipDuration > 12) ? (
                        <div style={{ color: "var(--warn)" }}>
                          Lưu ý: độ dài tối ưu cho VieNeu là 3–8 giây.
                        </div>
                      ) : null}
                    </div>
                  ) : (
                    <>
                      <div className="text-xs font-medium text-primary">
                        Kéo thả hoặc bấm để chọn file âm thanh
                      </div>
                      <div className="mt-1 text-[11px] text-muted">
                        Hỗ trợ .wav, .mp3, .m4a, .flac, .ogg (tối đa 20 MB)
                      </div>
                    </>
                  )}
                  <input
                    type="file"
                    accept=".wav,.mp3,.flac,.ogg,.m4a,audio/*"
                    className="hidden"
                    onChange={(e) => void handleFileChange(e.target.files?.[0] ?? null)}
                  />
                </label>
              ) : (
                <MicRecorder
                  recordedFile={clipFile}
                  recordedDuration={clipDuration}
                  onRecorded={(file, dur) => {
                    setClipFile(file);
                    setClipDuration(dur);
                  }}
                  onClear={() => {
                    setClipFile(null);
                    setClipDuration(null);
                  }}
                />
              )}

              <label className="flex cursor-pointer items-center gap-2 text-xs text-muted">
                <input
                  type="checkbox"
                  checked={cloneDenoise}
                  onChange={(e) => setCloneDenoise(e.target.checked)}
                  className="accent-orange-500"
                />
                Bật lọc nhiễu tự động (denoise) khi đăng ký giọng
              </label>
            </div>

            {/* Metadata inputs */}
            <div className="space-y-3">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <label className="mb-1 block text-xs font-medium text-muted">Tên giọng nói *</label>
                  <input
                    type="text"
                    required
                    maxLength={64}
                    value={cloneName}
                    onChange={(e) => setCloneName(e.target.value)}
                    placeholder="VD: Giọng MC Minh Anh"
                    className="w-full rounded-md border bg-elevated px-3 py-2 text-sm text-primary"
                  />
                </div>
                {user?.role === "admin" ? (
                  <div>
                    <label className="mb-1 block text-xs font-medium text-muted">Phạm vi</label>
                    <select
                      value={cloneScope}
                      onChange={(e) => setCloneScope(e.target.value as "private" | "shared")}
                      className="w-full rounded-md border bg-elevated px-3 py-2 text-sm text-primary"
                    >
                      <option value="private">Cá nhân (Private)</option>
                      <option value="shared">Dùng chung toàn Studio (Shared)</option>
                    </select>
                  </div>
                ) : (
                  <div>
                    <label className="mb-1 block text-xs font-medium text-muted">Mô tả ngắn</label>
                    <input
                      type="text"
                      maxLength={200}
                      value={cloneDesc}
                      onChange={(e) => setCloneDesc(e.target.value)}
                      placeholder="Giọng đọc quảng cáo, miền Nam..."
                      className="w-full rounded-md border bg-elevated px-3 py-2 text-sm text-primary"
                    />
                  </div>
                )}
              </div>

              {user?.role === "admin" ? (
                <div>
                  <label className="mb-1 block text-xs font-medium text-muted">Mô tả ngắn</label>
                  <input
                    type="text"
                    maxLength={200}
                    value={cloneDesc}
                    onChange={(e) => setCloneDesc(e.target.value)}
                    placeholder="Giọng đọc tin tức, ấm áp..."
                    className="w-full rounded-md border bg-elevated px-3 py-2 text-sm text-primary"
                  />
                </div>
              ) : null}

              <div>
                <label className="mb-1 block text-xs font-medium text-muted">
                  Câu đọc thử ngay sau khi lưu (để trống nếu không cần)
                </label>
                <input
                  type="text"
                  value={previewText}
                  onChange={(e) => setPreviewText(e.target.value)}
                  className="w-full rounded-md border bg-elevated px-3 py-2 text-xs text-primary"
                />
              </div>

              <label className="flex cursor-pointer items-start gap-2 rounded-md border bg-elevated p-2.5 text-xs text-muted">
                <input
                  type="checkbox"
                  required
                  checked={consent}
                  onChange={(e) => setConsent(e.target.checked)}
                  className="mt-0.5 accent-orange-500"
                />
                <span>
                  Tôi xác nhận bản ghi âm này là giọng của tôi hoặc đã có sự đồng ý rõ ràng từ chủ
                  sở hữu giọng nói.
                </span>
              </label>
            </div>
          </div>

          {cloneError ? (
            <div
              className="mt-4 flex items-center gap-2 rounded-md p-3 text-xs"
              style={{ backgroundColor: "var(--danger-soft)", color: "var(--danger)" }}
            >
              <AlertCircle className="h-4 w-4 shrink-0" />
              <span>{cloneError}</span>
            </div>
          ) : null}

          <div className="mt-4 flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setShowClone(false)}
              className="rounded-md border px-3.5 py-2 text-xs font-medium text-muted hover:bg-elevated hover:text-primary"
            >
              Huỷ
            </button>
            <button
              type="submit"
              disabled={cloning || !consent || !clipFile || !cloneName.trim()}
              className="flex items-center gap-2 rounded-md px-4 py-2 text-xs font-medium text-white disabled:opacity-50"
              style={{ backgroundColor: "var(--accent)" }}
            >
              {cloning ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
              {cloning ? "Đang đăng ký giọng..." : "Lưu giọng & Tạo bản nghe thử"}
            </button>
          </div>
        </form>
      ) : null}

      {error ? (
        <div
          className="flex items-center gap-2 rounded-md p-3 text-xs"
          style={{ backgroundColor: "var(--danger-soft)", color: "var(--danger)" }}
        >
          <AlertCircle className="h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      ) : null}

      {/* Filter bar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex rounded-md border bg-surface p-1 text-xs">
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
              onClick={() => setScopeTab(val)}
              className="rounded px-3 py-1 font-medium transition-colors"
              style={
                scopeTab === val
                  ? { backgroundColor: "var(--accent-soft)", color: "var(--accent)" }
                  : { color: "var(--text-muted)" }
              }
            >
              {label}
            </button>
          ))}
        </div>

        <div className="relative w-full sm:w-64">
          <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-subtle" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Tìm giọng nói..."
            className="w-full rounded-md border bg-surface py-1.5 pl-8 pr-3 text-xs text-primary placeholder:text-subtle"
          />
        </div>
      </div>

      {/* Voices table */}
      <div className="overflow-x-auto rounded-lg border bg-surface">
        {loading ? (
          <div className="space-y-3 p-4">
            <div className="skeleton h-10 w-full" />
            <div className="skeleton h-10 w-full" />
            <div className="skeleton h-10 w-full" />
          </div>
        ) : filtered.length === 0 ? (
          <div className="p-8 text-center">
            <p className="text-sm font-medium text-primary">Chưa có giọng nào trong mục này</p>
            <p className="mt-1 text-xs text-muted">
              {scopeTab === "private"
                ? "Bấm 'Clone giọng mới' ở góc trên để tạo giọng cá nhân từ đoạn ghi âm 3–8 giây."
                : "Hãy kiểm tra TTS Worker đang hoạt động hoặc thay đổi từ khoá tìm kiếm."}
            </p>
          </div>
        ) : (
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b bg-elevated text-[11px] font-medium text-muted">
                <th className="px-4 py-2.5">Tên giọng</th>
                <th className="px-4 py-2.5">Phạm vi</th>
                <th className="px-4 py-2.5">Đặc điểm / Mô tả</th>
                <th className="px-4 py-2.5 text-right">Thao tác</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {filtered.map((voice) => {
                const canManage =
                  voice.scope !== "preset" &&
                  (voice.owner_user_id === user?.id || user?.role === "admin");
                const isEditing = editingId === voice.id;
                return (
                  <tr key={voice.id} className="transition-colors hover:bg-elevated/50">
                    <td className="px-4 py-3">
                      {isEditing ? (
                        <input
                          type="text"
                          value={editName}
                          onChange={(e) => setEditName(e.target.value)}
                          className="w-full max-w-[200px] rounded border bg-canvas px-2 py-1 text-xs text-primary"
                        />
                      ) : (
                        <div className="flex items-center gap-2">
                          <span className="font-medium text-primary">{voice.display_name}</span>
                          {voice.is_default ? (
                            <span
                              className="rounded px-1.5 py-0.5 text-[10px] font-medium"
                              style={{ backgroundColor: "var(--accent-soft)", color: "var(--accent)" }}
                            >
                              Mặc định
                            </span>
                          ) : null}
                        </div>
                      )}
                    </td>
                    <td className="px-4 py-3">
                      <span className="rounded bg-elevated px-2 py-0.5 text-[11px] font-medium text-muted">
                        {scopeLabel(voice.scope)}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-muted">
                      {isEditing ? (
                        <input
                          type="text"
                          value={editDesc}
                          onChange={(e) => setEditDesc(e.target.value)}
                          className="w-full rounded border bg-canvas px-2 py-1 text-xs text-primary"
                        />
                      ) : (
                        <span>{voice.description || "—"}</span>
                      )}
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex items-center justify-end gap-1.5">
                        {isEditing ? (
                          <>
                            <button
                              type="button"
                              onClick={() => void handleSaveEdit(voice.id)}
                              className="flex items-center gap-1 rounded px-2 py-1 text-xs font-medium text-white"
                              style={{ backgroundColor: "var(--accent)" }}
                            >
                              <Check className="h-3.5 w-3.5" />
                              Lưu
                            </button>
                            <button
                              type="button"
                              onClick={() => setEditingId(null)}
                              className="rounded border px-2 py-1 text-xs text-muted hover:text-primary"
                            >
                              Huỷ
                            </button>
                          </>
                        ) : (
                          <>
                            {voice.has_sample ? (
                              <button
                                type="button"
                                onClick={() =>
                                  playTrack({
                                    id: `sample-${voice.id}`,
                                    title: `Mẫu gốc: ${voice.display_name}`,
                                    subtitle: scopeLabel(voice.scope),
                                    audioEndpoint: `/api/voices/${voice.id}/sample`,
                                    downloadFilename: `${voice.display_name}-sample.wav`,
                                  })
                                }
                                title="Nghe file mẫu gốc"
                                className="flex items-center gap-1 rounded border px-2 py-1 text-muted hover:bg-elevated hover:text-primary"
                              >
                                <Play className="h-3 w-3" />
                                Mẫu
                              </button>
                            ) : null}
                            <button
                              type="button"
                              onClick={() => {
                                setDraft({ text: "", voiceId: voice.id });
                                navigate("/studio");
                              }}
                              className="flex items-center gap-1 rounded border px-2.5 py-1 font-medium text-primary hover:bg-elevated"
                            >
                              <AudioLines className="h-3 w-3" />
                              Dùng
                            </button>
                            {canManage ? (
                              <>
                                <button
                                  type="button"
                                  onClick={() => {
                                    setEditingId(voice.id);
                                    setEditName(voice.display_name);
                                    setEditDesc(voice.description);
                                  }}
                                  title="Đổi tên / mô tả"
                                  className="rounded p-1.5 text-muted hover:bg-elevated hover:text-primary"
                                >
                                  <Pencil className="h-3.5 w-3.5" />
                                </button>
                                <button
                                  type="button"
                                  onClick={() => void handleDelete(voice)}
                                  title="Xoá giọng"
                                  className="rounded p-1.5 text-muted hover:bg-elevated"
                                  style={{ color: "var(--danger)" }}
                                >
                                  <Trash2 className="h-3.5 w-3.5" />
                                </button>
                              </>
                            ) : null}
                          </>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
