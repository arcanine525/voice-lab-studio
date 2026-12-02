import { useCallback, useEffect, useState } from "react";
import { AlertCircle, Check, Copy, KeyRound, Plus, Trash2 } from "lucide-react";
import { api } from "../lib/api";
import { formatDateTime } from "../lib/format";
import type { ApiKey } from "../lib/types";

export function ApiKeysPage() {
  const [keys, setKeys] = useState<ApiKey[]>([]);
  const [loading, setLoading] = useState(true);
  const [name, setName] = useState("");
  const [creating, setCreating] = useState(false);
  const [createdKey, setCreatedKey] = useState<{ name: string; raw: string } | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const res = await api.listKeys();
      setKeys(res.keys);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Không tải được danh sách API Key.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const copyText = async (id: string, value: string) => {
    try {
      await navigator.clipboard.writeText(value);
      setCopiedId(id);
      window.setTimeout(() => setCopiedId((prev) => (prev === id ? null : prev)), 1800);
    } catch {
      // clipboard unavailable
    }
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setError(null);
    setCreating(true);
    try {
      const res = await api.createKey(name.trim());
      setCreatedKey({ name: res.api_key.name, raw: res.raw_key });
      setName("");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Tạo API Key thất bại.");
    } finally {
      setCreating(false);
    }
  };

  const handleRevoke = async (k: ApiKey) => {
    if (!window.confirm(`Thu hồi API Key "${k.name}" (${k.key_prefix}...)? Mọi agent đang dùng key này sẽ ngừng hoạt động ngay.`)) {
      return;
    }
    setError(null);
    try {
      await api.revokeKey(k.id);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Thu hồi API Key thất bại.");
    }
  };

  const mcpKeyPlaceholder = createdKey ? createdKey.raw : "vlk_YOUR_PERSONAL_API_KEY";
  const httpConfigSnippet = JSON.stringify(
    {
      mcpServers: {
        "voice-lab": {
          url: `http://localhost:8090/mcp?api_key=${mcpKeyPlaceholder}`,
        },
      },
    },
    null,
    2,
  );
  const stdioConfigSnippet = JSON.stringify(
    {
      mcpServers: {
        "voice-lab": {
          command: "/DUONG/DAN/voice-lab/.venv/bin/voice-lab-mcp",
          args: ["--transport", "stdio"],
          env: {
            VOICE_LAB_MCP_STUDIO_URL: "http://127.0.0.1:8081",
            VOICE_LAB_MCP_USER_API_KEY: mcpKeyPlaceholder,
          },
        },
      },
    },
    null,
    2,
  );

  return (
    <div className="space-y-5">
      <div>
        <p className="text-xs text-muted">
          Tạo API Key cá nhân (<code className="font-mono-num">vlk_...</code>) để kết nối các agent
          như Antigravity, HyperFrames, Claude Code hoặc Cursor vào MCP Server. Mọi lượt tạo audio
          qua MCP sẽ được ghi nhận vào Lịch sử cá nhân và áp dụng đúng hạn mức + quyền giọng riêng
          của bạn.
        </p>
      </div>

      {/* Create form */}
      <form
        onSubmit={handleCreate}
        className="flex flex-wrap items-end gap-3 rounded-lg border bg-surface p-4"
      >
        <div className="min-w-[240px] flex-1">
          <label className="mb-1 block text-xs font-medium text-muted">
            Tên gợi nhớ cho API Key
          </label>
          <input
            type="text"
            required
            maxLength={64}
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="VD: Antigravity MacBook, HyperFrames Video..."
            className="w-full rounded-md border bg-elevated px-3 py-2 text-sm text-primary placeholder:text-subtle"
          />
        </div>
        <button
          type="submit"
          disabled={creating || !name.trim()}
          className="flex items-center gap-1.5 rounded-md px-4 py-2 text-xs font-medium text-white disabled:opacity-50"
          style={{ backgroundColor: "var(--accent)" }}
        >
          <Plus className="h-3.5 w-3.5" />
          {creating ? "Đang tạo..." : "Tạo API Key mới"}
        </button>
      </form>

      {/* Newly created secret banner (shown once) */}
      {createdKey ? (
        <div
          className="space-y-3 rounded-lg border p-4"
          style={{ backgroundColor: "var(--success-soft)", borderColor: "var(--success)" }}
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="text-xs font-semibold" style={{ color: "var(--success)" }}>
              Đã tạo API Key "{createdKey.name}" — hãy sao chép ngay, hệ thống chỉ hiển thị duy nhất
              lần này
            </div>
            <button
              type="button"
              onClick={() => void copyText("raw", createdKey.raw)}
              className="flex items-center gap-1 rounded-md border bg-surface px-2.5 py-1 text-xs font-medium text-primary hover:bg-elevated"
            >
              {copiedId === "raw" ? (
                <Check className="h-3.5 w-3.5" style={{ color: "var(--success)" }} />
              ) : (
                <Copy className="h-3.5 w-3.5" />
              )}
              {copiedId === "raw" ? "Đã sao chép" : "Sao chép Key"}
            </button>
          </div>
          <div className="font-mono-num overflow-x-auto rounded-md border bg-surface px-3 py-2 text-xs text-primary">
            {createdKey.raw}
          </div>
        </div>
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

      {/* Keys table */}
      <div className="overflow-x-auto rounded-lg border bg-surface">
        {loading ? (
          <div className="space-y-3 p-4">
            <div className="skeleton h-10 w-full" />
            <div className="skeleton h-10 w-full" />
          </div>
        ) : keys.length === 0 ? (
          <div className="p-8 text-center">
            <KeyRound className="mx-auto mb-2 h-6 w-6 text-subtle" />
            <p className="text-sm font-medium text-primary">Chưa có API Key nào</p>
            <p className="mt-1 text-xs text-muted">
              Tạo API Key ở trên để kết nối Antigravity hoặc HyperFrames với tài khoản của bạn.
            </p>
          </div>
        ) : (
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b bg-elevated text-[11px] font-medium text-muted">
                <th className="px-4 py-2.5">Tên Key</th>
                <th className="px-4 py-2.5">Tiền tố</th>
                <th className="px-4 py-2.5">Ngày tạo</th>
                <th className="px-4 py-2.5">Dùng gần nhất</th>
                <th className="px-4 py-2.5">Trạng thái</th>
                <th className="px-4 py-2.5 text-right">Thao tác</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {keys.map((k) => (
                <tr key={k.id} className="hover:bg-elevated/40">
                  <td className="px-4 py-3 font-medium text-primary">{k.name}</td>
                  <td className="font-mono-num px-4 py-3 text-muted">{k.key_prefix}••••••••</td>
                  <td className="px-4 py-3 text-muted">{formatDateTime(k.created_at)}</td>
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
                        onClick={() => void handleRevoke(k)}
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

      {/* MCP Config Snippets */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className="rounded-lg border bg-surface p-4">
          <div className="mb-2 flex items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-primary">
              Cấu hình Streamable HTTP (Docker · Antigravity)
            </h2>
            <button
              type="button"
              onClick={() => void copyText("http", httpConfigSnippet)}
              className="flex items-center gap-1 rounded border px-2 py-1 text-xs text-muted hover:bg-elevated hover:text-primary"
            >
              {copiedId === "http" ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
              {copiedId === "http" ? "Đã chép" : "Chép JSON"}
            </button>
          </div>
          <p className="mb-2.5 text-xs text-muted">
            Dán vào <code className="font-mono-num">~/.gemini/config/mcp_config.json</code>. Cũng hỗ
            trợ header <code className="font-mono-num">Authorization: Bearer vlk_...</code> cho các
            client hỗ trợ custom headers.
          </p>
          <pre className="font-mono-num overflow-x-auto rounded-md border bg-canvas p-3 text-[11px] leading-relaxed text-primary">
            {httpConfigSnippet}
          </pre>
        </div>

        <div className="rounded-lg border bg-surface p-4">
          <div className="mb-2 flex items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-primary">
              Cấu hình Stdio (ghi thẳng vào assets/ HyperFrames)
            </h2>
            <button
              type="button"
              onClick={() => void copyText("stdio", stdioConfigSnippet)}
              className="flex items-center gap-1 rounded border px-2 py-1 text-xs text-muted hover:bg-elevated hover:text-primary"
            >
              {copiedId === "stdio" ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
              {copiedId === "stdio" ? "Đã chép" : "Chép JSON"}
            </button>
          </div>
          <p className="mb-2.5 text-xs text-muted">
            Chạy trên máy host để xuất file trực tiếp vào thư mục dự án local nhưng vẫn định tuyến
            qua Studio Backend để track usage &amp; quota.
          </p>
          <pre className="font-mono-num overflow-x-auto rounded-md border bg-canvas p-3 text-[11px] leading-relaxed text-primary">
            {stdioConfigSnippet}
          </pre>
        </div>
      </div>
    </div>
  );
}
