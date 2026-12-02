import type {
  AdminOverview,
  ApiKey,
  AuditLog,
  Generation,
  Job,
  SrtCue,
  User,
  Voice,
  VoiceQuota,
  WorkerHealth,
  WorkerNode,
  WorkerProbeResult,
} from "./types";

const TOKEN_KEY = "voicelab_studio_token";

export function getStoredToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setStoredToken(token: string | null): void {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const token = getStoredToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  let res: Response;
  try {
    res = await fetch(path, { ...init, headers });
  } catch {
    throw new ApiError("Không thể kết nối đến Studio Backend. Hãy kiểm tra server đang chạy.", 0);
  }

  if (!res.ok) {
    let detail = `Lỗi HTTP ${res.status}`;
    try {
      const data = await res.json();
      if (typeof data?.detail === "string") detail = data.detail;
      else if (Array.isArray(data?.detail) && data.detail[0]?.msg) {
        detail = String(data.detail[0].msg);
      }
    } catch {
      // keep fallback detail
    }
    throw new ApiError(detail, res.status);
  }
  return (await res.json()) as T;
}

export async function fetchAuthorizedBlob(path: string): Promise<Blob> {
  const headers = new Headers();
  const token = getStoredToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const res = await fetch(path, { headers });
  if (!res.ok) {
    let detail = `Không tải được file (HTTP ${res.status})`;
    try {
      const data = await res.json();
      if (typeof data?.detail === "string") detail = data.detail;
    } catch {
      // ignore
    }
    throw new ApiError(detail, res.status);
  }
  return await res.blob();
}

export async function triggerDownload(path: string, filename: string): Promise<void> {
  const blob = await fetchAuthorizedBlob(path);
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}

