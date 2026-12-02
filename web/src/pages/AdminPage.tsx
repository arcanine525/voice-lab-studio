import { useCallback, useEffect, useState } from "react";
import { Navigate } from "react-router-dom";
import {
  Activity,
  AlertCircle,
  Check,
  KeyRound,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  Search,
  Server,
  Star,
  Trash2,
  UserCheck,
  X,
} from "lucide-react";
import { AdminWorkersTab } from "../components/AdminWorkersTab";
import { useAuth } from "../context/AuthContext";
import { usePlayer } from "../context/PlayerContext";
import { api } from "../lib/api";
import {
  formatDateTime,
  formatNumber,
  formatShortSeconds,
  scopeLabel,
  statusLabel,
} from "../lib/format";
import type { AdminOverview, ApiKey, AuditLog, User, Voice, WorkerNode } from "../lib/types";

type AdminTab = "overview" | "workers" | "users" | "voices" | "keys" | "logs";

export function AdminPage() {
  const { user: currentUser, refreshMe } = useAuth();
  const { playTrack } = usePlayer();

  const [tab, setTab] = useState<AdminTab>("overview");
  const [overview, setOverview] = useState<AdminOverview | null>(null);
  const [workers, setWorkers] = useState<WorkerNode[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [voices, setVoices] = useState<Voice[]>([]);
  const [apiKeys, setApiKeys] = useState<ApiKey[]>([]);
  const [logs, setLogs] = useState<AuditLog[]>([]);
  const [logsTotal, setLogsTotal] = useState(0);

  const [userFilter, setUserFilter] = useState<string>("");
  const [userQuery, setUserQuery] = useState("");
  const [voiceScope, setVoiceScope] = useState<string>("");
  const [logAction, setLogAction] = useState("");
  const [logUser, setLogUser] = useState("");

  const [loading, setLoading] = useState(true);
  const [syncing, setSyncing] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Create user inline panel
  const [showCreateUser, setShowCreateUser] = useState(false);
  const [newUser, setNewUser] = useState({
    username: "",
    email: "",
    display_name: "",
    password: "",
    role: "member" as "admin" | "member",
    max_cloned_voices: 5,
    max_chars_per_request: 5000,
  });

  // Edit user modal/row
  const [editUser, setEditUser] = useState<User | null>(null);
  const [resetTarget, setResetTarget] = useState<User | null>(null);
  const [resetPw, setResetPw] = useState("");

  const loadTab = useCallback(async () => {
    setError(null);
    setLoading(true);
    try {
      if (tab === "overview") {
        setOverview(await api.adminOverview());
      } else if (tab === "workers") {
        const res = await api.adminListWorkers();
        setWorkers(res.workers);
      } else if (tab === "users") {
        const res = await api.adminListUsers({
          status: userFilter || undefined,
          q: userQuery.trim() || undefined,
        });
        setUsers(res.users);
      } else if (tab === "voices") {
        const res = await api.adminListVoices(voiceScope || undefined);
        setVoices(res.voices);
      } else if (tab === "keys") {
        const res = await api.adminListApiKeys();
        setApiKeys(res.keys);
      } else {
        const res = await api.adminAuditLogs({
          action: logAction || undefined,
          username: logUser.trim() || undefined,
          limit: 100,
        });
        setLogs(res.items);
        setLogsTotal(res.total);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Không tải được dữ liệu quản trị.");
    } finally {
      setLoading(false);
    }
  }, [tab, userFilter, userQuery, voiceScope, logAction, logUser]);

  useEffect(() => {
    if (currentUser?.role !== "admin") return;
    void loadTab();
  }, [currentUser?.role, loadTab]);

  if (currentUser?.role !== "admin") {
    return <Navigate to="/studio" replace />;
  }

  const handleApprove = async (u: User) => {
    setError(null);
    try {
      await api.adminApproveUser(u.id);
      setNotice(`Đã phê duyệt tài khoản @${u.username}.`);
      await loadTab();
      await refreshMe();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Phê duyệt thất bại.");
    }
  };

  const handleCreateUser = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await api.adminCreateUser(newUser);
      setNotice(`Đã tạo tài khoản @${newUser.username}.`);
      setNewUser({
        username: "",
        email: "",
        display_name: "",
        password: "",
        role: "member",
        max_cloned_voices: 5,
        max_chars_per_request: 5000,
      });
      setShowCreateUser(false);
      await loadTab();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Tạo tài khoản thất bại.");
    }
  };

  const handleSaveUser = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editUser) return;
    setError(null);
    try {
      await api.adminUpdateUser(editUser.id, {
        display_name: editUser.display_name,
        role: editUser.role,
        status: editUser.status,
        max_cloned_voices: editUser.max_cloned_voices,
        max_chars_per_request: editUser.max_chars_per_request,
      });
      setNotice(`Đã cập nhật tài khoản @${editUser.username}.`);
      setEditUser(null);
      await loadTab();
      await refreshMe();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Cập nhật thất bại.");
    }
  };

  const handleResetPassword = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!resetTarget) return;
    setError(null);
    try {
      await api.adminResetPassword(resetTarget.id, resetPw);
      setNotice(`Đã đặt lại mật khẩu cho @${resetTarget.username}.`);
      setResetTarget(null);
      setResetPw("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Đặt lại mật khẩu thất bại.");
    }
  };

  const handleDeleteUser = async (u: User) => {
    if (!window.confirm(`Xoá vĩnh viễn tài khoản @${u.username} cùng giọng riêng và lịch sử audio?`)) {
      return;
    }
    setError(null);
    try {
      await api.adminDeleteUser(u.id);
      setNotice(`Đã xoá tài khoản @${u.username}.`);
      await loadTab();
      await refreshMe();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Xoá tài khoản thất bại.");
    }
  };

  const handleSyncWorker = async () => {
    setError(null);
    setSyncing(true);
    try {
      const res = await api.adminSyncVoices();
      setNotice(
        `Đã đồng bộ ${res.workers_synced ?? 1} worker: ${res.presets_synced} giọng hệ thống, ${res.cloned_synced} lượt re-enroll giọng clone.` +
          (res.errors.length ? ` (${res.errors.length} lỗi)` : ""),
      );
      await loadTab();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Đồng bộ worker thất bại.");
    } finally {
      setSyncing(false);
    }
  };

  const handleToggleVoiceEnabled = async (v: Voice) => {
    setError(null);
    try {
      await api.adminUpdateVoice(v.id, { is_enabled: !v.is_enabled });
      await loadTab();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Cập nhật trạng thái giọng thất bại.");
    }
  };

  const handleSetDefaultVoice = async (v: Voice) => {
    setError(null);
    try {
      await api.adminUpdateVoice(v.id, { is_default: true });
      setNotice(`Đã đặt "${v.display_name}" làm giọng mặc định.`);
      await loadTab();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Không thể đặt làm mặc định.");
    }
  };

  const handleToggleVoiceScope = async (v: Voice) => {
    const nextScope = v.scope === "shared" ? "private" : "shared";
    setError(null);
    try {
      await api.adminUpdateVoice(v.id, { scope: nextScope });
      setNotice(
        `Đã chuyển "${v.display_name}" sang ${nextScope === "shared" ? "Dùng chung" : "Cá nhân"}.`,
      );
      await loadTab();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Chuyển phạm vi thất bại.");
    }
  };

  const handleDeleteVoice = async (v: Voice) => {
    if (!window.confirm(`Xoá giọng "${v.display_name}" khỏi hệ thống?`)) return;
    setError(null);
    try {
      await api.adminDeleteVoice(v.id);
      setNotice(`Đã xoá giọng "${v.display_name}".`);
      await loadTab();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Xoá giọng thất bại.");
    }
  };

  const handleRevokeApiKey = async (k: ApiKey) => {
    if (
      !window.confirm(
        `Thu hồi API Key "${k.name}" của @${k.owner_username || "user"}? Mọi agent đang dùng key này sẽ bị ngắt ngay.`,
      )
    ) {
      return;
    }
    setError(null);
    try {
      await api.adminRevokeApiKey(k.id);
      setNotice(`Đã thu hồi API Key "${k.name}".`);
      await loadTab();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Thu hồi API Key thất bại.");
    }
  };

  const pendingUsers = users.filter((u) => u.status === "pending");

  return (
    <div className="space-y-5">
      {/* Sub-navigation */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b pb-3">
        <div className="inline-flex rounded-md border bg-surface p-1 text-xs">
          {(
            [
              ["overview", "Tổng quan"],
              ["workers", "Workers"],
              ["users", "Tài khoản"],
              ["voices", "Kho giọng nói"],
              ["keys", "API Keys"],
              ["logs", "Nhật ký hoạt động"],
            ] as const
          ).map(([val, label]) => (
            <button
              key={val}
              type="button"
              onClick={() => {
                setNotice(null);
                setTab(val);
              }}
              className="rounded px-3 py-1.5 font-medium transition-colors"
              style={
                tab === val
                  ? { backgroundColor: "var(--accent-soft)", color: "var(--accent)" }
                  : { color: "var(--text-muted)" }
              }
            >
              {label}
            </button>
          ))}
        </div>

        <button
          type="button"
          onClick={() => void loadTab()}
          className="flex items-center gap-1.5 rounded-md border bg-surface px-3 py-1.5 text-xs text-muted hover:bg-elevated hover:text-primary"
        >
          <RefreshCw className="h-3.5 w-3.5" />
          Làm mới
        </button>
      </div>

      {notice ? (
        <div
          className="flex items-center justify-between rounded-md px-3.5 py-2.5 text-xs"
          style={{ backgroundColor: "var(--success-soft)", color: "var(--success)" }}
        >
          <span>{notice}</span>
          <button type="button" onClick={() => setNotice(null)}>
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      ) : null}

      {error ? (
        <div
          className="flex items-center gap-2 rounded-md px-3.5 py-2.5 text-xs"
          style={{ backgroundColor: "var(--danger-soft)", color: "var(--danger)" }}
        >
          <AlertCircle className="h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      ) : null}

      {/* TAB 1: OVERVIEW */}
      {tab === "overview" ? (
        loading || !overview ? (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
            <div className="skeleton h-28" />
            <div className="skeleton h-28" />
            <div className="skeleton h-28" />
            <div className="skeleton h-28" />
          </div>
        ) : (
          <div className="space-y-5">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
              <div className="rounded-lg border bg-surface p-4">
                <div className="text-xs text-muted">Tài khoản</div>
                <div className="font-mono-num mt-1.5 text-2xl font-semibold text-primary">
                  {overview.users.total}
                </div>
                <div className="mt-2 flex flex-wrap gap-2 text-[11px] text-muted">
                  <span>{overview.users.active} hoạt động</span>
                  {overview.users.pending > 0 ? (
                    <button
                      type="button"
                      onClick={() => {
                        setUserFilter("pending");
                        setTab("users");
                      }}
                      className="font-medium underline"
                      style={{ color: "var(--warn)" }}
                    >
                      {overview.users.pending} chờ duyệt
                    </button>
                  ) : (
                    <span>0 chờ duyệt</span>
                  )}
                </div>
              </div>

              <div className="rounded-lg border bg-surface p-4">
                <div className="text-xs text-muted">Kho giọng nói</div>
                <div className="font-mono-num mt-1.5 text-2xl font-semibold text-primary">
                  {overview.voices.total}
                </div>
                <div className="mt-2 text-[11px] text-muted">
                  {overview.voices.preset_enabled}/{overview.voices.preset} preset ·{" "}
                  {overview.voices.shared} chung · {overview.voices.private} cá nhân
                </div>
              </div>

              <div className="rounded-lg border bg-surface p-4">
                <div className="text-xs text-muted">Lượt tạo audio (7 ngày)</div>
                <div className="font-mono-num mt-1.5 text-2xl font-semibold text-primary">
                  {formatNumber(overview.generations_7d.count)}
                </div>
                <div className="font-mono-num mt-2 text-[11px] text-muted">
                  Web {overview.generations_7d.web_count} · MCP {overview.generations_7d.mcp_count}{" "}
                  · {formatShortSeconds(overview.generations_7d.audio_seconds)}
                </div>
              </div>

              <div className="rounded-lg border bg-surface p-4">
                <div className="text-xs text-muted">Tổng tích luỹ</div>
                <div className="font-mono-num mt-1.5 text-2xl font-semibold text-primary">
                  {formatNumber(overview.generations_total.count)}
                </div>
                <div className="font-mono-num mt-2 text-[11px] text-muted">
                  Tổng thời lượng: {formatShortSeconds(overview.generations_total.audio_seconds)}
                </div>
              </div>
            </div>

            {/* Live TTS Workers status card */}
            <div className="rounded-lg border bg-surface p-5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-2.5">
                  <Activity
                    className="h-5 w-5"
                    style={{
                      color: overview.worker.online ? "var(--success)" : "var(--danger)",
                    }}
                  />
                  <div>
                    <h2 className="text-sm font-semibold text-primary">
                      Cụm TTS Workers ({overview.worker.online_workers ?? (overview.worker.online ? 1 : 0)}/
                      {overview.worker.enabled_workers ?? 1} online)
                    </h2>
                    <p className="font-mono-num text-xs text-muted">{overview.worker.url}</p>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => {
                      setNotice(null);
                      setTab("workers");
                    }}
                    className="flex items-center gap-1.5 rounded-md border bg-elevated px-3 py-1.5 text-xs font-medium text-primary hover:bg-canvas"
                  >
                    <Server className="h-3.5 w-3.5" />
                    Quản lý Workers
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleSyncWorker()}
                    disabled={syncing || !overview.worker.online}
                    className="flex items-center gap-1.5 rounded-md border bg-elevated px-3 py-1.5 text-xs font-medium text-primary hover:bg-canvas disabled:opacity-50"
                  >
                    {syncing ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <RefreshCw className="h-3.5 w-3.5" />
                    )}
                    Đồng bộ Preset &amp; Re-enroll giọng clone
                  </button>
                </div>
              </div>

              {overview.worker.online ? (
                <div className="mt-4 grid grid-cols-2 gap-3 border-t pt-4 sm:grid-cols-4">
                  <div>
                    <div className="text-[11px] text-muted">Backend Engine</div>
                    <div className="font-mono-num mt-0.5 text-sm font-medium uppercase text-primary">
                      {overview.worker.backend || "onnx"}
                    </div>
                  </div>
                  <div>
                    <div className="text-[11px] text-muted">Luồng đang chạy</div>
                    <div className="font-mono-num mt-0.5 text-sm font-medium text-primary">
                      {overview.worker.active ?? 0} / {overview.worker.max_streams ?? 1}
                    </div>
                  </div>
                  <div>
                    <div className="text-[11px] text-muted">Hàng đợi (waiting)</div>
                    <div className="font-mono-num mt-0.5 text-sm font-medium text-primary">
                      {overview.worker.waiting ?? 0}
                    </div>
                  </div>
                  <div>
                    <div className="text-[11px] text-muted">Sample Rate gốc</div>
                    <div className="font-mono-num mt-0.5 text-sm font-medium text-primary">
                      {formatNumber(overview.worker.sample_rate ?? 48000)} Hz
                    </div>
                  </div>
                </div>
              ) : (
                <div
                  className="mt-4 rounded-md p-3 text-xs"
                  style={{ backgroundColor: "var(--danger-soft)", color: "var(--danger)" }}
                >
                  Không kết nối được TTS Worker nào ({overview.worker.error || "offline"}). Hãy kiểm
                  tra tab <strong>Workers</strong> hoặc chạy{" "}
                  <code className="font-mono-num">uv run voice-lab serve</code>.
                </div>
              )}

              {overview.worker.workers && overview.worker.workers.length > 0 ? (
                <div className="mt-4 flex flex-wrap gap-2 border-t pt-3">
                  {overview.worker.workers.map((w) => (
                    <button
                      key={w.id}
                      type="button"
                      onClick={() => {
                        setNotice(null);
                        setTab("workers");
                      }}
                      className="inline-flex items-center gap-2 rounded-md border bg-canvas px-2.5 py-1.5 text-[11px] hover:bg-elevated"
                    >
                      <span
                        className="h-2 w-2 rounded-full"
                        style={{
                          backgroundColor: !w.is_enabled
                            ? "var(--text-muted)"
                            : w.online
                              ? "var(--success)"
                              : "var(--danger)",
                        }}
                      />
                      <span className="font-medium text-primary">{w.name}</span>
                      <span className="font-mono-num text-muted">{w.base_url}</span>
                      {w.online ? (
                        <span className="font-mono-num text-muted">
                          ({w.active}/{w.max_streams})
                        </span>
                      ) : null}
                    </button>
                  ))}
                </div>
              ) : null}
            </div>

            {/* Per-user Web vs MCP usage table (7 days) */}
            <div className="overflow-x-auto rounded-lg border bg-surface">
              <div className="border-b px-4 py-3">
                <h2 className="text-sm font-semibold text-primary">
                  Mức sử dụng theo tài khoản (7 ngày gần nhất)
                </h2>
              </div>
              {overview.usage_by_user_7d.length === 0 ? (
                <div className="p-5 text-center text-xs text-muted">
                  Chưa có lượt tạo audio nào trong 7 ngày gần nhất.
                </div>
              ) : (
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b bg-elevated text-[11px] font-medium text-muted">
                      <th className="px-4 py-2.5">Tài khoản</th>
                      <th className="px-4 py-2.5">Web Studio</th>
                      <th className="px-4 py-2.5">MCP Agent</th>
                      <th className="px-4 py-2.5">Tổng lượt</th>
                      <th className="px-4 py-2.5">Tổng ký tự</th>
                      <th className="px-4 py-2.5 text-right">Tổng thời lượng</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y">
                    {overview.usage_by_user_7d.map((row) => (
                      <tr key={row.user_id} className="hover:bg-elevated/40">
                        <td className="px-4 py-2.5">
                          <span className="font-medium text-primary">{row.display_name}</span>
                          <span className="ml-1.5 text-muted">@{row.username}</span>
                        </td>
                        <td className="font-mono-num px-4 py-2.5 text-muted">{row.web_count}</td>
                        <td className="font-mono-num px-4 py-2.5 text-primary">{row.mcp_count}</td>
                        <td className="font-mono-num px-4 py-2.5 font-medium text-primary">
                          {row.total_count}
                        </td>
                        <td className="font-mono-num px-4 py-2.5 text-muted">
                          {formatNumber(row.total_chars)}
                        </td>
                        <td className="font-mono-num px-4 py-2.5 text-right text-muted">
                          {formatShortSeconds(row.audio_seconds)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </div>
        )
      ) : null}

      {/* TAB 2: WORKERS */}
      {tab === "workers" ? (
        <AdminWorkersTab
          workers={workers}
          loading={loading}
          syncing={syncing}
          onSyncAll={() => void handleSyncWorker()}
          onReload={loadTab}
          onNotice={(msg) => setNotice(msg || null)}
          onError={(msg) => setError(msg || null)}
        />
      ) : null}

      {/* TAB 3: USERS */}
      {tab === "users" ? (
        <div className="space-y-4">
          {/* Pending approval queue */}
          {pendingUsers.length > 0 ? (
            <div
              className="rounded-lg border p-4"
              style={{ backgroundColor: "var(--warn-soft)", borderColor: "transparent" }}
            >
              <div className="mb-2.5 text-xs font-semibold" style={{ color: "var(--warn)" }}>
                Có {pendingUsers.length} tài khoản mới đang chờ phê duyệt
              </div>
              <div className="space-y-2">
                {pendingUsers.map((u) => (
                  <div
                    key={u.id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-md border bg-surface px-3 py-2 text-xs"
                  >
                    <div>
                      <span className="font-medium text-primary">{u.display_name}</span>
                      <span className="ml-2 text-muted">
                        @{u.username} · {u.email}
                      </span>
                      <span className="ml-2 text-subtle">· {formatDateTime(u.created_at)}</span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => void handleApprove(u)}
                        className="flex items-center gap-1 rounded px-2.5 py-1 font-medium text-white"
                        style={{ backgroundColor: "var(--success)" }}
                      >
                        <UserCheck className="h-3.5 w-3.5" />
                        Phê duyệt
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleDeleteUser(u)}
                        className="rounded border px-2 py-1 text-muted hover:bg-elevated"
                        style={{ color: "var(--danger)" }}
                      >
                        Từ chối
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          ) : null}

          {/* Toolbar */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative w-56">
                <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-subtle" />
                <input
                  type="text"
                  value={userQuery}
                  onChange={(e) => setUserQuery(e.target.value)}
                  placeholder="Tìm username, email..."
                  className="w-full rounded-md border bg-surface py-1.5 pl-8 pr-3 text-xs text-primary"
                />
              </div>
              <select
                value={userFilter}
                onChange={(e) => setUserFilter(e.target.value)}
                className="rounded-md border bg-surface px-2.5 py-1.5 text-xs text-primary"
              >
                <option value="">Mọi trạng thái</option>
                <option value="pending">Chờ duyệt</option>
                <option value="active">Hoạt động</option>
                <option value="disabled">Đã khoá</option>
              </select>
            </div>

            <button
              type="button"
              onClick={() => setShowCreateUser((v) => !v)}
              className="flex items-center gap-1.5 rounded-md px-3.5 py-1.5 text-xs font-medium text-white"
              style={{ backgroundColor: "var(--accent)" }}
            >
              {showCreateUser ? <X className="h-3.5 w-3.5" /> : <Plus className="h-3.5 w-3.5" />}
              {showCreateUser ? "Đóng form" : "Tạo tài khoản"}
            </button>
          </div>

          {showCreateUser ? (
            <form onSubmit={handleCreateUser} className="rounded-lg border bg-surface p-4">
              <h3 className="mb-3 text-sm font-semibold text-primary">
                Tạo tài khoản mới (kích hoạt ngay)
              </h3>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <input
                  required
                  placeholder="Username *"
                  value={newUser.username}
                  onChange={(e) => setNewUser({ ...newUser, username: e.target.value })}
                  className="rounded-md border bg-elevated px-3 py-1.5 text-xs text-primary"
                />
                <input
                  required
                  type="email"
                  placeholder="Email *"
                  value={newUser.email}
                  onChange={(e) => setNewUser({ ...newUser, email: e.target.value })}
                  className="rounded-md border bg-elevated px-3 py-1.5 text-xs text-primary"
                />
                <input
                  required
                  placeholder="Tên hiển thị *"
                  value={newUser.display_name}
                  onChange={(e) => setNewUser({ ...newUser, display_name: e.target.value })}
                  className="rounded-md border bg-elevated px-3 py-1.5 text-xs text-primary"
                />
                <input
                  required
                  type="password"
                  minLength={6}
                  placeholder="Mật khẩu (>=6 ký tự) *"
                  value={newUser.password}
                  onChange={(e) => setNewUser({ ...newUser, password: e.target.value })}
                  className="rounded-md border bg-elevated px-3 py-1.5 text-xs text-primary"
                />
                <select
                  value={newUser.role}
                  onChange={(e) =>
                    setNewUser({ ...newUser, role: e.target.value as "admin" | "member" })
                  }
                  className="rounded-md border bg-elevated px-3 py-1.5 text-xs text-primary"
                >
                  <option value="member">Member</option>
                  <option value="admin">Admin</option>
                </select>
                <div className="flex items-center gap-2 rounded-md border bg-elevated px-3 py-1.5 text-xs">
                  <span className="text-muted">Max giọng:</span>
                  <input
                    type="number"
                    min={0}
                    max={500}
                    value={newUser.max_cloned_voices}
                    onChange={(e) =>
                      setNewUser({ ...newUser, max_cloned_voices: Number(e.target.value) })
                    }
                    className="font-mono-num w-16 bg-transparent text-primary focus:outline-none"
                  />
                </div>
                <div className="flex items-center gap-2 rounded-md border bg-elevated px-3 py-1.5 text-xs">
                  <span className="text-muted">Max ký tự:</span>
                  <input
                    type="number"
                    min={100}
                    max={50000}
                    step={500}
                    value={newUser.max_chars_per_request}
                    onChange={(e) =>
                      setNewUser({ ...newUser, max_chars_per_request: Number(e.target.value) })
                    }
                    className="font-mono-num w-20 bg-transparent text-primary focus:outline-none"
                  />
                </div>
                <button
                  type="submit"
                  className="rounded-md px-4 py-1.5 text-xs font-medium text-white"
                  style={{ backgroundColor: "var(--accent)" }}
                >
                  Tạo ngay
                </button>
              </div>
            </form>
          ) : null}

          <div className="overflow-x-auto rounded-lg border bg-surface">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b bg-elevated text-[11px] font-medium text-muted">
                  <th className="px-4 py-2.5">Tài khoản</th>
                  <th className="px-4 py-2.5">Vai trò</th>
                  <th className="px-4 py-2.5">Trạng thái</th>
                  <th className="px-4 py-2.5">Quota (Giọng / Ký tự)</th>
                  <th className="px-4 py-2.5">Lượt tạo</th>
                  <th className="px-4 py-2.5">Đăng nhập cuối</th>
                  <th className="px-4 py-2.5 text-right">Thao tác</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {users.map((u) => (
                  <tr key={u.id} className="hover:bg-elevated/40">
                    <td className="px-4 py-3">
                      <div className="font-medium text-primary">{u.display_name}</div>
                      <div className="text-[11px] text-muted">
                        @{u.username} · {u.email}
                      </div>
                    </td>
                    <td className="px-4 py-3">
                      <span className="rounded bg-elevated px-2 py-0.5 text-[11px] font-medium uppercase text-muted">
                        {u.role}
                      </span>
                    </td>
                    <td className="px-4 py-3">
                      <span
                        className="rounded px-2 py-0.5 text-[11px] font-medium"
                        style={
                          u.status === "active"
                            ? { backgroundColor: "var(--success-soft)", color: "var(--success)" }
                            : u.status === "pending"
                              ? { backgroundColor: "var(--warn-soft)", color: "var(--warn)" }
                              : { backgroundColor: "var(--danger-soft)", color: "var(--danger)" }
                        }
                      >
                        {statusLabel(u.status)}
                      </span>
                    </td>
                    <td className="font-mono-num px-4 py-3 text-muted">
                      {u.cloned_voices_count ?? 0}/{u.max_cloned_voices} giọng ·{" "}
                      {formatNumber(u.max_chars_per_request)} ký tự
                    </td>
                    <td className="font-mono-num px-4 py-3 text-muted">
                      {u.generations_count ?? 0}
                      {(u.mcp_generations_count ?? 0) > 0 ? (
                        <span className="ml-1 text-[11px]" style={{ color: "var(--accent)" }}>
                          ({u.mcp_generations_count} MCP)
                        </span>
                      ) : null}
                    </td>
                    <td className="px-4 py-3 text-muted">{formatDateTime(u.last_login_at)}</td>
                    <td className="px-4 py-3">
                      <div className="flex items-center justify-end gap-1.5">
                        {u.status === "pending" ? (
                          <button
                            type="button"
                            onClick={() => void handleApprove(u)}
                            className="rounded px-2 py-1 text-[11px] font-medium text-white"
                            style={{ backgroundColor: "var(--success)" }}
                          >
                            Duyệt
                          </button>
                        ) : null}
                        <button
                          type="button"
                          onClick={() => setEditUser({ ...u })}
                          className="rounded border px-2 py-1 text-[11px] text-primary hover:bg-elevated"
                        >
                          Sửa &amp; Quota
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            setResetTarget(u);
                            setResetPw("");
                          }}
                          title="Đặt lại mật khẩu"
                          className="rounded p-1.5 text-muted hover:bg-elevated hover:text-primary"
                        >
                          <KeyRound className="h-3.5 w-3.5" />
                        </button>
                        {u.id !== currentUser.id ? (
                          <button
                            type="button"
                            onClick={() => void handleDeleteUser(u)}
                            title="Xoá tài khoản"
                            className="rounded p-1.5 hover:bg-elevated"
                            style={{ color: "var(--danger)" }}
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        ) : null}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      {/* TAB 3: VOICES GOVERNANCE */}
      {tab === "voices" ? (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="inline-flex rounded-md border bg-surface p-1 text-xs">
              {(
                [
                  ["", "Tất cả"],
                  ["preset", "Preset hệ thống"],
                  ["shared", "Dùng chung"],
                  ["private", "Cá nhân (User)"],
                ] as const
              ).map(([val, label]) => (
                <button
                  key={val}
                  type="button"
                  onClick={() => setVoiceScope(val)}
                  className="rounded px-3 py-1 font-medium"
                  style={
                    voiceScope === val
                      ? { backgroundColor: "var(--accent-soft)", color: "var(--accent)" }
                      : { color: "var(--text-muted)" }
                  }
                >
                  {label}
                </button>
              ))}
            </div>

            <button
              type="button"
              onClick={() => void handleSyncWorker()}
              disabled={syncing}
              className="flex items-center gap-1.5 rounded-md border bg-surface px-3 py-1.5 text-xs font-medium text-primary hover:bg-elevated disabled:opacity-50"
            >
              {syncing ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <RefreshCw className="h-3.5 w-3.5" />
              )}
              Đồng bộ Worker
            </button>
          </div>

          <div className="overflow-x-auto rounded-lg border bg-surface">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b bg-elevated text-[11px] font-medium text-muted">
                  <th className="px-4 py-2.5">Giọng nói</th>
                  <th className="px-4 py-2.5">Phạm vi</th>
                  <th className="px-4 py-2.5">Chủ sở hữu</th>
                  <th className="px-4 py-2.5">Trạng thái</th>
                  <th className="px-4 py-2.5 text-right">Quản trị</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {voices.map((v) => (
                  <tr key={v.id} className="hover:bg-elevated/40">
                    <td className="px-4 py-3">
                      <div className="flex items-center gap-2">
                        <span className="font-medium text-primary">{v.display_name}</span>
                        {v.is_default ? (
                          <span
                            className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-medium"
                            style={{ backgroundColor: "var(--accent-soft)", color: "var(--accent)" }}
                          >
                            <Star className="h-2.5 w-2.5 fill-current" />
                            Mặc định
                          </span>
                        ) : null}
                      </div>
                      <div className="text-[11px] text-muted">{v.description || "—"}</div>
                    </td>
                    <td className="px-4 py-3">
                      <span className="rounded bg-elevated px-2 py-0.5 text-[11px] text-muted">
                        {scopeLabel(v.scope)}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-muted">
                      {v.owner_username ? `@${v.owner_username}` : "Hệ thống"}
                    </td>
                    <td className="px-4 py-3">
                      <button
                        type="button"
                        onClick={() => void handleToggleVoiceEnabled(v)}
                        className="rounded px-2 py-0.5 text-[11px] font-medium"
                        style={
                          v.is_enabled
                            ? { backgroundColor: "var(--success-soft)", color: "var(--success)" }
                            : { backgroundColor: "var(--bg-elevated)", color: "var(--text-subtle)" }
                        }
                      >
                        {v.is_enabled ? "Đang bật" : "Đang tắt"}
                      </button>
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex items-center justify-end gap-1.5">
                        {v.has_sample ? (
                          <button
                            type="button"
                            onClick={() =>
                              playTrack({
                                id: `admin-sample-${v.id}`,
                                title: `Mẫu gốc: ${v.display_name}`,
                                subtitle: v.owner_username ? `@${v.owner_username}` : "Shared",
                                audioEndpoint: `/api/voices/${v.id}/sample`,
                                downloadFilename: `${v.display_name}-sample.wav`,
                              })
                            }
                            className="flex items-center gap-1 rounded border px-2 py-1 text-muted hover:bg-elevated hover:text-primary"
                          >
                            <Play className="h-3 w-3" />
                            Mẫu
                          </button>
                        ) : null}

                        {v.is_enabled && !v.is_default && v.scope !== "private" ? (
                          <button
                            type="button"
                            onClick={() => void handleSetDefaultVoice(v)}
                            className="rounded border px-2 py-1 text-[11px] text-muted hover:bg-elevated hover:text-primary"
                          >
                            Đặt mặc định
                          </button>
                        ) : null}

                        {v.scope !== "preset" ? (
                          <>
                            <button
                              type="button"
                              onClick={() => void handleToggleVoiceScope(v)}
                              className="rounded border px-2 py-1 text-[11px] text-primary hover:bg-elevated"
                            >
                              {v.scope === "shared" ? "Về Cá nhân" : "Đưa lên Chung"}
                            </button>
                            <button
                              type="button"
                              onClick={() => void handleDeleteVoice(v)}
                              className="rounded p-1.5 hover:bg-elevated"
                              style={{ color: "var(--danger)" }}
                              title="Xoá giọng"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </>
                        ) : null}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      {/* TAB 4: API KEYS GOVERNANCE */}
      {tab === "keys" ? (
        <div className="overflow-x-auto rounded-lg border bg-surface">
          {apiKeys.length === 0 ? (
            <div className="p-8 text-center text-xs text-muted">
              Chưa có tài khoản nào tạo API Key MCP.
            </div>
          ) : (
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b bg-elevated text-[11px] font-medium text-muted">
                  <th className="px-4 py-2.5">Chủ sở hữu</th>
                  <th className="px-4 py-2.5">Tên Key</th>
                  <th className="px-4 py-2.5">Tiền tố</th>
                  <th className="px-4 py-2.5">Dùng gần nhất</th>
                  <th className="px-4 py-2.5">Trạng thái</th>
                  <th className="px-4 py-2.5 text-right">Thao tác</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {apiKeys.map((k) => (
                  <tr key={k.id} className="hover:bg-elevated/40">
                    <td className="px-4 py-3">
                      <span className="font-medium text-primary">
                        {k.owner_display_name || "—"}
                      </span>
                      <span className="ml-1.5 text-muted">@{k.owner_username}</span>
                    </td>
                    <td className="px-4 py-3 text-primary">{k.name}</td>
                    <td className="font-mono-num px-4 py-3 text-muted">{k.key_prefix}••••••••</td>
                    <td className="px-4 py-3 text-muted">{formatDateTime(k.last_used_at)}</td>
                    <td className="px-4 py-3">
                      <span
                        className="rounded px-2 py-0.5 text-[11px] font-medium"
                        style={
                          k.is_active
                            ? { backgroundColor: "var(--success-soft)", color: "var(--success)" }
                            : { backgroundColor: "var(--bg-elevated)", color: "var(--text-subtle)" }
                        }
                      >
                        {k.is_active ? "Hoạt động" : "Đã thu hồi"}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-right">
                      {k.is_active ? (
                        <button
                          type="button"
                          onClick={() => void handleRevokeApiKey(k)}
                          className="inline-flex items-center gap-1 rounded border px-2 py-1 text-xs hover:bg-elevated"
                          style={{ color: "var(--danger)" }}
                        >
                          <Trash2 className="h-3 w-3" />
                          Thu hồi
                        </button>
                      ) : (
                        <span className="text-[11px] text-subtle">—</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      ) : null}

      {/* TAB 5: AUDIT LOGS */}
      {tab === "logs" ? (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2">
              <select
                value={logAction}
                onChange={(e) => setLogAction(e.target.value)}
                className="rounded-md border bg-surface px-2.5 py-1.5 text-xs text-primary"
              >
                <option value="">Tất cả hành động</option>
                <option value="mcp.">MCP Agent (TTS / SRT / Clone)</option>
                <option value="tts.">Web Studio TTS / Batch / SRT</option>
                <option value="voice.">Clone &amp; Xoá giọng</option>
                <option value="key.">API Keys</option>
                <option value="auth.">Đăng nhập &amp; Đăng ký</option>
                <option value="admin.">Thao tác quản trị</option>
              </select>
              <input
                type="text"
                value={logUser}
                onChange={(e) => setLogUser(e.target.value)}
                placeholder="Lọc theo username..."
                className="rounded-md border bg-surface px-3 py-1.5 text-xs text-primary"
              />
            </div>
            <span className="font-mono-num text-xs text-muted">{logsTotal} sự kiện</span>
          </div>

          <div className="overflow-x-auto rounded-lg border bg-surface">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b bg-elevated text-[11px] font-medium text-muted">
                  <th className="px-4 py-2.5">Thời gian</th>
                  <th className="px-4 py-2.5">Tài khoản</th>
                  <th className="px-4 py-2.5">Hành động</th>
                  <th className="px-4 py-2.5">Chi tiết</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {logs.map((item) => (
                  <tr key={item.id} className="hover:bg-elevated/40">
                    <td className="font-mono-num whitespace-nowrap px-4 py-2.5 text-[11px] text-muted">
                      {formatDateTime(item.created_at)}
                    </td>
                    <td className="px-4 py-2.5 font-medium text-primary">@{item.username}</td>
                    <td className="px-4 py-2.5">
                      <span className="font-mono-num rounded bg-elevated px-1.5 py-0.5 text-[11px] text-muted">
                        {item.action}
                      </span>
                    </td>
                    <td className="px-4 py-2.5 text-primary">
                      <div>{item.summary}</div>
                      {typeof item.meta.duration_seconds === "number" ? (
                        <div className="font-mono-num mt-0.5 text-[11px] text-muted">
                          {item.meta.duration_seconds}s audio ·{" "}
                          {typeof item.meta.rtf === "number" ? `RTF ${item.meta.rtf}` : ""}
                        </div>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      {/* Edit User & Quota Modal */}
      {editUser ? (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
          <form
            onSubmit={handleSaveUser}
            className="w-full max-w-md rounded-lg border bg-surface p-5"
            style={{ boxShadow: "var(--shadow-popover)" }}
          >
            <div className="mb-4 flex items-center justify-between">
              <h3 className="text-base font-semibold text-primary">
                Chỉnh sửa @{editUser.username}
              </h3>
              <button
                type="button"
                onClick={() => setEditUser(null)}
                className="rounded p-1 text-muted hover:bg-elevated"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="space-y-3">
              <div>
                <label className="mb-1 block text-xs text-muted">Tên hiển thị</label>
                <input
                  required
                  value={editUser.display_name}
                  onChange={(e) => setEditUser({ ...editUser, display_name: e.target.value })}
                  className="w-full rounded-md border bg-elevated px-3 py-1.5 text-sm text-primary"
                />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="mb-1 block text-xs text-muted">Vai trò</label>
                  <select
                    value={editUser.role}
                    onChange={(e) =>
                      setEditUser({ ...editUser, role: e.target.value as "admin" | "member" })
                    }
                    className="w-full rounded-md border bg-elevated px-3 py-1.5 text-sm text-primary"
                  >
                    <option value="member">Member</option>
                    <option value="admin">Admin</option>
                  </select>
                </div>
                <div>
                  <label className="mb-1 block text-xs text-muted">Trạng thái</label>
                  <select
                    value={editUser.status}
                    onChange={(e) =>
                      setEditUser({
                        ...editUser,
                        status: e.target.value as "pending" | "active" | "disabled",
                      })
                    }
                    className="w-full rounded-md border bg-elevated px-3 py-1.5 text-sm text-primary"
                  >
                    <option value="active">Hoạt động</option>
                    <option value="pending">Chờ duyệt</option>
                    <option value="disabled">Đã khoá</option>
                  </select>
                </div>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="mb-1 block text-xs text-muted">Quota giọng clone tối đa</label>
                  <input
                    type="number"
                    min={0}
                    max={500}
                    value={editUser.max_cloned_voices}
                    onChange={(e) =>
                      setEditUser({ ...editUser, max_cloned_voices: Number(e.target.value) })
                    }
                    className="font-mono-num w-full rounded-md border bg-elevated px-3 py-1.5 text-sm text-primary"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-xs text-muted">Ký tự tối đa / lần tạo</label>
                  <input
                    type="number"
                    min={100}
                    max={50000}
                    step={500}
                    value={editUser.max_chars_per_request}
                    onChange={(e) =>
                      setEditUser({ ...editUser, max_chars_per_request: Number(e.target.value) })
                    }
                    className="font-mono-num w-full rounded-md border bg-elevated px-3 py-1.5 text-sm text-primary"
                  />
                </div>
              </div>
            </div>
            <div className="mt-5 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setEditUser(null)}
                className="rounded-md border px-3 py-1.5 text-xs text-muted hover:bg-elevated"
              >
                Huỷ
              </button>
              <button
                type="submit"
                className="flex items-center gap-1 rounded-md px-4 py-1.5 text-xs font-medium text-white"
                style={{ backgroundColor: "var(--accent)" }}
              >
                <Check className="h-3.5 w-3.5" />
                Lưu thay đổi
              </button>
            </div>
          </form>
        </div>
      ) : null}

      {/* Reset Password Modal */}
      {resetTarget ? (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
          <form
            onSubmit={handleResetPassword}
            className="w-full max-w-sm rounded-lg border bg-surface p-5"
            style={{ boxShadow: "var(--shadow-popover)" }}
          >
            <div className="mb-3 flex items-center justify-between">
              <h3 className="text-base font-semibold text-primary">
                Đặt lại mật khẩu @{resetTarget.username}
              </h3>
              <button
                type="button"
                onClick={() => setResetTarget(null)}
                className="rounded p-1 text-muted hover:bg-elevated"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <input
              type="password"
              required
              minLength={6}
              autoFocus
              value={resetPw}
              onChange={(e) => setResetPw(e.target.value)}
              placeholder="Nhập mật khẩu mới (tối thiểu 6 ký tự)"
              className="w-full rounded-md border bg-elevated px-3 py-2 text-sm text-primary"
            />
            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setResetTarget(null)}
                className="rounded-md border px-3 py-1.5 text-xs text-muted hover:bg-elevated"
              >
                Huỷ
              </button>
              <button
                type="submit"
                className="rounded-md px-4 py-1.5 text-xs font-medium text-white"
                style={{ backgroundColor: "var(--accent)" }}
              >
                Cập nhật
              </button>
            </div>
          </form>
        </div>
      ) : null}
    </div>
  );
}
