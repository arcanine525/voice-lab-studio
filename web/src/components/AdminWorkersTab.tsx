import { useState } from "react";
import {
  Activity,
  Check,
  Copy,
  Eye,
  EyeOff,
  Loader2,
  Pencil,
  PlugZap,
  Plus,
  Power,
  RefreshCw,
  Server,
  Trash2,
  X,
} from "lucide-react";
import { api } from "../lib/api";
import type { WorkerNode, WorkerProbeResult } from "../lib/types";

interface AdminWorkersTabProps {
  workers: WorkerNode[];
  loading: boolean;
  syncing: boolean;
  onSyncAll: () => void;
  onReload: () => Promise<void>;
  onNotice: (msg: string) => void;
  onError: (msg: string) => void;
}

const NATIVE_CMD =
  "VOICE_LAB_API_KEY=wk_your_secret uv run voice-lab-worker serve --host 0.0.0.0 --port 8000";
const DOCKER_CMD =
  "VOICE_LAB_API_KEY=wk_your_secret docker compose up -d --build   # inside voice-lab-worker/";

export function AdminWorkersTab({
  workers,
  loading,
  syncing,
  onSyncAll,
  onReload,
  onNotice,
  onError,
}: AdminWorkersTabProps) {
  const [showForm, setShowForm] = useState(false);
  const [editing, setEditing] = useState<WorkerNode | null>(null);
  const [name, setName] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [clearApiKey, setClearApiKey] = useState(false);
  const [isEnabled, setIsEnabled] = useState(true);
  const [showKey, setShowKey] = useState(false);

  const [saving, setSaving] = useState(false);
  const [testingForm, setTestingForm] = useState(false);
  const [probeResult, setProbeResult] = useState<WorkerProbeResult | null>(null);
  const [testingRowId, setTestingRowId] = useState<string | null>(null);
  const [rowProbes, setRowProbes] = useState<Record<string, WorkerProbeResult>>({});
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const openCreate = () => {
    setEditing(null);
    setName("");
    setBaseUrl("");
    setApiKey("");
    setClearApiKey(false);
    setIsEnabled(true);
    setShowKey(false);
    setProbeResult(null);
    setShowForm(true);
  };

  const openEdit = (w: WorkerNode) => {
    setEditing(w);
    setName(w.name);
    setBaseUrl(w.base_url);
    setApiKey("");
    setClearApiKey(false);
    setIsEnabled(w.is_enabled);
    setShowKey(false);
    setProbeResult(null);
    setShowForm(true);
  };

  const closeForm = () => {
    setShowForm(false);
    setEditing(null);
    setProbeResult(null);
  };

  const handleTestForm = async () => {
    if (!baseUrl.trim()) {
      onError("Hãy nhập URL của worker trước khi kiểm tra kết nối.");
      return;
    }
    onError("");
    setTestingForm(true);
    setProbeResult(null);
    try {
      const res = await api.adminTestWorker({
        base_url: baseUrl.trim(),
        api_key: clearApiKey ? "" : apiKey.trim() || undefined,
        worker_id: editing && !clearApiKey && !apiKey.trim() ? editing.id : undefined,
      });
      setProbeResult(res);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Kiểm tra kết nối thất bại.");
    } finally {
      setTestingForm(false);
    }
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    onError("");
    setSaving(true);
    try {
      if (editing) {
        await api.adminUpdateWorker(editing.id, {
          name: name.trim(),
          base_url: baseUrl.trim(),
          api_key: apiKey.trim() ? apiKey.trim() : undefined,
          clear_api_key: clearApiKey,
          is_enabled: isEnabled,
        });
        onNotice(`Đã cập nhật worker "${name.trim()}".`);
      } else {
        await api.adminCreateWorker({
          name: name.trim(),
          base_url: baseUrl.trim(),
          api_key: apiKey.trim(),
          is_enabled: isEnabled,
        });
        onNotice(`Đã thêm worker "${name.trim()}" vào cụm xử lý.`);
      }
      closeForm();
      await onReload();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Không thể lưu cấu hình worker.");
    } finally {
      setSaving(false);
    }
  };

  const handleToggleEnabled = async (w: WorkerNode) => {
    onError("");
    try {
      await api.adminUpdateWorker(w.id, { is_enabled: !w.is_enabled });
      onNotice(
        w.is_enabled
          ? `Đã tạm tắt worker "${w.name}".`
          : `Đã bật lại worker "${w.name}" trong cụm xử lý.`,
      );
      await onReload();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Không thể thay đổi trạng thái worker.");
    }
  };

  const handleDelete = async (w: WorkerNode) => {
    if (!window.confirm(`Xoá TTS worker "${w.name}" (${w.base_url}) khỏi hệ thống?`)) return;
    onError("");
    try {
      await api.adminDeleteWorker(w.id);
      onNotice(`Đã xoá worker "${w.name}".`);
      await onReload();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Xoá worker thất bại.");
    }
  };

  const handleTestRow = async (w: WorkerNode) => {
    onError("");
    setTestingRowId(w.id);
    try {
      const res = await api.adminTestWorker({ worker_id: w.id });
      setRowProbes((prev) => ({ ...prev, [w.id]: res }));
      if (res.online && res.auth_ok) {
        onNotice(
          `Worker "${w.name}" hoạt động tốt (${res.backend || "onnx"}, ${res.max_streams || 1} luồng, ${res.latency_ms ?? 0} ms).`,
        );
      } else if (res.online && !res.auth_ok) {
        onError(`Worker "${w.name}": ${res.error || "API Key không hợp lệ."}`);
      } else {
        onError(`Không kết nối được worker "${w.name}": ${res.error || "offline"}`);
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : "Kiểm tra worker thất bại.");
    } finally {
      setTestingRowId(null);
    }
  };

  const copyCommand = async (id: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(id);
      setTimeout(() => setCopiedId((cur) => (cur === id ? null : cur)), 1800);
    } catch {
      onError("Không thể sao chép vào clipboard.");
    }
  };

  const enabledWorkers = workers.filter((w) => w.is_enabled);
  const onlineWorkers = enabledWorkers.filter((w) => w.online);
  const totalStreams = onlineWorkers.reduce((sum, w) => sum + (w.max_streams || 0), 0);

  return (
    <div className="space-y-5">
      {/* Header & actions */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border bg-surface p-4">
        <div className="flex items-center gap-3">
          <div
            className="flex h-10 w-10 items-center justify-center rounded-lg"
            style={{
              backgroundColor:
                onlineWorkers.length > 0 ? "var(--success-soft)" : "var(--danger-soft)",
              color: onlineWorkers.length > 0 ? "var(--success)" : "var(--danger)",
            }}
          >
            <Server className="h-5 w-5" />
          </div>
          <div>
            <h2 className="text-sm font-semibold text-primary">
              Cụm TTS Workers ({onlineWorkers.length}/{enabledWorkers.length} đang online)
            </h2>
            <p className="text-xs text-muted">
              Tổng năng lực hiện tại:{" "}
              <span className="font-mono-num font-medium text-primary">{totalStreams} luồng</span> ·
              Tự động chia tải, failover khi bận/mất kết nối và auto re-enroll giọng clone theo từng
              máy.
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={onSyncAll}
            disabled={syncing || onlineWorkers.length === 0}
            className="flex items-center gap-1.5 rounded-md border bg-elevated px-3 py-1.5 text-xs font-medium text-primary hover:bg-canvas disabled:opacity-50"
          >
            {syncing ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <RefreshCw className="h-3.5 w-3.5" />
            )}
            Đồng bộ giọng tới tất cả Worker
          </button>
          <button
            type="button"
            onClick={openCreate}
            className="flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium text-white"
            style={{ backgroundColor: "var(--accent)" }}
          >
            <Plus className="h-3.5 w-3.5" />
            Thêm Worker
          </button>
        </div>
      </div>

      {/* Inline Create / Edit form (Basic settings only) */}
      {showForm ? (
        <form
          onSubmit={(e) => void handleSave(e)}
          className="space-y-4 rounded-lg border bg-surface p-5"
        >
          <div className="flex items-center justify-between border-b pb-3">
            <h3 className="text-sm font-semibold text-primary">
              {editing ? `Chỉnh sửa Worker: ${editing.name}` : "Thêm TTS Worker mới"}
            </h3>
            <button
              type="button"
              onClick={closeForm}
              className="rounded p-1 text-muted hover:bg-elevated hover:text-primary"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <div>
              <label className="mb-1.5 block text-xs font-medium text-primary">
                Tên hiển thị <span style={{ color: "var(--danger)" }}>*</span>
              </label>
              <input
                type="text"
                required
                maxLength={64}
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="VD: Mac M3 Studio, GPU RTX 4090, VPS #2"
                className="w-full rounded-md border bg-canvas px-3 py-2 text-xs text-primary outline-none focus:border-[var(--accent)]"
              />
            </div>

            <div>
              <label className="mb-1.5 block text-xs font-medium text-primary">
                URL Worker <span style={{ color: "var(--danger)" }}>*</span>
              </label>
              <input
                type="url"
                required
                maxLength={300}
                value={baseUrl}
                onChange={(e) => {
                  setBaseUrl(e.target.value);
                  setProbeResult(null);
                }}
                placeholder="http://192.168.1.50:8000 hoặc http://host.docker.internal:8000"
                className="font-mono-num w-full rounded-md border bg-canvas px-3 py-2 text-xs text-primary outline-none focus:border-[var(--accent)]"
              />
            </div>

            <div>
              <label className="mb-1.5 block text-xs font-medium text-primary">
                Worker API Key{" "}
                <span className="font-normal text-muted">
                  ({editing?.has_api_key ? "để trống nếu giữ key cũ" : "tuỳ chọn — khuyên dùng khi khác máy"})
                </span>
              </label>
              <div className="relative">
                <input
                  type={showKey ? "text" : "password"}
                  maxLength={256}
                  disabled={clearApiKey}
                  value={apiKey}
                  onChange={(e) => {
                    setApiKey(e.target.value);
                    setProbeResult(null);
                  }}
                  placeholder={
                    editing?.has_api_key
                      ? `Đang lưu (${editing.api_key_preview}) — nhập key mới để thay`
                      : "Khớp với VOICE_LAB_API_KEY trên máy worker"
                  }
                  className="font-mono-num w-full rounded-md border bg-canvas py-2 pl-3 pr-9 text-xs text-primary outline-none focus:border-[var(--accent)] disabled:opacity-50"
                />
                <button
                  type="button"
                  onClick={() => setShowKey((s) => !s)}
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 text-muted hover:text-primary"
                  aria-label="Hiện/ẩn API key"
                >
                  {showKey ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                </button>
              </div>
              {editing?.has_api_key ? (
                <label className="mt-2 inline-flex items-center gap-2 text-[11px] text-muted">
                  <input
                    type="checkbox"
                    checked={clearApiKey}
                    onChange={(e) => {
                      setClearApiKey(e.target.checked);
                      if (e.target.checked) setApiKey("");
                      setProbeResult(null);
                    }}
                  />
                  Xoá API Key đã lưu (kết nối không cần xác thực)
                </label>
              ) : null}
            </div>

            <div className="flex flex-col justify-center">
              <label className="inline-flex cursor-pointer items-center gap-2.5 text-xs font-medium text-primary">
                <input
                  type="checkbox"
                  checked={isEnabled}
                  onChange={(e) => setIsEnabled(e.target.checked)}
                />
                Bật worker này trong cụm điều phối ngay sau khi lưu
              </label>
              <p className="mt-1 text-[11px] text-muted">
                Có thể tạm tắt bất cứ lúc nào khi bảo trì mà không mất cấu hình URL &amp; API Key.
              </p>
            </div>
          </div>

          {/* Live Test Connection preview */}
          {probeResult ? (
            <div
              className="rounded-md px-3.5 py-2.5 text-xs"
              style={
                probeResult.online && probeResult.auth_ok
                  ? { backgroundColor: "var(--success-soft)", color: "var(--success)" }
                  : { backgroundColor: "var(--danger-soft)", color: "var(--danger)" }
              }
            >
              {probeResult.online && probeResult.auth_ok ? (
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                  <span className="font-semibold">Kết nối &amp; xác thực thành công</span>
                  <span className="font-mono-num">
                    Engine: {(probeResult.backend || "onnx").toUpperCase()}
                  </span>
                  <span className="font-mono-num">
                    Luồng: {probeResult.active ?? 0}/{probeResult.max_streams ?? 1}
                  </span>
                  {probeResult.latency_ms !== undefined ? (
                    <span className="font-mono-num">Ping: {probeResult.latency_ms} ms</span>
                  ) : null}
                  {probeResult.voices_count !== undefined ? (
                    <span className="font-mono-num">{probeResult.voices_count} giọng</span>
                  ) : null}
                </div>
              ) : (
                <div>
                  <span className="font-semibold">
                    {probeResult.online ? "Lỗi xác thực API Key: " : "Không kết nối được worker: "}
                  </span>
                  <span>{probeResult.error || "offline"}</span>
                </div>
              )}
            </div>
          ) : null}

          <div className="flex flex-wrap items-center justify-between gap-2 border-t pt-3">
            <button
              type="button"
              onClick={() => void handleTestForm()}
              disabled={testingForm || !baseUrl.trim()}
              className="flex items-center gap-1.5 rounded-md border bg-elevated px-3 py-1.5 text-xs font-medium text-primary hover:bg-canvas disabled:opacity-50"
            >
              {testingForm ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <PlugZap className="h-3.5 w-3.5" />
              )}
              Kiểm tra kết nối
            </button>

            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={closeForm}
                className="rounded-md border px-3 py-1.5 text-xs text-muted hover:bg-elevated hover:text-primary"
              >
                Huỷ
              </button>
              <button
                type="submit"
                disabled={saving}
                className="flex items-center gap-1.5 rounded-md px-4 py-1.5 text-xs font-medium text-white disabled:opacity-50"
                style={{ backgroundColor: "var(--accent)" }}
              >
                {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
                {editing ? "Lưu thay đổi" : "Lưu Worker"}
              </button>
            </div>
          </div>
        </form>
      ) : null}

      {/* Worker List */}
      <div className="overflow-x-auto rounded-lg border bg-surface">
        {loading ? (
          <div className="space-y-2 p-4">
            <div className="skeleton h-12" />
            <div className="skeleton h-12" />
          </div>
        ) : workers.length === 0 ? (
          <div className="p-8 text-center text-xs text-muted">
            Chưa có TTS worker nào. Bấm <strong>Thêm Worker</strong> để kết nối máy chạy{" "}
            <code className="font-mono-num">voice-lab serve</code>.
          </div>
        ) : (
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b bg-elevated text-[11px] font-medium text-muted">
                <th className="px-4 py-2.5">Trạng thái</th>
                <th className="px-4 py-2.5">Worker &amp; URL</th>
                <th className="px-4 py-2.5">Xác thực</th>
                <th className="px-4 py-2.5">Engine</th>
                <th className="px-4 py-2.5">Luồng / Hàng đợi</th>
                <th className="px-4 py-2.5">Độ trễ</th>
                <th className="px-4 py-2.5 text-right">Thao tác</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {workers.map((w) => {
                const probe = rowProbes[w.id];
                const statusBadge = !w.is_enabled
                  ? { label: "Đang tắt", bg: "var(--bg-elevated)", color: "var(--text-muted)" }
                  : w.online
                    ? { label: "Online", bg: "var(--success-soft)", color: "var(--success)" }
                    : { label: "Offline", bg: "var(--danger-soft)", color: "var(--danger)" };

                return (
                  <tr key={w.id} className="hover:bg-elevated/40">
                    <td className="px-4 py-3 align-top">
                      <span
                        className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] font-medium"
                        style={{ backgroundColor: statusBadge.bg, color: statusBadge.color }}
                      >
                        <Activity className="h-3 w-3" />
                        {statusBadge.label}
                      </span>
                      {w.in_cooldown ? (
                        <div className="mt-1 text-[10px]" style={{ color: "var(--warn)" }}>
                          Đang tạm nghỉ (cooldown)
                        </div>
                      ) : null}
                    </td>

                    <td className="px-4 py-3 align-top">
                      <div className="font-medium text-primary">{w.name}</div>
                      <div className="font-mono-num mt-0.5 text-[11px] text-muted">{w.base_url}</div>
                      {w.is_enabled && !w.online && w.error ? (
                        <div
                          className="mt-1 max-w-md truncate text-[11px]"
                          style={{ color: "var(--danger)" }}
                          title={w.error}
                        >
                          {w.error}
                        </div>
                      ) : null}
                      {probe && probe.online && !probe.auth_ok ? (
                        <div className="mt-1 text-[11px]" style={{ color: "var(--danger)" }}>
                          {probe.error}
                        </div>
                      ) : null}
                    </td>

                    <td className="px-4 py-3 align-top">
                      {w.has_api_key ? (
                        <span className="font-mono-num rounded bg-elevated px-2 py-0.5 text-[11px] text-primary">
                          Key {w.api_key_preview}
                        </span>
                      ) : (
                        <span className="text-[11px] text-muted">Không dùng key</span>
                      )}
                    </td>

                    <td className="font-mono-num px-4 py-3 align-top uppercase text-primary">
                      {w.online ? w.backend || "onnx" : "—"}
                    </td>

                    <td className="font-mono-num px-4 py-3 align-top text-primary">
                      {w.online ? (
                        <div>
                          {w.active} / {w.max_streams}
                          {w.waiting > 0 ? (
                            <span className="ml-1.5 text-[11px] text-muted">
                              (+{w.waiting} chờ)
                            </span>
                          ) : null}
                        </div>
                      ) : (
                        "—"
                      )}
                    </td>

                    <td className="font-mono-num px-4 py-3 align-top text-muted">
                      {w.online && w.latency_ms !== null ? `${w.latency_ms} ms` : "—"}
                    </td>

                    <td className="px-4 py-3 align-top text-right">
                      <div className="inline-flex items-center gap-1">
                        <button
                          type="button"
                          onClick={() => void handleTestRow(w)}
                          disabled={testingRowId === w.id}
                          title="Kiểm tra kết nối & API Key"
                          className="rounded border bg-elevated p-1.5 text-muted hover:text-primary disabled:opacity-50"
                        >
                          {testingRowId === w.id ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <PlugZap className="h-3.5 w-3.5" />
                          )}
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleToggleEnabled(w)}
                          title={w.is_enabled ? "Tạm tắt worker" : "Bật worker"}
                          className="rounded border bg-elevated p-1.5 text-muted hover:text-primary"
                          style={w.is_enabled ? { color: "var(--success)" } : undefined}
                        >
                          <Power className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => openEdit(w)}
                          title="Chỉnh sửa"
                          className="rounded border bg-elevated p-1.5 text-muted hover:text-primary"
                        >
                          <Pencil className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleDelete(w)}
                          title="Xoá worker"
                          className="rounded border bg-elevated p-1.5 text-muted hover:text-[var(--danger)]"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>

      {/* Standalone Worker Quick Guide */}
      <div className="rounded-lg border bg-surface p-4 text-xs">
        <div className="font-semibold text-primary">
          Chạy thêm Worker trên bất kỳ máy nào (Mac / Linux / GPU / Docker)
        </div>
        <p className="mt-1 text-[11px] text-muted">
          Khởi chạy worker độc lập trên máy phụ rồi nhập URL (VD{" "}
          <code className="font-mono-num">http://192.168.1.50:8000</code>, IP Tailscale{" "}
          <code className="font-mono-num">http://100.x.y.z:8000</code>, hoặc{" "}
          <code className="font-mono-num">http://host.docker.internal:8000</code> nếu worker chạy
          trực tiếp trên cùng máy host với Docker Studio).
        </p>

        <div className="mt-3 grid grid-cols-1 gap-3 lg:grid-cols-2">
          <div className="rounded-md border bg-canvas p-3">
            <div className="mb-1.5 flex items-center justify-between">
              <span className="text-[11px] font-medium text-primary">
                Cách 1 — Chạy trực tiếp (khuyên dùng trên Mac Apple Silicon / máy có CUDA)
              </span>
              <button
                type="button"
                onClick={() => void copyCommand("native", NATIVE_CMD)}
                className="inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11px] text-muted hover:bg-elevated hover:text-primary"
              >
                {copiedId === "native" ? (
                  <>
                    <Check className="h-3 w-3" style={{ color: "var(--success)" }} />
                    Đã chép
                  </>
                ) : (
                  <>
                    <Copy className="h-3 w-3" />
                    Chép
                  </>
                )}
              </button>
            </div>
            <code className="font-mono-num block overflow-x-auto whitespace-nowrap text-[11px] text-muted">
              {NATIVE_CMD}
            </code>
          </div>

          <div className="rounded-md border bg-canvas p-3">
            <div className="mb-1.5 flex items-center justify-between">
              <span className="text-[11px] font-medium text-primary">
                Cách 2 — Chạy bằng Docker độc lập (không cần chạy Web/Backend)
              </span>
              <button
                type="button"
                onClick={() => void copyCommand("docker", DOCKER_CMD)}
                className="inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11px] text-muted hover:bg-elevated hover:text-primary"
              >
                {copiedId === "docker" ? (
                  <>
                    <Check className="h-3 w-3" style={{ color: "var(--success)" }} />
                    Đã chép
                  </>
                ) : (
                  <>
                    <Copy className="h-3 w-3" />
                    Chép
                  </>
                )}
              </button>
            </div>
            <code className="font-mono-num block overflow-x-auto whitespace-nowrap text-[11px] text-muted">
              {DOCKER_CMD}
            </code>
          </div>
        </div>
      </div>
    </div>
  );
}
