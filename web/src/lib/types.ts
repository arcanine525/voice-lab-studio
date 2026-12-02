export type UserRole = "admin" | "member";
export type UserStatus = "pending" | "active" | "disabled";
export type VoiceScope = "preset" | "shared" | "private";
export type GenerationKind = "tts" | "temp_clone" | "batch" | "srt";
export type GenerationSource = "web" | "mcp";
export type JobStatus = "queued" | "running" | "completed" | "cancelled" | "failed";

export interface User {
  id: string;
  username: string;
  email: string;
  display_name: string;
  role: UserRole;
  status: UserStatus;
  max_cloned_voices: number;
  max_chars_per_request: number;
  cloned_voices_count?: number;
  generations_count?: number;
  mcp_generations_count?: number;
  active_api_keys_count?: number;
  created_at: string;
  approved_at: string | null;
  last_login_at: string | null;
}

export interface ApiKey {
  id: string;
  user_id: string;
  owner_username?: string | null;
  owner_display_name?: string | null;
  name: string;
  key_prefix: string;
  last_used_at: string | null;
  revoked_at: string | null;
  is_active: boolean;
  created_at: string;
}

export interface Voice {
  id: string;
  worker_voice_id: string;
  display_name: string;
  description: string;
  scope: VoiceScope;
  owner_user_id: string | null;
  owner_username: string | null;
  has_sample: boolean;
  gender: string;
  region: string;
  denoise: boolean;
  is_enabled: boolean;
  is_default: boolean;
  created_at: string;
  updated_at: string;
}

export interface VoiceQuota {
  used: number;
  limit: number;
  unlimited: boolean;
}

export interface BatchItemMeta {
  index: number;
  text: string;
  filename: string;
  duration_seconds: number;
}

export interface Generation {
  id: string;
  user_id: string;
  kind: GenerationKind;
  voice_id: string | null;
  voice_name: string;
  text_preview: string;
  input_text: string;
  params: Record<string, unknown>;
  has_audio: boolean;
  has_zip: boolean;
  duration_seconds: number;
  elapsed_seconds: number;
  rtf: number;
  char_count: number;
  sample_rate: number;
  source: GenerationSource;
  meta: {
    items?: BatchItemMeta[];
    line_count?: number;
    cues_count?: number;
    keep_timing?: boolean;
    gap_s?: number;
    cues_pushed?: number;
    max_shift_s?: number;
  };
  created_at: string;
}

export interface Job {
  id: string;
  user_id: string;
  kind: "batch" | "srt";
  status: JobStatus;
  total_items: number;
  completed_items: number;
  current_label: string;
  generation_id: string | null;
  result_meta: {
    line_count?: number;
    cues_count?: number;
    cues_pushed?: number;
    max_shift_s?: number;
    duration_seconds?: number;
    elapsed_seconds?: number;
    rtf?: number;
    items?: BatchItemMeta[];
  };
  error_message: string | null;
  created_at: string;
  updated_at: string;
}

export interface SrtCue {
  index: number;
  start_ms: number;
  end_ms: number;
  start_str: string;
  end_str: string;
  text: string;
}

export interface WorkerNode {
  id: string;
  name: string;
  base_url: string;
  is_enabled: boolean;
  has_api_key: boolean;
  api_key_preview: string;
  in_flight: number;
  in_cooldown: boolean;
  online: boolean;
  status: string | null;
  backend: string | null;
  max_streams: number;
  active: number;
  waiting: number;
  sample_rate: number;
  latency_ms: number | null;
  error: string | null;
  created_at: string;
  updated_at: string;
}

export interface WorkerProbeResult {
  online: boolean;
  auth_ok: boolean;
  url: string;
  status?: string;
  backend?: string;
  max_streams?: number;
  active?: number;
  waiting?: number;
  sample_rate?: number;
  latency_ms?: number;
  voices_count?: number;
  error?: string;
}

export interface WorkerHealth {
  online: boolean;
  url: string;
  status?: string;
  backend?: string;
  max_streams?: number;
  active?: number;
  waiting?: number;
  sample_rate?: number;
  error?: string;
  total_workers?: number;
  enabled_workers?: number;
  online_workers?: number;
  workers?: WorkerNode[];
}

export interface UserUsage7d {
  user_id: string;
  username: string;
  display_name: string;
  total_count: number;
  web_count: number;
  mcp_count: number;
  total_chars: number;
  audio_seconds: number;
}

export interface AdminOverview {
  worker: WorkerHealth;
  users: { total: number; active: number; pending: number; disabled: number };
  voices: { total: number; preset: number; preset_enabled: number; shared: number; private: number };
  generations_7d: {
    count: number;
    web_count: number;
    mcp_count: number;
    audio_seconds: number;
    total_chars: number;
  };
  generations_total: { count: number; audio_seconds: number };
  usage_by_user_7d: UserUsage7d[];
}

export interface AuditLog {
  id: string;
  user_id: string | null;
  username: string;
  action: string;
  target_type: string;
  target_id: string;
  summary: string;
  meta: Record<string, unknown>;
  created_at: string;
}

export interface DockTrack {
  id: string;
  title: string;
  subtitle: string;
  audioEndpoint: string;
  downloadFilename: string;
  durationSeconds?: number;
  rtf?: number;
  sampleRate?: number;
}