export const api = {
  // Auth
  register(body: { username: string; email: string; display_name: string; password: string }) {
    return request<{ status: string; message: string; user: User }>("/api/auth/register", {
      method: "POST",
      body: JSON.stringify(body),
    });
  },
  login(body: { identifier: string; password: string }) {
    return request<{ access_token: string; token_type: string; user: User }>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify(body),
    });
  },
  me() {
    return request<{ user: User; pending_users_count: number }>("/api/auth/me");
  },
  changePassword(body: { current_password: string; new_password: string }) {
    return request<{ ok: boolean; message: string }>("/api/auth/change-password", {
      method: "POST",
      body: JSON.stringify(body),
    });
  },

  // Worker
  workerHealth() {
    return request<WorkerHealth>("/api/worker/health");
  },

  // Voices
  listVoices() {
    return request<{ voices: Voice[]; quota: VoiceQuota }>("/api/voices");
  },
  cloneVoice(formData: FormData) {
    return request<{
      voice: Voice;
      clip_duration_seconds: number | null;
      preview_generation: Generation | null;
    }>("/api/voices/clone", {
      method: "POST",
      body: formData,
    });
  },
  updateVoice(id: string, body: { display_name?: string; description?: string }) {
    return request<{ voice: Voice }>(`/api/voices/${id}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
  },
  deleteVoice(id: string) {
    return request<{ ok: boolean }>(`/api/voices/${id}`, { method: "DELETE" });
  },

  // TTS
  synthesize(body: {
    text: string;
    voice_id?: string | null;
    sample_rate: number;
    temperature: number;
    top_k: number;
    top_p: number;
    repetition_penalty: number;
    max_chars: number;
  }) {
    return request<{ generation: Generation }>("/api/tts/synthesize", {
      method: "POST",
      body: JSON.stringify(body),
    });
  },
  tempClone(formData: FormData) {
    return request<{ generation: Generation }>("/api/tts/temp-clone", {
      method: "POST",
      body: formData,
    });
  },

  // Jobs (Batch & SRT)
  createBatchJob(body: {
    text: string;
    voice_id?: string | null;
    sample_rate: number;
    temperature: number;
    top_k: number;
    top_p: number;
    repetition_penalty: number;
    max_chars: number;
  }) {
    return request<{ job: Job }>("/api/jobs/batch", {
      method: "POST",
      body: JSON.stringify(body),
    });
  },
  parseSrt(srt_text: string) {
    return request<{ count: number; total_chars: number; cues: SrtCue[] }>("/api/jobs/srt/parse", {
      method: "POST",
      body: JSON.stringify({ srt_text }),
    });
  },
  createSrtJob(body: {
    srt_text: string;
    voice_id?: string | null;
    keep_timing: boolean;
    gap_s: number;
    sample_rate: number;
    temperature: number;
    top_k: number;
    top_p: number;
    repetition_penalty: number;
    max_chars: number;
  }) {
    return request<{ job: Job }>("/api/jobs/srt", {
      method: "POST",
      body: JSON.stringify(body),
    });
  },
  listJobs(limit = 20) {
    return request<{ jobs: Job[] }>(`/api/jobs?limit=${limit}`);
  },
  getJob(id: string) {
    return request<{ job: Job }>(`/api/jobs/${id}`);
  },
  cancelJob(id: string) {
    return request<{ job: Job }>(`/api/jobs/${id}/cancel`, { method: "POST" });
  },

  // History
  listHistory(
    params: { kind?: string; source?: string; q?: string; limit?: number; offset?: number } = {},
  ) {
    const sp = new URLSearchParams();
    if (params.kind) sp.set("kind", params.kind);
    if (params.source) sp.set("source", params.source);
    if (params.q) sp.set("q", params.q);
    if (params.limit) sp.set("limit", String(params.limit));
    if (params.offset) sp.set("offset", String(params.offset));
    const qs = sp.toString();
    return request<{ total: number; items: Generation[] }>(`/api/history${qs ? `?${qs}` : ""}`);
  },
  deleteHistory(id: string) {
    return request<{ ok: boolean }>(`/api/history/${id}`, { method: "DELETE" });
  },

  // Personal API Keys (MCP)
  listKeys() {
    return request<{ keys: ApiKey[] }>("/api/keys");
  },
  createKey(name: string) {
    return request<{ api_key: ApiKey; raw_key: string }>("/api/keys", {
      method: "POST",
      body: JSON.stringify({ name }),
    });
  },
  revokeKey(id: string) {
    return request<{ ok: boolean }>(`/api/keys/${id}`, { method: "DELETE" });
  },

  // Admin
  adminOverview() {
    return request<AdminOverview>("/api/admin/overview");
  },
  adminListUsers(params: { status?: string; q?: string } = {}) {
    const sp = new URLSearchParams();
    if (params.status) sp.set("status", params.status);
    if (params.q) sp.set("q", params.q);
    const qs = sp.toString();
    return request<{ users: User[] }>(`/api/admin/users${qs ? `?${qs}` : ""}`);
  },
  adminCreateUser(body: {
    username: string;
    email: string;
    display_name: string;
    password: string;
    role: "admin" | "member";
    max_cloned_voices: number;
    max_chars_per_request: number;
  }) {
    return request<{ user: User }>("/api/admin/users", {
      method: "POST",
      body: JSON.stringify(body),
    });
  },
  adminApproveUser(id: string) {
    return request<{ user: User }>(`/api/admin/users/${id}/approve`, { method: "POST" });
  },
  adminUpdateUser(
    id: string,
    body: {
      display_name?: string;
      role?: "admin" | "member";
      status?: "pending" | "active" | "disabled";
      max_cloned_voices?: number;
      max_chars_per_request?: number;
    },
  ) {
    return request<{ user: User }>(`/api/admin/users/${id}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
  },
  adminResetPassword(id: string, new_password: string) {
    return request<{ ok: boolean }>(`/api/admin/users/${id}/reset-password`, {
      method: "POST",
      body: JSON.stringify({ new_password }),
    });
  },
  adminDeleteUser(id: string) {
    return request<{ ok: boolean }>(`/api/admin/users/${id}`, { method: "DELETE" });
  },
  adminListVoices(scope?: string) {
    const qs = scope ? `?scope=${encodeURIComponent(scope)}` : "";
    return request<{ voices: Voice[] }>(`/api/admin/voices${qs}`);
  },
  adminSyncVoices() {
    return request<{
      presets_synced: number;
      cloned_synced: number;
      workers_synced?: number;
      errors: string[];
    }>("/api/admin/voices/sync", { method: "POST" });
  },
  adminUpdateVoice(
    id: string,
    body: {
      display_name?: string;
      description?: string;
      scope?: "shared" | "private";
      is_enabled?: boolean;
      is_default?: boolean;
    },
  ) {
    return request<{ voice: Voice }>(`/api/admin/voices/${id}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
  },
  adminDeleteVoice(id: string) {
    return request<{ ok: boolean }>(`/api/admin/voices/${id}`, { method: "DELETE" });
  },
  adminAuditLogs(params: { action?: string; username?: string; limit?: number; offset?: number } = {}) {
    const sp = new URLSearchParams();
    if (params.action) sp.set("action", params.action);
    if (params.username) sp.set("username", params.username);
    if (params.limit) sp.set("limit", String(params.limit));
    if (params.offset) sp.set("offset", String(params.offset));
    const qs = sp.toString();
    return request<{ total: number; items: AuditLog[] }>(
      `/api/admin/audit-logs${qs ? `?${qs}` : ""}`,
    );
  },
  adminListApiKeys() {
    return request<{ keys: ApiKey[] }>("/api/admin/api-keys");
  },
  adminRevokeApiKey(id: string) {
    return request<{ ok: boolean }>(`/api/admin/api-keys/${id}`, { method: "DELETE" });
  },
  adminListWorkers() {
    return request<{ workers: WorkerNode[] }>("/api/admin/workers");
  },
  adminTestWorker(body: { base_url?: string; api_key?: string; worker_id?: string }) {
    return request<WorkerProbeResult>("/api/admin/workers/test", {
      method: "POST",
      body: JSON.stringify(body),
    });
  },
  adminCreateWorker(body: {
    name: string;
    base_url: string;
    api_key?: string;
    is_enabled?: boolean;
  }) {
    return request<{ worker: WorkerNode }>("/api/admin/workers", {
      method: "POST",
      body: JSON.stringify(body),
    });
  },
  adminUpdateWorker(
    id: string,
    body: {
      name?: string;
      base_url?: string;
      api_key?: string;
      clear_api_key?: boolean;
      is_enabled?: boolean;
    },
  ) {
    return request<{ worker: WorkerNode }>(`/api/admin/workers/${id}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
  },
  adminDeleteWorker(id: string) {
    return request<{ ok: boolean }>(`/api/admin/workers/${id}`, { method: "DELETE" });
  },
};
